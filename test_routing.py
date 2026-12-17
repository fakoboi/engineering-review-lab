import unittest

import coordinator
import prisma
import review
import routing
from workflow import Workflow
from test_coordinator import project, reply


class RoutingTests(unittest.TestCase):
    def test_profiles(self):
        path = project("bibliometric")
        task = coordinator.dispatch(path)
        self.assertEqual(task["role"], "wos_mapper")
        self.assertFalse((path/"workflow.sqlite3").exists())
        self.assertNotIn("AB", task["packet"]["metadata"][0])
        self.assertEqual(coordinator.finish(path, task["token"], {"verified": "yes"})["status"],
                         "failed")
        prisma.register(path, "narrative", "manual")
        self.assertEqual(routing.jobs(path), [])
        prisma.register(path, "hybrid", "map and screen")
        self.assertEqual([j["role"] for j in routing.jobs(path)],
                         ["wos_mapper", "wos_screener", "wos_screener"])

    def test_proposals_wait_for_humans(self):
        path = project("meta-analysis")
        for slot in ("A", "B"):
            task = coordinator.dispatch(path)
            coordinator.finish(path, task["token"], reply(task))
        self.assertFalse(routing.jobs(path))
        uid = task["UT"]
        review.write_table(path/"reports.csv", prisma.REPORT_FIELDS,
                           [dict(UT=uid, report_id="R1", retrieval="retrieved", study_id="S1")])
        review.write_table(path/"decisions.csv", review.SCHEMA["decisions"].split(),
                           [dict(UT=uid, stage=s, decision="include", reason="test", reviewer="test",
                                 date="2026-12-16") for s in ("screen", "full")])
        with Workflow(path) as flow:
            for stage in ("screen", "full"):
                flow.confirm(uid, flow.state(uid)["token"])
        task = coordinator.dispatch(path)
        self.assertIn("uncertainty", task["fields"])
        proposal = {field:"synthetic" for field in task["fields"]}
        self.assertEqual(coordinator.finish(path, task["token"], dict(UT=uid, **proposal))["status"],
                         "done")
        self.assertFalse(review.read_table(path/"evidence.csv"))
        review.write_table(path/"evidence.csv", review.SCHEMA["evidence"].split(),
                           [dict(id="E1", UT=uid, locator="p1", finding="10", verified="yes")])
        (path/"draft.md").write_text("10 [[E1]]")
        self.assertFalse(routing.jobs(path))
        with Workflow(path) as flow:
            flow.confirm(uid, flow.state(uid)["token"])
        self.assertEqual(coordinator.dispatch(path)["role"], "wos_auditor")
        self.assertEqual(routing.evaluate(path, [dict(UT=uid, decision="include")])["A"]["unclear"], 1)

    def test_explicit_misses_and_abstentions(self):
        labels = dict(a="include", b="include", c="include", d="exclude", e="exclude")
        values = dict(a="include", b="exclude", c="unclear", d="include")
        result = routing.metrics(labels, values)
        self.assertEqual(result["false_exclusions"], 1)
        self.assertEqual(result["unclear"], 1)
        self.assertEqual(result["missing"], 1)
        self.assertAlmostEqual(result["recall"], 1/3)
        self.assertEqual(result["precision"], 0.5)
        with self.assertRaises(ValueError):
            routing.metrics(labels, {"x":"wrong"})
