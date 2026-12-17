"""Synthetic WoS session with a base search and disjoint sensitivity additions."""
import unittest
from uuid import uuid4

import prisma
import review
from test_review import SAMPLE


class SearchCoverageTests(unittest.TestCase):
    def setUp(self):
        self.path = review.ROOT / ("coverage-" + uuid4().hex)
        review.initialize(self.path)
        (self.path / "protocol.md").write_text("Synthetic disjoint inputs", encoding="utf8")
        version = prisma.register(self.path, "systematic", "Synthetic session")
        common = dict(date="2026-12-17", database="WoS", indexes="SCI", filters="none")
        base = dict(common, protocol=version["digest"], role="input", hits="1")
        self.runs = [dict(base, label="main", expanded_query="TS=(a)"),
                     dict(base, label="extra", expanded_query="TS=(b) NOT TS=(a)"),
                     dict(base, label="combined", expanded_query="TS=(a OR b)", hits="2", role="check")]
        self.searches = [dict(common, query=r["expanded_query"], hits="1",
                              file=r["label"] + ".txt", range="1-1") for r in self.runs[:2]]
        (self.path / "raw/extra.txt").write_text(SAMPLE, encoding="utf8")
        self.log(self.runs, self.searches[1:])

    def log(self, runs, searches):
        review.write_table(self.path / "search-runs.csv", list(self.runs[0]), runs)
        review.write_table(self.path / "searches.csv", review.SCHEMA["searches"].split(), searches)
        review.ingest(self.path)

    def test_missing_entire_search(self):
        result = prisma.report(self.path)
        self.assertEqual(result["coverage"], dict(expected=2, imported=1, missing=["main"]))
        with self.assertRaisesRegex(ValueError, "Missing search runs: main"):
            prisma.report(self.path, final=True)

    def test_complete_disjoint_searches(self):
        (self.path / "raw/main.txt").write_text(SAMPLE.replace("DEMO1", "DEMO2"), encoding="utf8")
        self.log(self.runs, self.searches)
        self.assertEqual(prisma.report(self.path)["coverage"], dict(expected=2, imported=2, missing=[]))
        with self.assertRaisesRegex(ValueError, "Pending PRISMA"):
            prisma.report(self.path, final=True)

    def test_session_mismatch_or_unplanned_export(self):
        for change in (dict(protocol="old"), dict(role="typo"), dict(label="main"),
                       dict(hits="2"), dict(filters="different"), dict(hits="-1"),
                       dict(expanded_query=""), dict(expanded_query="TS=(a)")):
            with self.subTest(change=change):
                self.log([self.runs[0], self.runs[1] | change], self.searches[1:])
                with self.assertRaises(ValueError):
                    prisma.report(self.path)

    def test_overlap_in_disjoint_inputs(self):
        (self.path / "raw/main.txt").write_text(SAMPLE, encoding="utf8")
        self.log(self.runs, self.searches)
        with self.assertRaisesRegex(ValueError, "Repeated UT"):
            prisma.report(self.path)
