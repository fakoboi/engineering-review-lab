"""Synthetic publication, protocol and selection references."""
import unittest

import claims
import journal
import manuscript as ms
import prisma
import review
from test_manuscript import fixture, write, feedback, PROFILE, simulate_ledger


class SupportTests(unittest.TestCase):
    def setUp(self):
        self.path = p = fixture()
        (p/"protocol.md").write_text("## Design\nSynthetic design only.\n", encoding="utf8")
        prisma.register(p, "systematic", "synthetic only")
        records = list(review.imported(p)[0])
        write(p, "searches", [dict(date="2025-01-01", database="Synthetic", indexes="X",
                                  query="motor", filters="none", hits=2, file="test.txt", range="1-2")])
        one, two = review.read_table(p/"decisions.csv")
        write(p, "decisions", [dict(one, stage="screen"), one,
                               dict(two, stage="screen", decision="exclude")])
        review.write_table(p/"reports.csv", prisma.REPORT_FIELDS, [
            dict(UT=records[0], report_id="r1", retrieval="retrieved", study_id="s1")])
        self.rows = [
            dict(id=k, UT=u, locator=l, finding=f, verified="yes", limitations="Synthetic")
            for k, u, l, f in [
                ("B1", records[1], "p. 2, Fig. 1", "Context only"),
                ("M1", "protocol", "Design", "Synthetic design only."),
                ("C1", "prisma", "screened_pool", "screened_pool=2")]]
        self.save_rows()
        self.excerpts = review.read_table(p/"excerpts.csv") + [
            dict(UT=r["UT"], locator=r["locator"], text=r["finding"], approved="yes")
            for r in self.rows[1:]]
        write(p, "excerpts", self.excerpts)
        self.draft = ("# Example\n## Introduction\nContext only [[B1]]\n"
                      "## Methods\nSynthetic design only. [[M1]]\n\nScreened 2 records. [[C1]]\n"
                      "## Results\nPower 25 W [[E1]]\n")
        (p/"draft.md").write_text(self.draft, encoding="utf8")

    def save_rows(self):
        review.write_table(self.path/"support.csv", review.SCHEMA["evidence"].split(), self.rows)

    def test_distinct_sources_and_revision(self):
        p = self.path
        self.assertEqual(claims.support_errors(p, self.draft), [])
        ms.snapshot(p, "synthetic-writer", "synthetic evidence")
        self.assertEqual(len(list(ms.packets(ms.current(p)))), 4)
        ms.submit(p, feedback(p))
        ms.gate(p)
        self.assertTrue(claims.check(p))
        simulate_ledger(p)
        self.assertEqual(claims.check(p), [])
        out = journal.render(p, self.draft, dict(PROFILE, sections=["Introduction", "Methods", "Results"]))
        self.assertEqual(out["article.html"].count("https://doi.org/"), 2)
        self.assertNotIn("[[", out["article.html"] + out["article.rtf"])
        self.rows[0]["limitations"] = "Changed"
        self.save_rows()
        self.assertTrue(claims.check(p))
        with self.assertRaisesRegex(ValueError, "stale"):
            ms.current(p)

    def test_background_cannot_substitute(self):
        for change in ("B1", "M1", "C1", "E2", "B99"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ms.state(self.path, self.draft.replace("E1", change))
        with self.assertRaisesRegex(ValueError, "Wrong section"):
            ms.state(self.path, self.draft + "\nAnother result [[B1]]")
        self.rows[0]["verified"] = "no"
        self.save_rows()
        self.assertTrue(claims.support_errors(self.path, self.draft))

    def test_fabricated_counts_or_protocol(self):
        with self.assertRaisesRegex(ValueError, "count"):
            ms.state(self.path, self.draft.replace("Screened 2", "Screened 99"))
        self.excerpts[-1]["text"] = "screened_pool=99"
        write(self.path, "excerpts", self.excerpts)
        with self.assertRaisesRegex(ValueError, "count"):
            ms.state(self.path)
        self.excerpts[-1]["text"] = "screened_pool=2"
        self.excerpts[-2]["text"] = "Invented methods"
        write(self.path, "excerpts", self.excerpts)
        with self.assertRaisesRegex(ValueError, "protocol"):
            ms.state(self.path)
