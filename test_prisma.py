import unittest
from uuid import uuid4
import json

import prisma
import review
from test_review import SAMPLE
from workflow import Workflow


def row(uid, stage, decision, reason="scope"):
    return dict(UT=uid, stage=stage, decision=decision, reason=reason)


def link(uid, report, study="", retrieval="retrieved"):
    return dict(UT=uid, report_id=report, study_id=study, retrieval=retrieval)


class CountTests(unittest.TestCase):
    def setUp(self):
        self.log = dict(date="2026-12-16", database="WoS", indexes="SCI",
                        query="TS=(demo)", filters="none", hits="4")
        self.files = [dict(file="a", count=2), dict(file="b", count=2)]
        self.a = dict(self.log, file="a", range="1-2")
        self.b = dict(self.log, file="b", range="3-4")

    def test_missing_overlapping_or_changed_export(self):
        self.assertEqual(prisma.reconcile(self.files, [self.b, self.a]), 4)
        for items in ([self.a], [self.a, self.a], [self.a, dict(self.b, range="2-3")],
                      [self.a, dict(self.b, hits="5")], [self.a, dict(self.b, range="3-5")],
                      [dict(self.a, hits="6"), dict(self.b, hits="6")]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                prisma.reconcile(self.files, items)

    def test_records_reports_and_studies(self):
        uids = set("abcdefgh")
        decisions = [row(u, "screen", "include") for u in "abcdef"]
        decisions += [row("g", "screen", "exclude")]
        decisions += [row(u, "full", "include") for u in "abc"]
        decisions += [row("d", "full", "exclude", "method")]
        reports = [link("a", "1", "same"), link("b", "1", "same"), link("c", "2", "same"),
                   link("d", "3"), link("e", "4", retrieval="not_retrieved"), link("f", "5")]
        counts = prisma.selection(uids, decisions, reports)
        self.assertEqual(counts["screening"], dict(include=6, exclude=1, pending=1))
        self.assertEqual(counts["reports_sought"], 5)
        self.assertEqual(counts["shared_report_records"], 1)
        self.assertEqual(counts["retrieval"], dict(retrieved=4, not_retrieved=1))
        self.assertEqual(counts["full_exclusion_reasons"], dict(method=1))
        self.assertEqual((counts["included_reports"], counts["included_studies"]), (2, 1))
        self.assertEqual(counts["pending"], 2)
        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            prisma.selection(uids, decisions, [link("a", "1", "other")] + reports[1:])
        with self.assertRaisesRegex(ValueError, "exclusion reason"):
            prisma.selection(uids, [row("a", "screen", "exclude", "")], [])

    def test_history_and_final_counts(self):
        path = review.ROOT / ("protocol-" + uuid4().hex)
        review.initialize(path)
        for filename in ("a", "b"):
            (path / "raw" / (filename + ".txt")).write_text(SAMPLE, encoding="utf8")
        review.ingest(path)
        with self.assertRaises(ValueError):
            prisma.register(path, "mapping", "empty")
        (path / "protocol.md").write_text("Demo criteria", encoding="utf8")
        first = prisma.register(path, "mapping", "initial")
        self.assertEqual(first, prisma.register(path, "mapping", "repeat"))
        with Workflow(path) as flow:
            old = flow.revision("WOS:DEMO1")
        second = prisma.register(path, "systematic", "new review type")
        with Workflow(path) as flow:
            self.assertNotEqual(old, flow.revision("WOS:DEMO1"))
        self.assertEqual(second["previous"], first["digest"])
        review.write_table(path / "searches.csv", review.SCHEMA["searches"].split(),
                           [dict(self.log, hits="2", file=f+".txt", range=f"{i}-{i}")
                            for i, f in enumerate("ab", 1)])
        self.assertEqual(prisma.report(path)["repeated_ut"], 1)
        with self.assertRaisesRegex(ValueError, "Pending"):
            prisma.report(path, final=True)
        review.write_table(path / "decisions.csv", review.SCHEMA["decisions"].split(),
                           [dict(row("WOS:DEMO1", "screen", "exclude"), reviewer="test", date="2026-12-16")])
        with self.assertRaisesRegex(ValueError, "Unconfirmed"):
            prisma.report(path, final=True)
        with Workflow(path) as flow:
            for slot in ("A", "B"):
                flow.submit(slot, [dict(slot=slot, UT="WOS:DEMO1", decision="unclear",
                                        revision=flow.revision("WOS:DEMO1"), reason="no abstract",
                                        criterion="demo")])
            flow.confirm("WOS:DEMO1", flow.status()[0]["token"])
        self.assertEqual(prisma.report(path, final=True)["pending"], 0)
        review.write_table(path / "decisions.csv", review.SCHEMA["decisions"].split(),
                           [dict(row("WOS:DEMO1", "screen", "include"), reviewer="test", date="2026-12-16")])
        review.write_table(path / "reports.csv", prisma.REPORT_FIELDS,
                           [link("WOS:DEMO1", "r1", retrieval="not_retrieved")])
        with Workflow(path) as flow:
            flow.confirm("WOS:DEMO1", flow.status()[0]["token"])
            self.assertEqual(flow.status()[0]["next"], "confirm_retrieval")
            flow.confirm("WOS:DEMO1", flow.status()[0]["token"])
        self.assertEqual(prisma.report(path, final=True)["retrieval"], {"not_retrieved": 1})
        (path / "protocol.md").write_text("new criteria", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Unsaved"):
            prisma.current(path)
        f = path / "protocols/000001.json"
        f.write_text(json.dumps(dict(first, text="tampered")), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            prisma.versions(path)
