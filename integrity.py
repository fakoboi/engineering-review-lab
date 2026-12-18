"""Opt-in, DOI-only checks against Crossref and OpenAlex."""
import argparse
from datetime import datetime, timezone
from html import unescape
import json
import re
import time
import unicodedata
from urllib.parse import quote
from urllib.request import urlopen, Request

import review
from workflow import digest


def doi(text):
    if not isinstance(text, str):
        return ""
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text.strip(), flags=re.I)
    return value.lower() if re.fullmatch(r"10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+", value) else ""


def title(text):
    value = unicodedata.normalize("NFKC", unescape(text)).casefold()
    return re.sub(r"[\W_]+", "", re.sub(r"</?[a-z][^>]*>", "", value))


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "EngineeringReviewLab/0.1"}), timeout=15) as response:
        return json.load(response)


def inspect(record, get=fetch):
    key = doi(record["DI"])
    result = dict(UT=record["UT"], doi=key, checked=datetime.now(timezone.utc).isoformat(),
                  identity="unknown", crossref="unknown", openalex="unknown", notices=[], errors=[])
    if not key:
        result["status"] = "invalid_doi" if record["DI"].strip() else "missing_doi"
        return result
    slug = quote(key, safe="/()")
    try:
        m = get("https://api.crossref.org/works/" + slug)["message"]
        if doi(m["DOI"]) != key:
            raise ValueError("Crossref DOI mismatch")
        if not isinstance(m.get("title"), list) or not isinstance(m["title"][0], str):
            raise ValueError("Crossref title missing")
        label = m["title"][0]
        result["identity"] = ("match" if title(label) and title(label) == title(record["TI"])
                              else "title_mismatch")
        notices = []
        for side in ("updated-by", "update-to"):
            for item in m.get(side, []):
                kind = item["type"].lower()
                notices.append(dict(direction=side, type=kind, doi=doi(item.get("DOI")),
                                    source=item.get("source", "crossref")))
        result["notices"] = notices
        result["crossref"] = "no_signal"
        if notices:
            result["crossref"] = "update"
            if any(x["direction"] == "updated-by" and x["type"] in ("retraction", "withdrawal")
                   for x in notices):
                result["crossref"] = "retraction"
    except (OSError, KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
        result["errors"].append(f"Crossref: {exc}")
    try:
        m = get("https://api.openalex.org/works/https://doi.org/" + slug + "?select=doi,is_retracted")
        if doi(m["doi"]) != key or type(m["is_retracted"]) is not bool:
            raise ValueError("OpenAlex identity or status missing")
        result["openalex"] = "retraction" if m["is_retracted"] else "no_signal"
    except (OSError, KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
        result["errors"].append(f"OpenAlex: {exc}")
    if "retraction" in (result["openalex"], result["crossref"]):
        result["status"] = "retraction_signal"
    elif result["errors"]:
        result["status"] = "unknown"
    elif result["identity"] != "match":
        result["status"] = "title_mismatch"
    elif result["notices"]:
        result["status"] = "review_update"
    else:
        result["status"] = "no_signal"
    return result


def run(path, get=fetch):
    records, pairs = review.imported(path)
    if any(r["field"].startswith("conflict_") for r in pairs):
        raise ValueError("Conflicting WoS sources")
    signature = digest(records)
    folder = path/"integrity"
    folder.mkdir(exist_ok=True)
    rows = []
    for idx, r in enumerate(records.values()):
        if idx and get is fetch:
            time.sleep(1)
        rows.append(inspect(r, get))
    payload = dict(records=signature, checks=rows)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    # Exclusive creation preserves earlier reports even on coarse Windows clocks.
    # The suffix sorts after the original .json for gate() below.
    for seq in range(10000):
        suffix = f"_{seq:04d}" if seq else ""
        out = folder / f"{stamp}{suffix}.json"
        try:
            stream = out.open("x", encoding="utf8")
        except FileExistsError:
            if seq == 9999:
                raise
            continue
        break
    with stream:
        json.dump(dict(payload=payload, checksum=digest(payload)), stream, indent=2, ensure_ascii=False)
    return out, rows


def gate(path):
    records, _ = review.imported(path)
    snapshots = sorted((path/"integrity").glob("*.json"))
    if not snapshots:
        raise ValueError("No DOI check available")
    report = json.loads(snapshots[-1].read_text(encoding="utf8"))
    data = report["payload"]
    if (digest(data) != report["checksum"] or digest(records) != data["records"]
            or list(records) != [r["UT"] for r in data["checks"]]):
        raise ValueError("Stale or altered DOI check")
    included = {r["UT"] for r in review.read_table(path/"decisions.csv")
                if r["stage"] == "full" and r["decision"] == "include"}
    manual = path/"doi_reviews.csv"
    overrides = set()
    if manual.is_file():
        for row in review.read_table(manual):
            if row["checksum"] != report["checksum"]:
                continue
            if (row["UT"] in overrides or row["UT"] not in records or row["verdict"] != "resolved"
                    or not all(row[k].strip() for k in ("reviewer", "source", "reason", "date"))):
                raise ValueError("Invalid or duplicate DOI review")
            overrides.add(row["UT"])
    problems = [f"{r['UT']} {r['status']}" for r in data["checks"]
                if r["UT"] in included and r["status"] != "no_signal"
                and (r["UT"] not in overrides or r["status"] == "retraction_signal")]
    if problems:
        raise ValueError("Resolve DOI checks before delivery: " + ", ".join(problems))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--online", action="store_true", help="Send only DOIs to Crossref and OpenAlex")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid project slug")
    path = review.ROOT/args.project
    if args.online:
        report, rows = run(path)
        print(report)
        for row in rows:
            print(row["doi"], row["status"], row["errors"])
    else:
        gate(path)
        print("No unresolved flags on included records in the saved check.")
