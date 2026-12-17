import unittest
from uuid import uuid4

import review as r

SAMPLE = """FN Clarivate Web of Science
VR 1.0
PT J
AU Test, A
   Test, B
TI Sample
   title
DI 10.0000/example
UT WOS:DEMO1
ER

EF
"""


class ReviewTests(unittest.TestCase):
    def test_incomplete(self):
        for fragment in ("ER\n", "EF\n", "UT WOS:DEMO1\n"):
            with self.assertRaises(ValueError):
                list(r.parse(SAMPLE.replace(fragment, "").encode(), "test"))

    def test_end_to_end(self):
        p = r.ROOT / ("synthetic-" + uuid4().hex)
        r.initialize(p)
        with self.assertRaises(FileExistsError):
            r.initialize(p)
        a = p / "raw/a.txt"
        a.write_text(SAMPLE, encoding="utf-8-sig")
        (p / "raw/b.txt").write_text(SAMPLE, encoding="utf8")
        (p / "raw/c.txt").write_text(SAMPLE.replace("DEMO1", "DEMO2"), encoding="utf8")
        r.ingest(p)
        rows = r.read_table(p / "generated/records.csv")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["TI"], "Sample title")
        self.assertEqual(rows[0]["AU"], "Test, A; Test, B")
        self.assertEqual(len(r.read_table(p / "generated/review_pairs.csv")), 2)
        self.assertTrue(r.audit(p))
        (p / "draft.md").write_text("Synthetic [[E1]]", encoding="utf8")
        self.assertTrue(r.audit(p))
        uid = rows[0]["UT"]
        r.write_table(p / "decisions.csv", r.SCHEMA["decisions"].split(), [
            dict(UT=uid, stage="full", decision="include", reason="demo",
                 reviewer="test", date="2026-12-16")])
        for state in ("no", "yes"):
            r.write_table(p / "evidence.csv", r.SCHEMA["evidence"].split(), [
                dict(UT=uid, id="E1", locator="p.1", finding="demo", verified=state)])
            self.assertEqual(bool(r.audit(p)), state == "no")
        r.ingest(p)
        self.assertEqual(r.audit(p), [])
        a.write_text(SAMPLE.replace("Sample", "Changed"), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "changed"):
            r.audit(p)
