"""Versioned protocols and reconciled primary and supplementary selection counts."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re

import review
from workflow import digest

KINDS = ("systematic", "scoping", "mapping", "narrative", "bibliometric", "hybrid", "meta-analysis")
REPORT_FIELDS = "UT report_id retrieval study_id".split()


def versions(path):
    result = []
    for p in sorted((path / "protocols").glob("*.json")):
        entry = json.loads(p.read_text(encoding="utf8"))
        key = entry.pop("digest")
        if (digest(entry) != key or entry["version"] != len(result) + 1
                or entry["previous"] != (result[-1]["digest"] if result else None)):
            raise ValueError(f"Protocol history mismatch: {p.name}")
        result.append(dict(entry, digest=key))
    return result


def current(path):
    history = versions(path)
    if not history:
        return None
    last = history[-1]
    if last["text"] != (path / "protocol.md").read_text(encoding="utf-8-sig"):
        raise ValueError("Unsaved protocol change. Register a new revision.")
    return last


def register(path, kind, reason):
    body = (path / "protocol.md").read_text(encoding="utf-8-sig")
    if kind not in KINDS or not reason.strip() or not any(
            line.strip() and not line.strip().startswith("#") for line in body.splitlines()):
        raise ValueError("Specify a review type, nonempty protocol and change reason")
    history = versions(path)
    old = history[-1] if history else None
    if old and (old["text"], old["kind"]) == (body, kind):
        return old
    item = dict(version=len(history) + 1, kind=kind, text=body, reason=reason,
                created=datetime.now(timezone.utc).isoformat(), previous=old and old["digest"])
    item["digest"] = digest(item)
    folder = path / "protocols"
    folder.mkdir(exist_ok=True)
    with (folder / f"{item['version']:06d}.json").open("x", encoding="utf8") as stream:
        json.dump(item, stream, ensure_ascii=False, indent=2)
    if not (path / "reports.csv").exists():
        review.write_table(path / "reports.csv", REPORT_FIELDS, [])
    return item


def reconcile(manifest, searches):
    sizes = {row["file"]: int(row["count"]) for row in manifest}
    groups, seen = defaultdict(list), set()
    for row in searches:
        if not all((row.get(k) or "").strip() for k in review.SCHEMA["searches"].split()):
            raise ValueError("Incomplete search log. Use 'none' for empty filters.")
        name = row["file"]
        if name in seen or name not in sizes:
            raise ValueError(f"Unknown or duplicate export: {name}")
        seen.add(name)
        match = re.fullmatch(r"([1-9]\d*)-([1-9]\d*)", row["range"])
        if not match:
            raise ValueError(f"Invalid range: {name}")
        first, last = map(int, match.groups())
        if last - first + 1 != sizes[name]:
            raise ValueError(f"Range length mismatch: {name}")
        key = tuple(row[k] for k in ("date", "database", "indexes", "query", "filters"))
        groups[key].append((first, last, int(row["hits"])))
    if seen != set(sizes):
        raise ValueError(f"Missing search entries: {sorted(set(sizes) - seen)}")
    for spans in groups.values():
        pos = 1
        for first, last, hits in sorted(spans):
            if first != pos or hits != spans[0][2]:
                raise ValueError("Search gap, overlap or inconsistent hit counts")
            pos = last + 1
        if pos != hits + 1:
            raise ValueError("Search total differs from exported rows")
    return sum(sizes.values())


def search_coverage(runs, searches, protocol_digest):
    """Check a session's disjoint input sets, excluding diagnostic queries."""
    inputs, labels = {}, set()
    fields = ("date", "database", "indexes", "filters")
    for run in runs:
        label = (run.get("label") or "").strip()
        role = run.get("role")
        if (not label or label in labels or run.get("protocol") != protocol_digest
                or role not in ("input", "check")
                or not re.fullmatch(r"0|[1-9][0-9]*", run.get("hits") or "")
                or any(not (run.get(k) or "").strip() for k in (*fields, "expanded_query"))):
            raise ValueError(f"Invalid search run: {label}")
        labels.add(label)
        if role == "input":
            key = tuple(run[k] for k in fields) + (run["expanded_query"],)
            if key in inputs:
                raise ValueError("Duplicate search input")
            inputs[key] = (label, int(run["hits"]))
    if not inputs:
        raise ValueError("Missing input search definitions")
    seen = set()
    for row in searches:
        key = tuple(row[k] for k in fields) + (row["query"],)
        if key not in inputs or inputs[key][1] != int(row["hits"]):
            raise ValueError(f"Export does not match search runs: {row['file']}")
        seen.add(key)
    return dict(expected=sum(count for _, count in inputs.values()),
                imported=sum(inputs[key][1] for key in seen),
                missing=sorted(label for key, (label, count) in inputs.items() if count and key not in seen))


def selection(uids, decisions, links):
    stages = {}
    for row in decisions:
        uid, stage, decision = (row[k] for k in ("UT", "stage", "decision"))
        if (uid not in uids or stage not in ("screen", "full") or (uid, stage) in stages
                or decision not in ("include", "exclude", "pending")):
            raise ValueError(f"Invalid decision: {uid}")
        if decision == "exclude" and not (row.get("reason") or "").strip():
            raise ValueError(f"Missing exclusion reason: {uid}")
        stages[uid, stage] = (decision, (row.get("reason") or "").strip())

    def decision_for(uid, stage):
        return stages.get((uid, stage), ("pending", ""))

    screening = Counter(decision_for(uid, "screen")[0] for uid in uids)
    reports, mapped = {}, set()
    for link in links:
        uid, rid, status, study = ((link[k] or "").strip() for k in REPORT_FIELDS)
        if uid not in uids or decision_for(uid, "screen")[0] != "include":
            raise ValueError(f"Premature report: {uid}")
        if not rid or uid in mapped or status not in ("pending", "retrieved", "not_retrieved"):
            raise ValueError(f"Invalid report mapping: {uid}")
        mapped.add(uid)
        result, reason = decision_for(uid, "full")
        if status != "retrieved" and result != "pending":
            raise ValueError(f"Full decision without retrieval: {uid}")
        if bool(study) != (result == "include"):
            raise ValueError(f"Invalid included study mapping: {uid}")
        value = (status, result, reason if result == "exclude" else "", study)
        if rid in reports and reports[rid] != value:
            raise ValueError(f"Inconsistent shared report: {rid}")
        reports[rid] = value
    for uid in uids:
        if (uid, "full") in stages and uid not in mapped:
            raise ValueError(f"Unmapped full decision: {uid}")
    retrieval = Counter(v[0] for v in reports.values())
    eligibility = Counter(v[1] for v in reports.values() if v[0] == "retrieved")
    reasons = Counter(v[2] for v in reports.values() if v[1] == "exclude")
    studies = {v[3] for v in reports.values() if v[1] == "include"}
    unassigned = screening["include"] - len(mapped)
    pending = screening["pending"] + unassigned + retrieval["pending"] + eligibility["pending"]
    return dict(screening=dict(screening), unassigned_records=unassigned,
                shared_report_records=len(mapped)-len(reports), reports_sought=len(reports),
                retrieval=dict(retrieval), eligibility=dict(eligibility),
                full_exclusion_reasons=dict(reasons), included_reports=eligibility["include"],
                included_studies=len(studies), pending=pending)


def report(path, final=False):
    protocol = current(path)
    if not protocol:
        raise ValueError("Register a protocol first")
    records, flags = review.imported(path)
    if any(f["field"].startswith("conflict_") for f in flags):
        raise ValueError("Resolve conflicting UT metadata")
    read = lambda name: review.read_table(path / name)
    searches = read("searches.csv")
    total = reconcile(read("generated/manifest.csv"), searches)
    extra_file = path / "generated/supplement.json"
    extra = json.loads(extra_file.read_bytes()) if extra_file.exists() else {}
    primary = extra.get("primary", len(records))
    result = selection(set(records), read("decisions.csv"), read("reports.csv"))
    if (path / "search-runs.csv").exists() or any(
            line.startswith("Primary search SHA256 ") for line in protocol["text"].splitlines()):
        original = protocol["digest"]
        if extra:
            import supplement
            original = supplement.primary_protocol(path, protocol)
        coverage = search_coverage(read("search-runs.csv"), searches, original)
        if total != primary:
            raise ValueError("Repeated UT in declared disjoint search inputs")
        if final and coverage["missing"]:
            raise ValueError("Missing search runs: " + ", ".join(coverage["missing"]))
        result["coverage"] = coverage
    if final and result["pending"]:
        raise ValueError(f"Pending PRISMA decisions: {result['pending']}")
    if final:
        for row in read("decisions.csv"):
            if not all((row.get(k) or "").strip() for k in ("reason", "reviewer", "date")):
                raise ValueError(f"Incomplete decision: {row['UT']}")
        if (path / "workflow.sqlite3").exists():
            from workflow import Workflow
            with Workflow(path) as flow:
                if any(item["next"] not in ("ready", "excluded", "not_retrieved", "extract")
                       for item in flow.status()):
                    raise ValueError("Unconfirmed workflow decisions")
    if extra:
        secondary = sum(row["count"] for row in extra["runs"])
        result.update(supplementary_raw=secondary, supplementary_unique=extra["added"],
                      supplementary_duplicates=secondary-extra["added"], combined_raw=total+secondary)
    return dict(protocol=protocol["digest"], raw_records=total, repeated_ut=total-primary,
                screened_pool=len(records), possible_pairs=len(flags), **result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    actions = parser.add_subparsers(dest="action", required=True)
    register_cmd = actions.add_parser("register")
    register_cmd.add_argument("kind", choices=KINDS)
    register_cmd.add_argument("reason")
    actions.add_parser("history")
    actions.add_parser("counts").add_argument("--final", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid study id")
    path = review.ROOT / args.project
    if args.action == "register":
        result = register(path, args.kind, args.reason)
    elif args.action == "history":
        result = versions(path)
    else:
        result = report(path, args.final)
        (path / "generated/prisma.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
