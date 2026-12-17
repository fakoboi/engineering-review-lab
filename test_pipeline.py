import unittest

import claims
import coordinator as c
import prisma
import review
import verify
from workflow import Workflow
from test_coordinator import project, reply


class PipelineTests(unittest.TestCase):
    def test_missing_cost_is_unknown(self):
        path = project()
        with self.assertRaises(ValueError):
            c.dispatch(path, host="claude")
        task = c.dispatch(path, host="claude", model="local-test")
        with self.assertRaises(ValueError):
            c.finish(path, task["token"], error="timeout", cost_usd=-1)
        c.finish(path, task["token"], error="timeout")
        self.assertIsNone(c.usage(path)[0]["known_cost_usd"])
        task = c.dispatch(path, host="claude", model="local-test")
        c.finish(path, task["token"], reply(task), input_tokens=50, output_tokens=10, cost_usd=0.01)
        self.assertEqual(c.usage(path), [dict(host="claude", model="local-test", attempts=2,
                                             input_tokens=50, output_tokens=10,
                                             known_cost_usd=0.01, unknown_costs=1)])

    def test_synthetic_registered_review(self):
        path = project()
        def write(name, row):
            fields = prisma.REPORT_FIELDS if name == "reports" else review.SCHEMA[name].split()
            review.write_table(path / (name + ".csv"), fields, [row])
        write("searches", dict(date="2026-12-16", database="WoS", indexes="simulation",
                               query="synthetic", filters="none", hits="1", file="test.txt", range="1-1"))
        for _ in range(2):
            task = c.dispatch(path)
            c.finish(path, task["token"], reply(task))
        uid = task["UT"]
        review.write_table(path/"decisions.csv", review.SCHEMA["decisions"].split(), [
            dict(UT=uid, stage=s, reviewer="synthetic", decision="include", reason="demo",
                 date="2026-12-16") for s in ("screen", "full")])
        write("reports", dict(UT=uid, retrieval="retrieved", report_id="A", study_id="S"))
        write("excerpts", dict(UT=uid, text="Synthetic 10 ms", approved="yes", locator="p1"))
        with Workflow(path) as flow:
            for stage in ("screen", "full"):
                self.assertEqual(flow.state(uid)["next"], "confirm_" + stage)
                flow.confirm(uid, flow.state(uid)["token"])
        task = c.dispatch(path)
        result = dict(UT=uid, locator="p1", finding="10 ms", limitations="synthetic")
        self.assertEqual(c.finish(path, task["token"], result)["status"], "done")
        write("evidence", dict(result, id="E1", verified="yes"))
        with Workflow(path) as flow:
            flow.confirm(uid, flow.state(uid)["token"])
        (path/"draft.md").write_text("Synthetic 10 ms [[E1]]", encoding="utf8")
        task = c.dispatch(path)
        self.assertEqual(task["role"], "wos_auditor")
        c.finish(path, task["token"], dict(UT=uid, locator="p1", rationale="fixture", verdict="supported"))
        with self.assertRaisesRegex(ValueError, "human review"):
            verify.check_study(path)
        write("claim_reviews", dict(digest=next(claims.candidates(path))["digest"], reviewer="fixture",
                                     verdict="supported", source_note="synthetic only"))
        verify.check_study(path)
        self.assertEqual(prisma.report(path, True)["included_studies"], 1)
