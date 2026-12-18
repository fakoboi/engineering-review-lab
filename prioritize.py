"""Rank every record locally using title and author keywords only."""
import argparse
import re
from pathlib import Path

import review
import manuscript
from workflow import digest


def words(text):
    return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "


def rank(records, concepts):
    if not isinstance(concepts,dict) or not concepts:
        raise ValueError("Expected named concept groups")
    for key, terms in concepts.items():
        if (not key.strip() or not isinstance(terms,list) or not terms
                or not all(isinstance(t,str) and words(t).strip() for t in terms)):
            raise ValueError("Invalid search terms")
    rows = []
    for uid, record in records.items():
        fields = [words(record.get(k) or "") for k in ("TI","DE")]
        hits = [key for key,terms in concepts.items()
                if any(words(t) in field for t in terms for field in fields)]
        rows.append(dict(UT=uid, score=len(hits), concepts=" | ".join(hits)))
    return sorted(rows,key=lambda r:(-r["score"],r["UT"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("concepts",type=Path)
    parser.add_argument("--queue",type=Path)
    args=parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}",args.project):
        parser.error("Invalid project slug")
    path=review.ROOT/args.project
    records,_=review.imported(path)
    if args.queue:
        ids=[r["UT"] for r in review.read_table(args.queue)]
        if not ids or len(ids)!=len(set(ids)) or not set(ids)<=set(records):
            parser.error("Empty, duplicate or unknown queue ID")
        records={uid:records[uid] for uid in ids}
    terms=manuscript.load(args.concepts)
    rows=rank(records,terms)
    out=path/"generated"/("priority-"+digest([list(terms.items()),rows])[:16]+".csv")
    review.write_table(out,["UT","score","concepts"],rows)
    print(len(rows),out)


if __name__=="__main__":
    main()
