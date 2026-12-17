import json
import unittest

import coordinator as c
import prisma
import review
from test_coordinator import project, reply
from workflow import Workflow


class ReviewFindings(unittest.TestCase):
    def setUp(self):
        self.path = project()
        for _ in range(2):
            task = c.dispatch(self.path)
            c.finish(self.path, task["token"], reply(task))
        self.uid = task["UT"]
        self.write("decisions", [dict(UT=self.uid, stage=s, decision="include",
                                      reason="synthetic", reviewer="test", date="2026-12-16")
                                 for s in ("screen", "full")])
        with Workflow(self.path) as flow:
            flow.confirm(self.uid, flow.state(self.uid)["token"])

    def write(self, name, data):
        fields = prisma.REPORT_FIELDS if name == "reports" else review.SCHEMA[name].split()
        review.write_table(self.path / (name + ".csv"), fields, data)

    def retrieval(self, status):
        self.write("reports", [dict(UT=self.uid, report_id="R1", retrieval=status, study_id="S1")])

    def test_wait_retrieve_or_switch(self):
        with Workflow(self.path) as flow:
            self.assertEqual(flow.state(self.uid)["next"], "retrieve")
        self.retrieval("pending")
        with Workflow(self.path) as flow:
            self.assertEqual(flow.state(self.uid)["next"], "retrieve")
        self.retrieval("retrieved")
        with Workflow(self.path) as flow:
            self.assertEqual(flow.state(self.uid)["next"], "confirm_full")
        prisma.register(self.path, "narrative", "manual")
        self.write("evidence", [dict(id="E1", UT=self.uid, locator="p1", finding="test", verified="yes")])
        (self.path/"draft.md").write_text("Test [[E1]]", encoding="utf8")
        self.assertEqual(review.audit(self.path), [])

    def test_source_and_verdict(self):
        self.retrieval("retrieved")
        with Workflow(self.path) as flow:
            flow.confirm(self.uid, flow.state(self.uid)["token"])
        a = c.dispatch(self.path)
        fake = dict(UT=self.uid, locator="p1", finding="fake", limitations="none")
        self.assertEqual(c.finish(self.path, a["token"], fake)["blocked"], "unverifiable")
        self.assertEqual(json.loads(c.history(self.path)[-1]["result"])["verdict"], "unverifiable")
        excerpt = dict(UT=self.uid, locator="p1", text="demo", approved="no")
        self.write("excerpts", [excerpt])
        self.assertIsNone(c.dispatch(self.path)["task"])
        self.write("excerpts", [dict(excerpt, approved="yes")])
        b = c.dispatch(self.path)
        self.assertEqual(b["packet"]["source_excerpts"][0]["text"], "demo")
        (self.path/"pdf/example.pdf").write_bytes(b"synthetic")
        with self.assertRaisesRegex(ValueError, "Stale"):
            c.finish(self.path, b["token"], fake)
        b = c.dispatch(self.path)
        self.assertEqual(c.finish(self.path, b["token"], dict(fake, locator="p2"))["status"], "failed")
        self.write("evidence", [dict(id="E1", UT=self.uid, locator="p1", finding="test", verified="yes")])
        (self.path/"draft.md").write_text("Test [[E1]]", encoding="utf8")
        with Workflow(self.path) as flow:
            flow.confirm(self.uid, flow.state(self.uid)["token"])
        task = c.dispatch(self.path)
        bad = dict(UT=self.uid, verdict="APPROVED_WHATEVER", locator="p1", rationale="test")
        self.assertTrue(c.finish(self.path, task["token"], bad)["retry"])
        task = c.dispatch(self.path)
        self.assertEqual(c.finish(self.path, task["token"], dict(bad, verdict="partial"))["status"], "done")
