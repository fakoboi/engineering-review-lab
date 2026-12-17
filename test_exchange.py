import csv
from types import SimpleNamespace
import unittest
from uuid import uuid4

import exchange
import review
from tools import asreview_order


def study():
    p = review.ROOT/("exchange-" + uuid4().hex)
    review.initialize(p)
    records = [
        ("Battery cooling", "liquid thermal battery", "include"),
        ("Concrete bridge", "concrete aggregate bridge", "exclude"),
        ("Battery thermal design", "liquid battery cooling", "include"),
        ("Bridge load", "concrete bridge beam", "exclude"),
        ("Liquid cooling", "thermal battery cooling", "include"),
        ("Concrete compression", "bridge aggregate strength", "exclude"),
    ]
    blocks, labels = [], {}
    for n, (title, abstract, decision) in enumerate(records):
        uid = f"WOS:TEST{n}"
        labels[uid] = decision
        blocks.append(f"PT J\nTI {title}\nAU Test, A\n   Test, B\nDT Article\n"
                      f"SO Journal\nPY 2025\nVL 9\nAR 101\nAB {abstract}\n"
                      f"DE alpha; beta\nDI 10.0000/demo{n}\nUT {uid}\nER\n")
    (p/"raw/test.txt").write_text("FN Synthetic\n"+"".join(blocks)+"EF\n", encoding="utf8")
    review.ingest(p)
    log = dict(date="2026-12-17", database="synthetic", indexes="test", query="demo",
               filters="none", hits=6, file="test.txt", range="1-6")
    review.write_table(p/"searches.csv", review.SCHEMA["searches"].split(), [log])
    return p, labels


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.path, self.labels = study()
        self.folder = exchange.export(self.path)
        self.mapping = [dict(r, record_id=str(i+10)) for i,r in
                        enumerate(review.read_table(self.folder/"mapping.csv"))]

    def test_ris_and_bom_free_csv(self):
        text = (self.folder/"zotero.ris").read_text(encoding="utf8")
        self.assertEqual(text.count("TY  - JOUR"), 6)
        self.assertEqual(text.count("ER  - "), 6)
        self.assertIn("AU  - Test, A\nAU  - Test, B", text)
        self.assertIn("AN  - WOS:TEST0", text)
        self.assertIn("SP  - 101", text)
        data = (self.folder/"asreview.csv").read_text(encoding="utf8")
        self.assertEqual(next(csv.DictReader(data.splitlines()))["title"], "Battery cooling")
        # Reproduce the first-field regression independently of spreadsheet decoding.
        self.assertNotIn("title", next(csv.DictReader(("\ufeff"+data).splitlines())))
        self.assertNotIn("included", data.splitlines()[0])

    def test_priority_is_not_a_decision(self):
        f = self.folder/"order.csv"
        review.write_table(f, list(self.mapping[0]), reversed(self.mapping))
        result = review.read_table(exchange.ranking(self.path,f))
        self.assertEqual(result[0]["UT"], "WOS:TEST5")
        self.assertEqual(result[0]["record_id"], "15")
        self.assertEqual(review.read_table(self.path/"decisions.csv"), [])
        for field, value in (("batch","wrong"), ("wos_ut","WOS:BAD"),
                             ("dataset_row","6"), ("record_id","11")):
            rows = [dict(self.mapping[0], **{field:value})] + self.mapping[1:]
            review.write_table(f, list(rows[0]), rows)
            with self.assertRaises(ValueError):
                exchange.ranking(self.path, f)
        review.write_table(f, list(self.mapping[0]), self.mapping[:-1])
        with self.assertRaises(ValueError):
            exchange.ranking(self.path,f)

    def test_reader_match_and_label_guards(self):
        rows = review.read_table(self.folder/"asreview.csv")
        records = [SimpleNamespace(dataset_row=i, record_id=i+8, **r) for i,r in enumerate(rows)]
        self.assertEqual(asreview_order.match(rows, reversed(records))[0]["record_id"], 8)
        records[0].title = ""
        with self.assertRaisesRegex(ValueError, "changed"):
            asreview_order.match(rows, records)
        seeds = [dict(UT=r["wos_ut"], batch=r["batch"], decision=self.labels[r["wos_ut"]])
                 for r in rows[:2]]
        self.assertEqual(asreview_order.seeds(rows, seeds), {0:1,1:0})
        for bad in (seeds[:1], seeds*2, [seeds[0], dict(seeds[1], batch="old")]):
            with self.assertRaises(ValueError):
                asreview_order.seeds(rows, bad)

    def test_stale_manifest_or_search(self):
        f = self.path/"raw/test.txt"
        f.write_bytes(f.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            exchange.export(self.path)
        review.ingest(self.path)
        review.write_table(self.path/"searches.csv",review.SCHEMA["searches"].split(),[])
        with self.assertRaisesRegex(ValueError,"Missing search"):
            exchange.export(self.path)
