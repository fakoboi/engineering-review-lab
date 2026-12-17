"""Choose appropriate tasks by protocol and compute labelled screening metrics."""
import argparse
from collections import Counter
import json
import re

import prisma
import review
from claims import file_hash
from workflow import Workflow, digest


def proposal(role, uid, revision, packet, fields):
    return dict(role=role, UT=uid, revision=revision, packet=packet, fields=fields.split())


def _jobs(path):
    version = prisma.current(path)
    if not version:
        draft = (path / "protocol.md").read_text(encoding="utf-8-sig")
        return [proposal("wos_planner", "PROJECT", digest(draft), dict(protocol=draft),
                         "question query rationale")]
    kind = version["kind"]
    records, conflicts = review.imported(path)
    invalid = {x["first"] for x in conflicts if x["field"].startswith("conflict_")}
    pending = []
    if kind in ("bibliometric", "hybrid") and not invalid:
        metadata = [{k: row[k] for k in ("UT", "PY", "SO", "DE")} for row in records.values()]
        pending.append(proposal("wos_mapper", "PROJECT", version["digest"],
                                dict(metadata=metadata), "method finding limitations"))
    if kind == "bibliometric":
        return pending
    if kind == "narrative":
        for row in review.read_table(path / "decisions.csv"):
            uid = row["UT"]
            if (uid in records and uid not in invalid and row["stage"] == "full"
                    and row["decision"] == "include" and row["reviewer"].strip()):
                pending.append(proposal("wos_extractor", uid, digest([version, row]),
                                        dict(record=records[uid], protocol=version["text"]),
                                        "locator finding limitations"))
        return pending
    with Workflow(path) as flow:
        for slot in ("A", "B"):
            packet = flow.tasks(slot, max(1, len(flow.records)))
            for task in packet["tasks"]:
                pending.append(dict(role="wos_screener", slot=slot, UT=task["UT"],
                                    packet=dict(packet, tasks=[task])))
        for state in flow.status():
            uid = state["UT"]
            revision = digest([state["revision"], flow.decisions.get((uid, "screen")),
                               flow.decisions.get((uid, "full")), flow.reports.get(uid)])
            if state["next"] == "extract":
                if flow.reports.get(uid, {}).get("retrieval") != "retrieved":
                    continue
                fields = {"mapping": "locator finding limitations category",
                          "scoping": "locator finding limitations population",
                          "meta-analysis": "locator finding limitations estimate uncertainty"}
                pending.append(proposal("wos_extractor", uid, revision,
                                        dict(record=records[uid], protocol=flow.protocol),
                                        fields.get(kind, "locator finding limitations")))
            if state["next"] == "ready":
                body = (path / "draft.md").read_text(encoding="utf8").splitlines()
                citations = {f"[[{r['id']}]]" for r in flow.evidence[uid]}
                lines = [line for line in body if any(tag in line for tag in citations)]
                if lines:
                    pending.append(proposal("wos_auditor", uid, revision,
                                            dict(claims=lines, evidence=flow.evidence[uid]),
                                            "verdict locator rationale"))
    return pending


def jobs(path):
    tasks = _jobs(path)
    affected = [t for t in tasks if t["role"] in ("wos_auditor", "wos_extractor")]
    if not affected:
        return tasks
    excerpts = {}
    if (path / "excerpts.csv").exists():
        for row in review.read_table(path / "excerpts.csv"):
            if row.get("approved") == "yes" and all((row.get(k) or "").strip()
                                                    for k in ("UT", "locator", "text")):
                excerpts.setdefault(row["UT"], []).append(
                    dict(locator=row["locator"], text=row["text"]))
    pdfs = [file_hash(p) for p in sorted((path / "pdf").rglob("*"))
            if p.is_file() and p.suffix.lower() == ".pdf"]
    for task in affected:
        task["revision"] = digest([task["revision"], pdfs])
        task["packet"]["source_excerpts"] = excerpts.get(task["UT"], [])
        if not task["packet"]["source_excerpts"]:
            task["packet"]["restriction"] = "No approved source. Only unverifiable is permitted."
    return tasks


def metrics(labels, predictions):
    if not labels or not set(labels.values()) <= {"include", "exclude"}:
        raise ValueError("Expected labelled include/exclude reference records")
    if not set(predictions.values()) <= {"include", "exclude", "unclear"}:
        raise ValueError("Unknown predicted class")
    counts = Counter()
    for uid, label in labels.items():
        value = predictions.get(uid)
        if value is None or value == "unclear":
            counts[value or "missing"] += 1
        elif value == "include":
            counts["tp" if label == "include" else "fp"] += 1
        else:
            counts["fn" if label == "include" else "tn"] += 1
    positives = list(labels.values()).count("include")
    accepted = counts["tp"] + counts["fp"]
    return dict(total=len(labels), labelled_includes=positives,
                correct_includes=counts["tp"], correct_excludes=counts["tn"],
                false_exclusions=counts["fn"], false_inclusions=counts["fp"],
                unclear=counts["unclear"], missing=counts["missing"],
                recall=counts["tp"]/positives if positives else None,
                precision=counts["tp"]/accepted if accepted else None)


def evaluate(path, reference):
    labels = {r["UT"]: r["decision"] for r in reference}
    if len(labels) != len(reference):
        raise ValueError("Duplicate reference UT")
    if not (path / "workflow.sqlite3").is_file():
        raise ValueError("No screening history")
    with Workflow(path) as flow:
        if not labels.keys() <= flow.records.keys():
            raise ValueError("Unknown reference UT")
        pairs = [s for s in flow.status() if "votes" in s]
        return {slot: metrics(labels, {s["UT"]: s["votes"][slot]["decision"] for s in pairs})
                for slot in ("A", "B")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("reference")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid study id")
    print(json.dumps(evaluate(review.ROOT / args.project, review.read_table(review.Path(args.reference))),
                     indent=2))
