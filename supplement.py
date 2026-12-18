"""Validate additional search exports without synthesizing WoS accession numbers."""
import csv
from datetime import date
from hashlib import sha256
from io import StringIO
import json
import re
from research import clean_doi


def parse(database, data):
    if database == "OpenAlex":
        source = json.loads(data)
        if source["meta"]["count"] != len(source["results"]):
            raise ValueError("Incomplete OpenAlex export")
        for row in source["results"]:
            if not re.fullmatch(r"https://openalex\.org/W\d+", row["id"]):
                raise ValueError("Invalid OpenAlex identifier")
            yield row["id"], row["title"], row["doi"], row.get("publication_year")
        return
    for row in csv.DictReader(StringIO(data.decode("utf-8-sig"))):
        if database == "Scopus":
            if not re.fullmatch(r"2-s2\.0-\d+", row["EID"]):
                raise ValueError("Invalid Scopus EID")
            yield "Scopus:" + row["EID"], row["Title"], row["DOI"], row["Year"]
        elif database == "IEEE":
            m = re.search(r"[?&](arnumber|fileName)=(\d+)(?:\.pdf)?(?:&|$)", row["PDF Link"])
            if not m:
                raise ValueError("Missing IEEE identifier")
            key = "IEEE:" + ("chapter-" if m[1] == "fileName" else "") + m[2]
            yield key, row["Document Title"], row["DOI"], row["Publication Year"]
        else:
            raise ValueError("Unsupported search source")


def merge(path, records, config):
    """Merge by exact source ID or DOI. Explicit crosswalks require a recorded reason."""
    import review
    runs = []
    by_id = {uid: uid for uid in records}
    by_doi = {}
    primary_count = len(records)
    aliases = config.get("aliases", {})
    used = set()
    for uid, record in records.items():
        doi = clean_doi(record["DI"])
        if re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            by_doi.setdefault(doi, set()).add(uid)
    files = set()
    for run in config["runs"]:
        name = run["file"]
        f = (path / name).resolve(strict=True)
        if (not f.is_relative_to(path.resolve()) or f in files or not run["query"].strip()
                or date.fromisoformat(run["date"]) > date.today()):
            raise ValueError("Invalid supplementary search provenance")
        files.add(f)
        data = f.read_bytes()
        if sha256(data).hexdigest() != run["sha256"]:
            raise ValueError("Changed supplementary export")
        rows = list(parse(run["database"], data))
        if not rows or len(rows) != run["count"] or len({r[0] for r in rows}) != len(rows):
            raise ValueError("Incomplete or duplicate source IDs in export")
        before = len(records)
        for uid, title, value, year in rows:
            doi = clean_doi(value or "")
            if not (title or "").strip() or (doi and not re.fullmatch(r"10\.\d{4,9}/\S+", doi)):
                raise ValueError("Invalid supplementary title or DOI")
            targets = by_doi.get(doi, set()) | ({by_id[uid]} if uid in by_id else set())
            if uid in aliases:
                link = aliases[uid]
                if link["target"] not in records or not link["reason"].strip():
                    raise ValueError("Unsupported identifier crosswalk")
                targets.add(link["target"])
                used.add(uid)
            if len(targets) > 1:
                raise ValueError("Ambiguous supplementary identity")
            key = next(iter(targets), uid)
            if key in records:
                original = clean_doi(records[key]["DI"])
                if doi and re.fullmatch(r"10\.\d{4,9}/\S+", original) and original != doi:
                    raise ValueError("Conflicting DOI for source ID")
            else:
                records[key] = dict(dict.fromkeys(review.FIELDS, ""), UT=key, DI=doi,
                                    TI=title.strip(), PY=str(year or ""))
            by_id[uid] = key
            if doi:
                by_doi.setdefault(doi, set()).add(key)
        runs.append(dict(database=run["database"], count=len(rows), added=len(records)-before))
    if set(aliases) != used or not files:
        raise ValueError("Unknown aliases or missing search files")
    return dict(primary=primary_count, added=len(records)-primary_count, runs=runs, identifiers=by_id)


def load(path, records):
    file = path / "supplement.json"
    if not file.exists():
        return None
    data = file.read_bytes()
    key = sha256(data).hexdigest()
    from prisma import current
    protocol = current(path)
    bindings = [line for line in protocol["text"].splitlines()
                if line.startswith("Supplement SHA256 ")] if protocol else []
    if bindings != [f"Supplement SHA256 {key}"]:
        raise ValueError("Supplement must be bound to the registered protocol")
    config = json.loads(data)
    if any(link.get("approved") is not True for link in config.get("aliases", {}).values()):
        raise ValueError("Manual crosswalks need explicit approval before import")
    result = merge(path, records, config)
    result["digest"] = key
    return result


def primary_binding(path, protocol_digest):
    """Retain a named primary run ledger only when all three source files still match."""
    files = ("search-runs.csv", "searches.csv", "generated/manifest.csv")
    hashes = [sha256((path / name).read_bytes()).hexdigest() for name in files]
    fingerprint = sha256(" ".join(hashes).encode()).hexdigest()
    return f"Primary search SHA256 {protocol_digest} {fingerprint}"


def primary_protocol(path, protocol):
    from prisma import versions
    bindings = [line for line in protocol["text"].splitlines() if line.startswith("Primary search SHA256 ")]
    if not bindings:
        return protocol["digest"]
    for previous in versions(path)[:-1]:
        if bindings == [primary_binding(path, previous["digest"])]:
            return previous["digest"]
    raise ValueError("Primary search history or files do not match the registered amendment")


def preview(path, name):
    """Calculate a proposed amendment without changing the registered pool or any decisions."""
    import prisma
    import review
    proposal = (path / name).resolve(strict=True)
    if not proposal.is_relative_to(path.resolve()) or (path / "supplement.json").exists():
        raise ValueError("Expected a local proposal before activating a supplement")
    counts = prisma.report(path)
    records, _ = review.imported(path)
    data = proposal.read_bytes()
    config = json.loads(data)
    result = merge(path, records, config)
    ids = result.pop("identifiers")
    bindings = ["Supplement SHA256 " + sha256(data).hexdigest()]
    if (path / "search-runs.csv").exists():
        bindings.append(primary_binding(path, counts["protocol"]))
    return dict(preview=True, **result, groups=len(records), distinct_ids=len(ids),
                combined_raw=counts["raw_records"] + sum(run["count"] for run in result["runs"]),
                pending_crosswalks=sorted(uid for uid, link in config.get("aliases", {}).items()
                                          if link.get("approved") is not True),
                protocol_lines=bindings)
