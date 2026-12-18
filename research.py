"""Single-client study lifecycle. The filesystem is the authoritative checkpoint."""
from collections import Counter
from hashlib import sha256
import json
import re
import sqlite3
import sys
import unicodedata
from uuid import uuid4

import review

FIELDS = "group linked_record doi score concepts stage check_pair title scope source_ids pdf_path sha256".split()


def save(path, data):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(path)


def location(key):
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", key) or re.fullmatch(
            "con|prn|aux|nul|com[1-9]|lpt[1-9]", key):
        raise ValueError("Invalid study ID")
    folder = review.ROOT / key
    if folder.resolve().parent != review.ROOT.resolve():
        raise ValueError("Study outside workspace")
    return folder


def start(title, key=None):
    title = " ".join(unicodedata.normalize("NFC", title).split())
    if not re.search(r"\w", title) or len(title) > 500:
        raise ValueError("Expected a research title of at most 500 characters")
    fingerprint = sha256(title.casefold().encode()).hexdigest()[:12]
    path = location(key or "review-" + fingerprint)
    if path.exists():
        meta = path / "research.json"
        if not meta.exists() or json.loads(meta.read_bytes())["title"].casefold() != title.casefold():
            raise ValueError("Existing study. Resume by ID or choose a different ID.")
        return status(path)
    review.initialize(path)
    (path / "incoming").mkdir()
    words = list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", title.casefold())
                               if len(w) >= 3 and w not in {"and", "the", "for", "veya", "ile"}))
    terms = words or [title]
    save(path / "navigation.json", dict(weights=[[re.escape(w), 1] for w in terms],
                                       visual_terms=terms))
    save(path / "concepts.json", {"topic": terms})
    save(path / "peer-review.json", {"target": None})
    save(path / "open-access.json", {"permitted_hosts": [], "public_dois": []})
    review.write_table(path / "reading-list.csv", FIELDS, [])
    review.write_table(path / "support.csv", review.SCHEMA["evidence"].split(), [])
    with (path / "protocol.md").open("a", encoding="utf8") as stream:
        stream.write("\n## Working question (unapproved)\n\n" + title + "\n")
    save(path / "research.json", dict(title=title, schema=1))
    return status(path)


def reading_links(path, identifiers):
    """Refuse to silently collapse or split a previously curated reading group."""
    dest = path / "reading-list.csv"
    rows = review.read_table(dest) if dest.exists() else []
    if any(not set(FIELDS) <= row.keys() for row in rows):
        raise ValueError("Unknown reading list columns")
    linked = {}
    for row in rows:
        ids = [row["group"], *row["source_ids"].split(" | ")]
        targets = {identifiers[s] for s in ids if s in identifiers}
        if len(targets) > 1 or targets.intersection(linked):
            raise ValueError("Reconcile reading group before import: " + row["group"])
        if targets:
            linked[targets.pop()] = row
    return rows, linked


def sync_list(path, records):
    # Never discard legacy groups, manual checks or previous reads.
    dest = path / "reading-list.csv"
    aliases = {}
    identifiers = {key: key for key in records}
    receipt = path / "generated/supplement.json"
    if receipt.exists():
        identifiers.update(json.loads(receipt.read_bytes()).get("identifiers", {}))
        for source_id, group in identifiers.items():
            aliases.setdefault(group, []).append(source_id)
    rows, linked = reading_links(path, identifiers)
    extra = []
    changed = False
    for uid, row in records.items():
        if uid not in linked:
            extra.append(dict(group=uid, doi=clean_doi(row["DI"]), title=row["TI"],
                              scope="WoS" if uid.startswith("WOS:") else "supplementary",
                              source_ids=" | ".join(aliases.get(uid, [uid])), stage="retrieve"))
        elif uid in aliases:
            old = linked[uid]["source_ids"]
            sources = list(dict.fromkeys([*filter(None, old.split(" | ")), *aliases[uid]]))
            linked[uid]["source_ids"] = " | ".join(sources)
            changed |= old != linked[uid]["source_ids"]
    if extra or changed:
        tmp = dest.with_suffix(".new-" + uuid4().hex)
        review.write_table(tmp, list(rows[0]) if rows else FIELDS, rows + extra)
        tmp.replace(dest)
    return len(rows) + len(extra)


def clean_doi(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip().casefold())


def status(path):
    import prisma
    import referee
    import manuscript
    from workflow import Workflow
    if not (path / "protocol.md").is_file():
        raise ValueError("Study missing, use start with a title first")
    meta = path / "research.json"
    title = (json.loads(meta.read_bytes())["title"] if meta.exists() else
             (path / "protocol.md").read_text(encoding="utf-8-sig").split("\n", 1)[0].lstrip("# "))
    data = dict(study=path.name, python=sys.version.split()[0], sqlite=sqlite3.sqlite_version, title=title)
    if (path / "reading-list.csv").is_file():
        rows = review.read_table(path / "reading-list.csv")
        data["reading"] = dict(Counter(r["stage"] for r in rows))
    summary = path / "local-review/summary.json"
    if summary.exists():
        data["last_index"] = json.loads(summary.read_bytes()).get("routes", {})
    step = "plan_protocol"
    if prisma.current(path):
        step = "import_sources"
        if (path / "generated/manifest.csv").exists():
            records, _ = review.imported(path)
            data["records"] = len(records)
            step = "start_screening"
            if (path / "workflow.sqlite3").exists():
                with Workflow(path) as flow:
                    counts = Counter(s["next"] for s in flow.status())
                data["workflow"] = dict(counts)
                step = next((s for s in ("resolve_source", "screen", "human_screen", "confirm_screen",
                            "retrieve", "confirm_retrieval", "human_full", "confirm_full",
                            "extract", "confirm_evidence") if counts[s]), "write" if counts["ready"] else "hold_scope")
            if step == "write" and (path / "revisions").exists():
                try:
                    version = manuscript.current(path)
                    step = "source_audit"
                    if manuscript.audit_file(path, version).exists():
                        manuscript.gate(path)
                        if referee.enabled(path):
                            if not referee.report_file(path, version["revision"]).exists():
                                step = "journal_referee"
                            else:
                                route = referee.status(path)
                                step = route["next"]
                                data["referee"] = route["verdict"]
                                data["science"] = ("revision_required" if set(route["actions"]) - {"journal_fit"}
                                                   else "checks_passed")
                        else:
                            step = "human_review"
                except ValueError as error:
                    step = "review_changes"
                    data["reason"] = str(error)
    data["next"] = step
    return data


def resume(path, workers=1):
    import local_review
    if not (path / "protocol.md").exists():
        raise ValueError("Unknown study")
    if (path / "generated/manifest.csv").exists():
        records, _ = review.imported(path)
        sync_list(path, records)
    if (path / "reading-list.csv").exists() and review.read_table(path / "reading-list.csv"):
        if not (path / "navigation.json").exists():
            raise ValueError("Supply navigation.json before indexing this legacy study")
        local_review.plan(path, workers=workers)
    result = status(path)
    save(path / "generated/next.json", result)
    return result


def main(args):
    if args.action == "start":
        result = start(args.project, args.id)
    else:
        path = location(args.project)
        if args.action == "status":
            result = status(path)
        elif args.action == "resume":
            result = resume(path, args.workers)
        elif args.action == "preview-supplement":
            import supplement
            result = supplement.preview(path, args.proposal)
        else:
            import acquisition
            result = acquisition.fetch(path, args.limit, retry=args.retry)
    print(json.dumps(result, ensure_ascii=False))
