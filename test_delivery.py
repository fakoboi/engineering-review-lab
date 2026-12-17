import unittest
from uuid import uuid4

import claims
import review
import verify
from test_review import SAMPLE


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.path = review.ROOT / ("delivery-" + uuid4().hex)
        review.initialize(self.path)
        (self.path / "raw/example.txt").write_text(SAMPLE, encoding="utf8")
        review.ingest(self.path)
        self.draft = self.path / "draft.md"
        self.draft.write_text("# Result\n\nLatency was 10 ms [[E1]].", encoding="utf8")
        self.write("decisions", dict(UT="WOS:DEMO1", stage="full", decision="include",
                                     reason="synthetic", reviewer="test", date="2026-12-16"))
        self.evidence = dict(id="E1", UT="WOS:DEMO1", locator="p. 3", finding="10 ms",
                             limitations="simulation", verified="yes")
        self.write("evidence", self.evidence)

    def write(self, name, row):
        review.write_table(self.path / (name + ".csv"), review.SCHEMA[name].split(), [row])

    def approve_fixture(self):
        item = next(claims.candidates(self.path))
        self.write("claim_reviews", dict(digest=item["digest"], verdict="supported",
                                         reviewer="synthetic", source_note="fixture only"))

    def test_unmarked_paragraph_and_orphan_marker(self):
        self.draft.write_text("Valid [[E1]]\n\nUnsupported.\n\n[[E1]]", encoding="utf8")
        issues = review.audit(self.path)
        self.assertIn("Line 3: missing evidence marker", issues)
        self.assertIn("Line 5: evidence without claim text", issues)

    def test_changed_claim_or_source_needs_new_review(self):
        with self.assertRaisesRegex(ValueError, "human review"):
            verify.check_study(self.path)
        self.approve_fixture()
        verify.check_study(self.path)
        self.draft.write_text("Latency fell by 10 ms [[E1]].", encoding="utf8")
        self.assertTrue(claims.check(self.path))
        self.approve_fixture()
        self.write("evidence", dict(self.evidence, locator="p. 4"))
        self.assertTrue(claims.check(self.path))
        self.approve_fixture()
        (self.path / "pdf/test.pdf").write_bytes(b"synthetic file hash fixture")
        self.assertTrue(claims.check(self.path))

    def test_invented_number_and_reference(self):
        self.draft.write_text("Latency was 99 ms [[E1]] [[E999]].", encoding="utf8")
        self.approve_fixture()
        self.assertIn("Unsupported marker E999", review.audit(self.path))
        self.assertIn("Line 1: numbers missing from cited findings: 99", claims.check(self.path))
        self.assertEqual(claims.numbers("−2,5 ms"), {"-2.5"})
        self.assertEqual(claims.numbers("99ms, 1.2e-3A"), {"99", "1.2e-3"})

    def test_unverified_or_excluded_evidence(self):
        self.approve_fixture()
        self.write("evidence", dict(self.evidence, verified="no"))
        self.assertIn("Unsupported marker E1", review.audit(self.path))
        self.write("evidence", self.evidence)
        self.write("decisions", dict(UT="WOS:DEMO1", stage="full", decision="exclude",
                                     reason="test", reviewer="test", date="2026-12-16"))
        self.assertIn("Unsupported marker E1", review.audit(self.path))

    def test_regression_inventory_rejects_replaced_test(self):
        verify.check_inventory(["old"], ["old", "new"])
        with self.assertRaisesRegex(ValueError, "old"):
            verify.check_inventory(["old"], ["replacement"])
