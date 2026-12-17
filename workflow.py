"""Local, resumable screening coordinator. No model or network calls."""
import argparse
import hashlib
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

import review


def batch_plan(count, limit):
    if count < 0 or limit < 1:
        raise ValueError("Invalid count or limit")
    sessions = (count + limit - 1) // limit
    return dict(pending=count, sessions=sessions,
                next_size=(count + sessions - 1) // sessions if sessions else 0)


def digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def vote_warnings(record, vote):
    text = (vote["criterion"] + " " + vote["reason"]).lower()
    if record["AB"].strip() and re.search(
            r"missing abstract|no abstract|abstract (?:is )?(?:missing|absent|unavailable)|"
            r"özet(?:i)? (?:yok|eksik|bulunm|verilmemiş)", text):
        return ["abstract_present_but_reported_missing"]
    return []


class Workflow:
    def __init__(self, path):
        self.path = path
        self.records, matches = review.imported(path)
        self.protocol = (path / "protocol.md").read_text(encoding="utf-8-sig")
        self.conflicts = {m["first"] for m in matches if m["field"].startswith("conflict_")}
        self.decisions = {}
        for row in review.read_table(path / "decisions.csv"):
            key = row["UT"], row["stage"]
            if key in self.decisions or key[0] not in self.records or key[1] not in ("screen", "full"):
                raise ValueError(f"Duplicate or invalid decision: {key}")
            self.decisions[key] = row
        self.evidence = {}
        for row in review.read_table(path / "evidence.csv"):
            if (row.get("verified") == "yes" and row.get("locator", "").strip()
                    and row.get("finding", "").strip() and re.fullmatch(r"E[1-9]\d*", row["id"])):
                self.evidence.setdefault(row["UT"], []).append(row)
        self.protocol_hash = digest(self.protocol)
        self.reports = {}
        self.require_retrieval = False
        if (path / "protocols").exists():
            from prisma import current
            protocol = current(path)
            self.protocol_hash = protocol["digest"]
            if protocol["kind"] not in ("bibliometric", "narrative"):
                self.require_retrieval = True
                for record in review.read_table(path / "reports.csv"):
                    if record["UT"] in self.reports:
                        raise ValueError("Duplicate report mapping")
                    self.reports[record["UT"]] = record
        self.db = sqlite3.connect(path / "workflow.sqlite3")

    def __enter__(self):
        self.db.execute("""CREATE TABLE IF NOT EXISTS events (
            ut TEXT, revision TEXT, role TEXT, payload TEXT,
            created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(ut,revision,role))""")
        return self

    def __exit__(self, *exc):
        self.db.close()

    def revision(self, uid):
        return digest([self.protocol_hash, self.records[uid]])

    def tasks(self, slot, limit=20):
        if slot not in ("A", "B") or limit < 1:
            raise ValueError("Expected A or B and a positive batch size")
        tasks = []
        for uid, record in self.records.items():
            if uid in self.conflicts:
                continue
            rev = self.revision(uid)
            if not self.get(uid, rev, slot):
                tasks.append(dict(UT=uid, revision=rev, title=record["TI"],
                                  abstract=record["AB"], keywords=record["DE"]))
                if len(tasks) == limit:
                    break
        return dict(slot=slot, protocol=self.protocol, tasks=tasks)

    def get(self, uid, rev, role):
        row = self.db.execute(
            "SELECT payload FROM events WHERE ut=? AND revision=? AND role=?",
            (uid, rev, role)).fetchone()
        return json.loads(row[0]) if row else None

    def plan(self, limit):
        counts = Counter(slot for state in self.status() for slot in state.get("missing", []))
        return {slot: batch_plan(counts[slot], limit) for slot in "AB"}

    def save(self, uid, rev, role, data):
        old = self.get(uid, rev, role)
        if old and old != data:
            raise ValueError(f"Conflicting submission: {uid} {role}")
        if not old:
            self.db.execute("INSERT INTO events(ut,revision,role,payload) VALUES(?,?,?,?)",
                            (uid, rev, role, json.dumps(data, ensure_ascii=False)))

    def submit(self, slot, rows):
        if slot not in ("A", "B") or not isinstance(rows, list) or not rows:
            raise ValueError("Expected slot A/B and a non-empty JSON array")
        fields = {"slot", "UT", "revision", "decision", "criterion", "reason"}
        with self.db:
            for row in rows:
                if (not isinstance(row, dict) or set(row) != fields
                        or not all(isinstance(v, str) and v.strip() for v in row.values())):
                    raise ValueError("Invalid response fields")
                uid = row["UT"]
                if row["slot"] != slot:
                    raise ValueError(f"Wrong reviewer slot: {uid}")
                if (uid not in self.records or uid in self.conflicts
                        or row["revision"] != self.revision(uid)):
                    raise ValueError(f"Unknown, stale or conflicting source: {uid}")
                if row["decision"] not in ("include", "exclude", "unclear"):
                    raise ValueError(f"Invalid recommendation: {uid}")
                if not self.records[uid]["AB"] and row["decision"] != "unclear":
                    raise ValueError(f"Missing abstract requires unclear: {uid}")
                self.save(uid, row["revision"], slot, row)

    def state(self, uid):
        rev = self.revision(uid)
        result = {"UT": uid, "revision": rev}
        if uid in self.conflicts:
            return dict(result, next="resolve_source")
        votes = {slot: self.get(uid, rev, slot) for slot in ("A", "B")}
        missing = [slot for slot, vote in votes.items() if not vote]
        if missing:
            return dict(result, next="screen", missing=missing)
        labels = {vote["decision"] for vote in votes.values()}
        result["warnings"] = {slot: flags for slot, vote in votes.items()
                              if (flags := vote_warnings(self.records[uid], vote))}
        result.update(votes=votes, agreement="unclear" if "unclear" in labels else
                      "conflict" if len(labels) > 1 else "agree")
        for stage in ("screen", "full", "evidence"):
            if stage == "full" and self.require_retrieval:
                report = self.reports.get(uid)
                if (not report or not (report.get("report_id") or "").strip()
                        or report.get("retrieval") not in ("retrieved", "not_retrieved")):
                    return dict(result, next="retrieve")
                rev = digest([rev, report])
                if report["retrieval"] == "not_retrieved" and report["report_id"].strip():
                    if not self.get(uid, rev, "retrieval"):
                        return dict(result, next="confirm_retrieval", token=rev, proposed=report)
                    return dict(result, next="not_retrieved")
            if stage == "evidence":
                data = self.evidence.get(uid)
                if not data:
                    return dict(result, next="extract")
            else:
                data = self.decisions.get((uid, stage))
                if (not data or data["decision"] not in ("include", "exclude")
                        or not all((data.get(k) or "").strip()
                                   for k in ("reason", "reviewer", "date"))):
                    return dict(result, next="human_" + stage)
            rev = digest([rev, stage, data])
            if not self.get(uid, rev, stage):
                return dict(result, next="confirm_" + stage, token=rev, proposed=data)
            if stage != "evidence" and data["decision"] == "exclude":
                return dict(result, next="excluded")
        return dict(result, next="ready")

    def confirm(self, uid, token):
        if uid not in self.records:
            raise ValueError("Unknown UT")
        state = self.state(uid)
        if not state["next"].startswith("confirm_") or token != state["token"]:
            raise ValueError("No matching human confirmation pending")
        with self.db:
            self.save(uid, token, state["next"][8:], state["proposed"])

    def status(self):
        return [self.state(uid) for uid in self.records]

    def history(self, uid):
        # Reveal only completed pairs, even for an abandoned revision.
        rows = self.db.execute(
            "SELECT revision, role, created, payload FROM events WHERE ut=? ORDER BY rowid",
            (uid,)).fetchall()
        counts = Counter(rev for rev, role, _, _ in rows if role in ("A", "B"))
        return [dict(revision=rev, role=role, created=created, payload=json.loads(data))
                for rev, role, created, data in rows
                if role not in ("A", "B") or counts[rev] == 2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("start")
    subs.add_parser("status")
    subs.add_parser("history").add_argument("uid")
    tasks = subs.add_parser("tasks")
    tasks.add_argument("slot", choices=["A", "B"])
    tasks.add_argument("--limit", type=int)
    tasks.add_argument("--balanced", action="store_true")
    subs.add_parser("plan").add_argument("--limit", type=int, default=10)
    submit = subs.add_parser("submit")
    submit.add_argument("slot", choices=["A", "B"])
    submit.add_argument("file", type=Path)
    confirm = subs.add_parser("confirm")
    confirm.add_argument("uid")
    confirm.add_argument("token")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid project slug")
    path = review.ROOT / args.project
    if args.action != "start" and not (path / "workflow.sqlite3").is_file():
        parser.error("Start the workflow first with the start command")
    with Workflow(path) as flow:
        if args.action == "history":
            output = flow.history(args.uid)
        elif args.action == "plan":
            output = flow.plan(args.limit)
        elif args.action == "tasks" and args.balanced:
            size = flow.plan(10 if args.limit is None else args.limit)[args.slot]["next_size"]
            output = flow.tasks(args.slot, size) if size else dict(slot=args.slot,tasks=[])
            print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
            return
        elif args.action == "tasks":
            output = flow.tasks(args.slot, 20 if args.limit is None else args.limit)
        elif args.action == "submit":
            flow.submit(args.slot, json.loads(args.file.read_text(encoding="utf-8-sig")))
            output = {"accepted": args.slot}
        elif args.action == "confirm":
            flow.confirm(args.uid, args.token)
            output = flow.state(args.uid)
        else:
            items = flow.status()
            output = dict(counts=Counter(item["next"] for item in items),
                          screening=Counter(item.get("agreement", "incomplete") for item in items),
                          records=items)
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
