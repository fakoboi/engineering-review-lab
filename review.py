"""Local WoS review workspace. Python 3.12+, standard library only."""
import argparse
import csv
import hashlib
import re
from collections import Counter
from pathlib import Path

import claims

ROOT = Path(__file__).resolve().parent / "studies"
SCHEMA = {
    "searches": "date database indexes query filters hits file range",
    "decisions": "UT stage decision reason reviewer date",
    "evidence": "id UT locator finding limitations verified",
    "measurements": "id group metric method conditions value unit target_unit uncertainty",
    "claim_reviews": " ".join(claims.REVIEW_FIELDS),
    "excerpts": "UT locator text approved",
}
FIELDS = "UT DI TI AU PY SO AB DE".split()


def write_table(path, fields, rows, *, encoding="utf-8-sig"):
    with path.open("w", encoding=encoding, newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'" + v if isinstance(v, str) and
                             v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def initialize(path):
    path.mkdir(parents=True, exist_ok=False)
    for folder in ("raw", "pdf", "generated"):
        (path / folder).mkdir()
    for name, schema in SCHEMA.items():
        write_table(path / (name + ".csv"), schema.split(), [])
    (path / "protocol.md").write_text(
        "# Araştırma protokolü\n\n" + "\n\n".join("## " + item for item in (
            "Soru ve kapsam", "Derleme türü ve gerekçesi", "Arama planı",
            "Dahil etme ve dışlama ölçütleri", "Kalite değerlendirmesi",
            "Veri çıkarma ve sentez", "Hedef dergi ve dil", "Değişiklik günlüğü"
        )) + "\n", encoding="utf8")
    (path / "draft.md").write_text("# Taslak\n", encoding="utf8")


def parse(data, name, fields=FIELDS):
    if data.decode("utf-8-sig").lstrip().startswith("TY  -"):
        raise ValueError(f"{name}: RIS export detected. Select WoS Plain Text instead.")
    record, tag, end = None, None, False
    for n, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        if end:
            raise ValueError(f"{name}:{n} unexpected data after EF")
        if line.startswith("PT "):
            if record is not None:
                raise ValueError(f"{name}:{n} missing ER")
            record, tag = {}, None
        elif line.strip() == "EF":
            end = True
            continue
        elif record is None and line.startswith(("FN ", "VR ")):
            continue
        if record is None:
            raise ValueError(f"{name}:{n} expected WoS tagged plain text")
        if line.strip() == "ER":
            if not record.get("UT") or not record.get("TI"):
                raise ValueError(f"{name}:{n} missing UT or TI")
            yield {k: record.get(k, "") for k in fields}
            record = None
        elif line.startswith("   ") and tag:
            record[tag] += ("; " if tag == "AU" else " ") + line.strip()
        elif re.match(r"^[A-Z0-9]{2}( |$)", line):
            tag = line[:2]
            record[tag] = line[3:].strip()
        else:
            raise ValueError(f"{name}:{n} invalid field")
    if record is not None or not end:
        raise ValueError(f"{name} incomplete export (ER/EF)")


def collect(path, *, extra=None):
    records, manifest, matches, seen = {}, [], [], {}
    for file in sorted((path / "raw").glob("*.txt")):
        data = file.read_bytes()
        rows = list(parse(data, file.name))
        if not rows:
            raise ValueError(f"{file.name} empty export")
        manifest.append(dict(file=file.name, count=len(rows),
                             sha256=hashlib.sha256(data).hexdigest()))
        for row in rows:
            uid = row["UT"]
            if uid in records:
                old = records[uid]
                for key in FIELDS:
                    if row[key] and old[key] and row[key] != old[key]:
                        matches.append(dict(first=uid, second=uid, field="conflict_" + key))
                    old[key] = old[key] or row[key]
                continue
            records[uid] = row
    if not records:
        raise ValueError("No raw/*.txt WoS exports")
    if (path / "supplement.json").exists():
        import supplement
        details = supplement.load(path, records)
        if extra is not None:
            extra.update(details)
    elif (path / "protocols").exists():
        import prisma
        history = prisma.versions(path)
        if history and any(line.startswith("Supplement SHA256 ")
                           for line in history[-1]["text"].splitlines()):
            raise ValueError("Registered supplement is missing")
    for uid, row in records.items():
        for field in ("DI", "TI"):
            value = row[field].casefold()
            if field == "DI":
                value = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", value)
            else:
                value = re.sub(r"\W+", "", value)
            if value:
                first = seen.setdefault((field, value), uid)
                if first != uid:
                    matches.append(dict(first=first, second=uid, field=field))
    return records, manifest, matches


def ingest(path):
    extra = {}
    records, manifest, matches = collect(path, extra=extra)
    if extra:
        from research import reading_links
        reading_links(path, extra["identifiers"])
    out = path / "generated"
    write_table(out / "records.csv", FIELDS, records.values())
    write_table(out / "manifest.csv", ["file", "count", "sha256"], manifest)
    write_table(out / "review_pairs.csv", ["first", "second", "field"], matches)
    total = sum(r["count"] for r in manifest)
    if extra or (out / "supplement.json").exists():
        from research import save
        save(out / "supplement.json", extra)
    print(f"Total={total} unique_UT={extra.get('primary',len(records))} "
          f"repeated={total-extra.get('primary',len(records))} flags={len(matches)} "
          f"additional={extra.get('added',0)}")


def imported(path):
    extra = {}
    records, manifest, matches = collect(path, extra=extra)
    receipt = path / "generated/supplement.json"
    if receipt.exists() or extra:
        import json
        if not receipt.exists() or json.loads(receipt.read_bytes()) != extra:
            raise ValueError("Supplement changed. Review and import again.")
    saved = read_table(path / "generated/manifest.csv")
    if [(x["file"], x["sha256"], x["count"]) for x in saved] != [
            (x["file"], x["sha256"], str(x["count"])) for x in manifest]:
        raise ValueError("Source files changed. Review changes and import again.")
    return records, matches


def audit(path):
    records, _ = imported(path)
    errors, decisions, evidence = [], {}, {}
    for row in read_table(path / "decisions.csv"):
        uid, stage, decision = (row[k] for k in ("UT", "stage", "decision"))
        key = uid, stage
        if (uid not in records or key in decisions or stage not in ("screen", "full")
                or decision not in ("include", "exclude", "pending")
                or not all((v or "").strip() for v in row.values())):
            errors.append(f"Invalid or duplicate decision {key}")
        decisions[key] = decision
    for uid, stage in decisions:
        if stage == "full" and decisions.get((uid, "screen")) == "exclude":
            errors.append(f"Excluded at screening {uid}")
    for row in read_table(path / "evidence.csv"):
        eid = row["id"]
        if not re.fullmatch(r"E[1-9]\d*", eid or "") or eid in evidence:
            errors.append(f"Invalid or duplicate evidence ID {eid}")
        evidence[eid] = row
    draft = (path / "draft.md").read_text(encoding="utf-8-sig")
    errors.extend(claims.coverage(draft))
    refs = claims.MARKER.findall(draft)
    errors.extend(claims.support_errors(path, draft))
    if not refs or draft.count("[[") != len(refs) or draft.count("]]") != len(refs):
        errors.append("Missing or malformed evidence markers")
    for ref in sorted(set(refs)):
        if not ref.startswith("E"):
            continue
        e = evidence.get(ref)
        if (not e or e["UT"] not in records or e["verified"] != "yes"
                or not (e["locator"] or "").strip() or not (e["finding"] or "").strip()
                or decisions.get((e["UT"], "full")) != "include"):
            errors.append(f"Unsupported marker {ref}")
    needs_screening = (path / "workflow.sqlite3").exists()
    if (path / "protocols").exists():
        import prisma
        needs_screening = prisma.current(path)["kind"] not in ("narrative", "bibliometric")
    if needs_screening and not (path / "workflow.sqlite3").exists():
        errors.append("Start the registered screening workflow")
    elif needs_screening:
        from workflow import Workflow
        with Workflow(path) as flow:
            for item in flow.status():
                if item["next"] not in ("excluded", "ready", "not_retrieved"):
                    errors.append(f"{item['UT']}: {item['next']}")
    print(dict(Counter((s, v) for (_, s), v in decisions.items())))
    return errors


def normalize(path):
    from engineering import compare

    records, _, _ = collect(path)
    evidence = read_table(path / "evidence.csv")
    ids = {e["id"] for e in evidence if e["UT"] in records}
    rows = read_table(path / "measurements.csv")
    if len(ids) != len(evidence) or any(row["id"] not in ids for row in rows):
        raise ValueError("Missing or ambiguous evidence link")
    result = compare(rows)
    write_table(path / "generated/normalized.csv",
                SCHEMA["measurements"].split() + ["converted", "status"], result)
    print(dict(Counter(row["status"] for row in result)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "import", "check", "normalize", "claims",
                                           "start", "status", "resume", "fetch", "preview-supplement"])
    parser.add_argument("project")
    parser.add_argument("--id", help="Optional study ID for start")
    parser.add_argument("--proposal", default="supplement.proposed.json",
                        help="Study-relative manifest for preview-supplement")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--limit", type=int, default=5, help="Maximum public lookups per fetch")
    parser.add_argument("--retry", action="store_true", help="Recheck previously unavailable sources")
    args = parser.parse_args()
    if args.action in ("start", "status", "resume", "fetch", "preview-supplement"):
        import research
        try:
            return research.main(args)
        except (OSError, ValueError, KeyError) as exc:
            parser.error(str(exc))
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Use a lowercase project slug")
    path = ROOT / args.project
    if args.action == "init":
        initialize(path)
    elif args.action == "import":
        ingest(path)
    elif args.action == "normalize":
        normalize(path)
    elif args.action == "claims":
        ledger = path / "claim_reviews.csv"
        if not ledger.exists():
            write_table(ledger, claims.REVIEW_FIELDS, [])
        target = path / "generated/claims.csv"
        write_table(target, ["line", "digest", "claim", "refs", "unmatched_numbers"],
                    claims.candidates(path))
        print(target)
    else:
        errors = audit(path)
        if errors:
            raise SystemExit("\n".join(errors))
        print("Evidence links passed structural checks only.")


if __name__ == "__main__":
    main()
