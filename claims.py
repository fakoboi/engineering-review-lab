"""Conservative draft checks. No model calls or automatic human approvals."""
import hashlib
import json
import re
from pathlib import Path

MARKER = re.compile(r"\[\[([EBMC][1-9]\d*)\]\]")
NUMBER = re.compile(r"(?<!\w)[+−-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?")
REVIEW_FIELDS = "digest verdict reviewer source_note numeric_note".split()


def paragraphs(text):
    """Return numbered prose blocks with Markdown headings removed."""
    lines = []
    for n, raw in enumerate(text.splitlines() + [""], 1):
        line = raw.strip()
        if not line or re.match(r"^#{1,6}\s", line):
            if lines:
                yield start, " ".join(lines)
                lines = []
        else:
            if not lines:
                start = n
            lines.append(line)


def coverage(text):
    errors = []
    blocks = list(paragraphs(text))
    if not blocks:
        errors.append("Draft has no claim paragraphs")
    for n, block in blocks:
        if not MARKER.search(block):
            errors.append(f"Line {n}: missing evidence marker")
        if not re.search(r"\w", MARKER.sub("", block)):
            errors.append(f"Line {n}: evidence without claim text")
    return errors


def numbers(text):
    return {n.replace(",", ".").replace("−", "-") for n in NUMBER.findall(text)}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def support_errors(path, draft):
    import support
    try:
        support.resolve(path, draft)
    except (ValueError, OSError, KeyError) as error:
        return [str(error)]
    return []


def candidates(path: Path):
    import review
    import support

    records, _ = review.imported(path)
    evidence = {row["id"]: row for row in review.read_table(path / "evidence.csv")}
    draft = (path / "draft.md").read_text(encoding="utf-8-sig")
    inputs = [path / p for p in ("protocol.md", "decisions.csv", "measurements.csv")]
    if any(not ref.startswith("E") for ref in MARKER.findall(draft)):
        evidence.update(support.rows(path))
        inputs.extend(path / name for name in ("support.csv", "search-runs.csv", "generated/manifest.csv")
                      if (path / name).is_file())
    if (path / "excerpts.csv").is_file():
        inputs.append(path / "excerpts.csv")
    if (path / "integrity").exists():
        inputs.extend(sorted((path / "integrity").glob("*.json")))
        if (path / "doi_reviews.csv").is_file():
            inputs.append(path / "doi_reviews.csv")
    if (path / "revisions").exists():
        inputs.append(path / "draft.md")
        inputs.extend(sorted((path / "revisions").glob("*.json")))
    if (path / "protocols").exists():
        inputs.extend(sorted((path / "protocols").glob("*.json")))
        inputs.extend(path / name for name in ("searches.csv", "reports.csv"))
    inputs.extend(sorted(p for p in (path / "pdf").rglob("*") if p.is_file()
                         and p.suffix.lower() == ".pdf"))
    context = [(p.relative_to(path).as_posix(), file_hash(p)) for p in inputs]
    for line, block in paragraphs(draft):
        refs = sorted(set(MARKER.findall(block)))
        rows = [evidence[key] for key in refs if key in evidence]
        sources = [records.get(row["UT"]) for row in rows]
        payload = [context, block, rows, sources]
        token = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        unmatched = numbers(MARKER.sub("", block)) - numbers(" ".join(r["finding"] for r in rows))
        yield dict(line=line, digest=token, claim=block, refs=" ".join(refs),
                   unmatched_numbers=" ".join(sorted(unmatched)))


def check(path):
    import review

    errors, approvals = [], {}
    ledger = path / "claim_reviews.csv"
    if ledger.is_file():
        for row in review.read_table(ledger):
            token = row["digest"]
            if token in approvals:
                errors.append(f"Duplicate claim review: {token}")
            approvals[token] = row
    for item in candidates(path):
        line = item["line"]
        row = approvals.get(item["digest"], {})
        if row.get("verdict") != "supported" or not all(
            (row.get(k) or "").strip() for k in ("reviewer", "source_note")
        ):
            errors.append(f"Line {line}: missing, outdated or unsupported human review")
        if item["unmatched_numbers"] and not (row.get("numeric_note") or "").strip():
            errors.append(f"Line {line}: numbers missing from cited findings: "
                          f"{item['unmatched_numbers']}")
    return errors
