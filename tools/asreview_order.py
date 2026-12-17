"""Optional offline ASReview 3.1.2 runner, outside the core environment."""
import argparse
import csv
from pathlib import Path


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def match(rows, records):
    mapping = {}
    for record in records:
        i = record.dataset_row
        if i in mapping or i is None or not 0 <= i < len(rows):
            raise ValueError("Ambiguous dataset_row")
        r = rows[i]
        if (r["title"] != record.title or r["doi"] != (record.doi or "")
                or r["abstract"] != (record.abstract or "")):
            raise ValueError("ASReview data changed during import")
        mapping[i] = dict(record_id=record.record_id, dataset_row=i,
                          wos_ut=r["wos_ut"], batch=r["batch"])
    if not mapping or len(mapping) != len(rows):
        raise ValueError("Incomplete ASReview data")
    return [mapping[i] for i in range(len(rows))]


def seeds(rows, labels):
    ids = {r["wos_ut"]: i for i, r in enumerate(rows)}
    result = {}
    for item in labels:
        uid = item["UT"]
        if (uid not in ids or ids[uid] in result or item["decision"] not in ("include", "exclude")
                or item["batch"] != rows[ids[uid]]["batch"]):
            raise ValueError("Unknown, stale or duplicate seed")
        result[ids[uid]] = int(item["decision"] == "include")
    if set(result.values()) != {0, 1}:
        raise ValueError("Need both included and excluded examples")
    return result


def run(dataset, labels=None):
    import asreview
    import pandas as pd
    from asreview.models import classifiers, feature_extractors, queriers

    rows = read(dataset)
    db = asreview.load_dataset(dataset)
    mapping = match(rows, db.input.get_records())
    if labels is None:
        order = queriers.Random(random_state=7).query(rows)
    else:
        known = seeds(rows, read(labels))
        x = feature_extractors.Tfidf().fit_transform(pd.DataFrame(rows))
        model = classifiers.NaiveBayes().fit(x[list(known)], list(known.values()))
        ranked = queriers.Max().query(model.predict_proba(x)[:, 1])
        order = [i for i in ranked if i not in known] + list(known)
    return [mapping[i] for i in order]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seeds", type=Path)
    args = parser.parse_args()
    ranked = run(args.dataset, args.seeds)
    with args.output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(ranked[0]))
        writer.writeheader()
        writer.writerows(ranked)
    print("records", len(ranked), "method", "TF-IDF/NB" if args.seeds else "random baseline")
