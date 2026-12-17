import unittest
from uuid import uuid4

import review
from test_review import SAMPLE
from workflow import Workflow


class WorkflowTests(unittest.TestCase):
    uid = "WOS:DEMO1"

    def setUp(self):
        self.path = review.ROOT / ("workflow-" + uuid4().hex)
        review.initialize(self.path)
        self.raw = self.path / "raw/example.txt"
        self.raw.write_text(SAMPLE.replace("UT ", "AB Synthetic abstract\nUT "), encoding="utf8")
        review.ingest(self.path)
        with Workflow(self.path) as flow:
            self.vote = dict(slot="A", UT=self.uid, revision=flow.revision(self.uid),
                             decision="include", criterion="scope", reason="synthetic")

    def test_blind_resume_and_atomic_batch(self):
        with Workflow(self.path) as flow:
            with self.assertRaisesRegex(ValueError, "Unknown"):
                flow.submit("A", [self.vote, dict(self.vote, UT="unknown")])
            self.assertEqual(len(flow.tasks("A")["tasks"]), 1)
            packet = flow.tasks("B")
            flow.submit("A", [self.vote])
        with Workflow(self.path) as flow:
            self.assertEqual(packet, flow.tasks("B"))
            self.assertEqual(flow.tasks("A")["tasks"], [])
            self.assertNotIn("votes", flow.status()[0])
            self.assertEqual(flow.history(self.uid), [])
            flow.submit("A", [self.vote])
            other = dict(self.vote, decision="exclude")
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                flow.submit("A", [other])
            with self.assertRaisesRegex(ValueError, "Wrong reviewer"):
                flow.submit("B", [other])
            flow.submit("B", [dict(other, slot="B")])
            self.assertEqual(len(flow.history(self.uid)), 2)
            self.assertEqual(flow.state(self.uid)["agreement"], "conflict")
            self.assertEqual(flow.state(self.uid)["next"], "human_screen")
            self.assertFalse(review.read_table(self.path / "decisions.csv"))

    def test_missing_abstract_and_conflicting_source(self):
        self.raw.write_text(SAMPLE, encoding="utf8")
        review.ingest(self.path)
        with Workflow(self.path) as flow:
            vote = dict(self.vote, revision=flow.revision(self.uid))
            with self.assertRaisesRegex(ValueError, "Missing abstract"):
                flow.submit("A", [vote])
            for slot in ("A", "B"):
                flow.submit(slot, [dict(vote, slot=slot, decision="unclear")])
            self.assertEqual(flow.state(self.uid)["agreement"], "unclear")
        (self.path / "raw/new.txt").write_text(SAMPLE.replace("Sample", "Other"), encoding="utf8")
        review.ingest(self.path)
        with Workflow(self.path) as flow:
            self.assertEqual(flow.state(self.uid)["next"], "resolve_source")
            self.assertFalse(flow.tasks("A")["tasks"])

    def test_revision_chain(self):
        with Workflow(self.path) as flow:
            for slot in ("A", "B"):
                flow.submit(slot, [dict(self.vote, slot=slot)])
        decisions = [dict(UT=self.uid, stage=s, decision="include", reason="demo",
                          reviewer="test", date="2026-12-16") for s in ("screen", "full")]
        review.write_table(self.path / "decisions.csv", review.SCHEMA["decisions"].split(), decisions)
        evidence = dict(id="E1", UT=self.uid, locator="p.1", finding="demo", verified="yes")
        def save_evidence(row):
            review.write_table(self.path / "evidence.csv", review.SCHEMA["evidence"].split(), [row])
        save_evidence(evidence)
        (self.path / "draft.md").write_text("Demo [[E1]]", encoding="utf8")
        self.assertTrue(review.audit(self.path))
        with Workflow(self.path) as flow:
            for step in ("screen", "full", "evidence"):
                state = flow.state(self.uid)
                self.assertEqual(state["next"], "confirm_" + step)
                with self.assertRaises(ValueError):
                    flow.confirm(self.uid, "stale")
                flow.confirm(self.uid, state["token"])
        self.assertEqual(review.audit(self.path), [])
        save_evidence(dict(evidence, finding="different"))
        self.assertIn("WOS:DEMO1: confirm_evidence", review.audit(self.path))
        save_evidence(evidence)
        review.ingest(self.path)
        self.assertFalse(review.audit(self.path))
        self.raw.write_text(self.raw.read_text(encoding="utf8").replace("Sample", "Changed"),
                            encoding="utf8")
        review.ingest(self.path)
        self.assertIn("WOS:DEMO1: screen", review.audit(self.path))
        with Workflow(self.path) as flow:
            with self.assertRaisesRegex(ValueError, "stale"):
                flow.submit("A", [self.vote])
            vote = dict(self.vote, revision=flow.revision(self.uid))
            flow.submit("A", [vote])
        (self.path / "protocol.md").write_text("Changed criteria", encoding="utf8")
        with Workflow(self.path) as flow:
            self.assertEqual(flow.state(self.uid)["missing"], ["A", "B"])
            self.assertEqual(len(flow.history(self.uid)), 5)
