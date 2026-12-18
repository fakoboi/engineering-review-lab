"""Offline full-text navigation. All results are proposals. No network calls."""
import argparse
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import time

import pypdf
import page_index
from pdf_evidence import visual_index

ROOT = Path(__file__).resolve().parent
VERSION = "local-v2"


def digest(data):
    return sha256(data).hexdigest()


def packed(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def study_folder(name):
    if not re.fullmatch("[a-z0-9][a-z0-9_-]*", name):
        raise ValueError("Invalid study")
    path = (ROOT / "studies" / name).resolve(strict=True)
    if path.parent != (ROOT / "studies").resolve():
        raise ValueError("Study outside workspace")
    return path


def source(row):
    path = (ROOT / row["pdf_path"]).resolve(strict=True)
    if not path.is_relative_to((ROOT / "studies").resolve()) or path.suffix.lower() != ".pdf":
        raise ValueError("Expected a study PDF")
    if page_index.file_hash(path) != row["sha256"]:
        raise ValueError("Source changed")
    return path


def select(pages, profile):
    options = []
    for n, original in enumerate(pages, 1):
        if n == 1:
            continue
        text = re.split(r"\bReferences\b", original)[0]
        for i in range(0, len(text), 350):
            fragment = text[i:i+590]
            if len(fragment) < 200 or "@" in fragment or re.search(
                r"abstract\b|doi.org/.+doi.org/|creative commons|reprinted|reproduced", fragment, re.I
            ):
                continue
            score = sum(w for pattern, w in profile["weights"] if re.search(pattern, fragment, re.I))
            options.append((score, str(n), fragment))
    snippets = {}
    for score, page, fragment in sorted(options, reverse=True):
        if score > 0:
            snippets.setdefault(page, fragment)
        if len(snippets) == 2:
            break
    seeds = list(map(int, snippets))
    index = visual_index(pages, profile["visual_terms"], seeds)
    selected = seeds + index["additional_pages"][:3]
    labels = [x for x in index["locations"] if x["page"] in selected]
    return dict(snippets=snippets, selected=selected, labels=labels,
                blank=index["no_text"], pages=len(pages), chars=sum(map(len, pages)))


def cache_key(study, row, profile, protocol):
    return digest(packed([VERSION, pypdf.__version__, study, row["sha256"],
                          row["doi"].lower(), profile, protocol]))


def doi_present(text, doi):
    return bool(doi and re.search(r"(?<!\d)" + re.escape(doi.lower()) +
                                  r"(?=$|\s|[.,;)](?:\s|$))", text.lower()))


def attach_inbox(study, rows, folder, db=None):
    """Match local incoming files conservatively. Leave the source ledger unchanged."""
    issues = []
    known = {r["sha256"] for r in rows if r["pdf_path"]}
    # Resolve the study only. A redirected inbox must still fail the parent check.
    inbox = study.resolve(strict=True) / "incoming"
    for file in sorted(inbox.glob("*.pdf")):
        try:
            path = file.resolve(strict=True)
            if path.parent != inbox:
                raise ValueError("Unexpected inbox path")
            sha = page_index.file_hash(path)
            if sha in known:
                issues.append((file.name, "duplicate"))
                continue
            header = folder / (sha + ".header")
            if db is not None:
                pages = page_index.read(db, sha)
                if pages is None:
                    pages = page_index.extract(path, sha)
                    page_index.save(db, sha, pages)
                text = " ".join(pages[:2])
            elif header.exists():
                text = header.read_text(encoding="utf8")
            else:
                with path.open("rb") as stream:
                    reader = pypdf.PdfReader(stream)
                    if reader.is_encrypted:
                        raise ValueError("Encrypted PDF")
                    text = " ".join(p.extract_text() or "" for p in reader.pages[:2])
                header.write_text(text, encoding="utf8")
            found = set(re.findall(r"10\.\d{4,9}/[^\s<>\"]+", text.lower()))
            candidates = [r for r in rows if r["doi"] and any(
                value.rstrip(".,;") == r["doi"].lower() for value in found)]
            if len(candidates) != 1:
                raise ValueError("Missing or ambiguous DOI")
            row = candidates[0]
            words = set(re.findall(r"\w{4,}", row["title"].casefold()))
            if len(words) < 3 or len(words.intersection(re.findall(r"\w{4,}", text.casefold()))) < .8 * len(words):
                raise ValueError("Title requires review")
            if row["pdf_path"] or row["stage"] != "retrieve":
                raise ValueError("Existing record needs manual reconciliation")
            row.update(pdf_path=path.relative_to(ROOT).as_posix(), sha256=sha)
            known.add(sha)
        except Exception as exc:
            issues.append((file.name, str(exc)))
    (folder / "inbox-issues.json").write_bytes(packed(issues))
    return len(issues)


def prepare(path, row, profile, protocol, folder, pages=None):
    key = cache_key(folder.parent.name, row, profile, protocol)
    target = folder / (key + ".json")
    if target.exists():
        saved = json.loads(target.read_bytes())
        if (saved["key"] != key or saved["checksum"] != digest(packed(saved["data"]))
                or saved["data"]["sha256"] != row["sha256"]):
            raise ValueError("Damaged cached record")
        return key, saved["data"], True
    if pages is None:
        pages = page_index.extract(path, row["sha256"])
    data = select(pages, profile)
    doi = row["doi"].lower().strip()
    data["identity_hint"] = doi_present(" ".join(pages[:2]), doi)
    data["doi"] = doi
    data["sha256"] = row["sha256"]
    save = dict(key=key, data=data, checksum=digest(packed(data)))
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(packed(save))
    tmp.replace(target)
    return key, data, False


def _indexed(rows, records, db, counts, workers):
    """Bound outstanding reads. Only the owner commits and updates the queue."""
    pending = deque()
    seen = set()
    def fail(item, exc):
        item.update(route="manual", reason=str(exc))
        counts["errors"] += 1

    def complete():
        path, item, pages, future = pending.popleft()
        try:
            if pages is None:
                pages = (future.result() if future is not None
                         else page_index.extract(path, item["sha256"]))
                page_index.save(db, item["sha256"], pages)
                counts["indexed"] += 1
            else:
                counts["reused"] += 1
            yield path, item, pages
        except Exception as exc:
            fail(item, exc)

    with (ProcessPoolExecutor(max_workers=2) if workers == 2 else nullcontext()) as pool:
        for row in rows:
            status = row["stage"]
            item = dict(group=row["group"], doi=row["doi"], stage=status, route="",
                        key="", pages="", reason="", pdf_path=row["pdf_path"], sha256=row["sha256"])
            records.append(item)
            if not row["pdf_path"]:
                item["route"] = "locate" if status == "retrieve" else "manual"
                continue
            try:
                path = source(row)
                sha = row["sha256"]
                if sha in seen:
                    item["route"] = "duplicate_check"
                    continue
                pages = page_index.read(db, sha)
                future = pool.submit(page_index.extract, path, sha) if pool and pages is None else None
                pending.append((path, item, pages, future))
                seen.add(sha)
            except Exception as exc:
                fail(item, exc)
            if len(pending) == workers:
                yield from complete()
        while pending:
            yield from complete()


def plan(study, workers=1):
    if workers not in (1, 2):
        raise ValueError("Use one or two PDF workers")
    with page_index.connect(study) as db:
        return _plan(study, workers, db)


def _plan(study, workers, db):
    start = time.perf_counter()
    folder = study / "local-review"
    folder.mkdir(exist_ok=True)
    profile = json.loads((study / "navigation.json").read_bytes())
    protocol = digest((study / "protocol.md").read_bytes())
    with (study / "reading-list.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len({x["group"] for x in rows}) != len(rows):
        raise ValueError("Duplicate reading group")
    issues = attach_inbox(study, rows, folder, db)
    counts = Counter(indexed=0, reused=0)
    records = []
    for path, item, pages in _indexed(rows, records, db, counts, workers):
        status = item["stage"]
        try:
            key, data, hit = prepare(path, item, profile, protocol, folder, pages)
            counts["cached" if hit else "parsed"] += 1
            counts["pages"] += data["pages"]
            counts["text_chars"] += data["chars"]
            counts["excerpt_chars"] += sum(map(len, data["snippets"].values()))
            counts["selected_pages"] += len(data["selected"])
            item.update(key=key, pages=",".join(map(str, data["selected"])))
            if status == "read_pending_review":
                item["route"] = "already_read"
            elif status not in ("local_pending_review", "retrieve"):
                item["route"] = "manual"
            elif data["blank"] or not data["identity_hint"] or not data["snippets"]:
                item["route"] = "manual"
                item["reason"] = "Check page text, DOI and visual evidence"
            else:
                item["route"] = "check_rights"
        except Exception as exc:
            item.update(route="manual", reason=str(exc))
            counts["errors"] += 1
    summary = dict(rows=len(rows), inbox_issues=issues, routes=dict(Counter(r["route"] for r in records)),
                   fts5=page_index.has_fts(db), workers=workers,
                   **counts, seconds=round(time.perf_counter()-start, 3), model_calls=0)
    with (folder / "queue.tmp").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames="group doi stage route key pages reason pdf_path sha256".split())
        writer.writeheader()
        writer.writerows(records)
    (folder / "queue.tmp").replace(folder / "queue.csv")
    summary["queue_hash"] = page_index.file_hash(folder / "queue.csv")
    summary["ledger_hash"] = page_index.file_hash(study / "reading-list.csv")
    (folder / "summary.tmp").write_bytes(packed(summary))
    (folder / "summary.tmp").replace(folder / "summary.json")
    return summary


def search(study, phrase, *, exact=False, limit=20):
    folder = study / "local-review"
    queue = folder / "queue.csv"
    summary = json.loads((folder / "summary.json").read_bytes())
    if (summary.get("queue_hash") != page_index.file_hash(queue)
            or summary.get("ledger_hash") != page_index.file_hash(study / "reading-list.csv")):
        raise ValueError("Rerun local review for the current reading list")
    documents = {}
    with queue.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["key"]:
                source(row)
                documents[row["sha256"]] = row["group"]
    with page_index.connect(study, readonly=True) as db:
        return page_index.find(db, documents, phrase, exact=exact, limit=limit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study")
    parser.add_argument("--workers", choices=(1, 2), type=int, default=1)
    parser.add_argument("--find", help="Search only this study and show page numbers")
    parser.add_argument("--exact", action="store_true", help="Require the exact normalized text")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    if args.exact and args.find is None:
        parser.error("--exact requires --find")
    study = study_folder(args.study)
    result = (plan(study, args.workers) if args.find is None
              else search(study, args.find, exact=args.exact, limit=args.limit))
    print(json.dumps(result))
