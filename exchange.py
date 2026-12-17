"""Local bibliographic exchange. Rankings are proposals, never decisions."""
import argparse
from pathlib import Path
import re

import prisma
import review
from workflow import digest

COLUMNS = "title abstract authors year doi keywords wos_ut batch".split()
TYPES = {"J": "JOUR", "B": "BOOK", "S": "SER", "P": "PAT", "C": "CONF"}


def dataset(path):
    records, pairs = review.imported(path)
    manifest = review.read_table(path/"generated/manifest.csv")
    total = prisma.reconcile(manifest, review.read_table(path/"searches.csv"))
    if any(r["field"].startswith("conflict_") for r in pairs):
        raise ValueError("Resolve conflicting WoS records before exchange")
    extra = {}
    for entry in manifest:
        name = entry["file"]
        for row in review.parse((path/"raw"/name).read_bytes(), name,
                                "UT PT DT VL IS BP EP AR".split()):
            uid = row["UT"]
            if uid in extra and row != extra[uid]:
                raise ValueError(f"Conflicting type or pagination for {uid}")
            extra[uid] = row
    batch = digest([manifest, list(records), COLUMNS])
    rows = []
    for uid, record in records.items():
        row = dict(zip(COLUMNS, [record[k] for k in ("TI", "AB", "AU", "PY", "DI", "DE")]
                       + [uid, batch], strict=True))
        rows.append(row)
    return rows, extra, total


def ris(row, fields, source):
    kind = TYPES.get(fields["PT"], "GEN")
    if "Proceedings Paper" in fields["DT"]:
        kind = "CONF"
    if "Book Chapter" in fields["DT"]:
        kind = "CHAP"
    pairs = [("TY", kind), ("AN", row["wos_ut"]), ("TI", row["title"])]
    pairs.extend(("AU", s.strip()) for s in row["authors"].split(";"))
    pairs.extend([("T2", source), ("PY", row["year"]), ("DO", row["doi"]),
                  ("VL", fields["VL"]), ("IS", fields["IS"]),
                  ("SP", fields["BP"] or fields["AR"]), ("EP", fields["EP"]),
                  ("AB", row["abstract"])])
    pairs.extend(("KW", s.strip()) for s in row["keywords"].split(";"))
    if any(len(value.splitlines()) > 1 or "\0" in value for _, value in pairs):
        raise ValueError("Unexpected RIS line break")
    return "".join(f"{tag}  - {value}\n" for tag, value in pairs if value) + "ER  - \n\n"


def export(path):
    rows, extra, total = dataset(path)
    records, _ = review.imported(path)
    text = "".join(ris(row, extra[row["wos_ut"]], records[row["wos_ut"]]["SO"])
                   for row in rows)
    folder = path/"generated"/("exchange-" + rows[0]["batch"][:16])
    folder.mkdir(exist_ok=True)
    (folder/"zotero.ris").write_text(text, encoding="utf8", newline="\n")
    # ASReview's delimiter detection can keep the BOM on the first field name.
    review.write_table(folder/"asreview.csv", COLUMNS, rows, encoding="utf8")
    review.write_table(folder/"mapping.csv", ["dataset_row", "wos_ut", "batch"],
                       [dict(dataset_row=i, wos_ut=r["wos_ut"], batch=r["batch"])
                        for i, r in enumerate(rows)])
    print(f"exported={total} unique={len(rows)} repeated={total-len(rows)}")
    return folder


def ranking(path, ranked):
    """Accept a full, ordered, unlabelled export with original row keys."""
    rows, _, _ = dataset(path)
    incoming = review.read_table(ranked)
    if len(incoming) != len(rows):
        raise ValueError("Incomplete ranking")
    result, seen, ids = [], set(), set()
    for rank, r in enumerate(incoming, 1):
        key = r.get("dataset_row", "")
        rid = r.get("record_id", "")
        if (not re.fullmatch(r"0|[1-9][0-9]*", key or "") or int(key) >= len(rows)
                or not re.fullmatch(r"0|[1-9][0-9]*", rid or "")
                or key in seen or rid in ids):
            raise ValueError("Unknown or duplicate ASReview row")
        source = rows[int(key)]
        if any(r.get(k) != source[k] for k in ("batch", "wos_ut")):
            raise ValueError("Stale or mismatched ASReview mapping")
        seen.add(key)
        ids.add(rid)
        result.append(dict(rank=rank, UT=source["wos_ut"], record_id=rid,
                           dataset_row=key, batch=source["batch"]))
    out = path/"generated"/f"priority-{digest(result)[:16]}.csv"
    review.write_table(out, list(result[0]), result)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--ranking", type=Path)
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid project slug")
    path = review.ROOT/args.project
    print(ranking(path, args.ranking) if args.ranking else export(path))
