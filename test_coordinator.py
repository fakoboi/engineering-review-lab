from uuid import uuid4
import unittest

import coordinator as c
import prisma
import review
from test_review import SAMPLE


def project(kind="systematic"):
    path = review.ROOT / ("coord-" + uuid4().hex)
    review.initialize(path)
    (path / "protocol.md").write_text("Synthetic criteria", encoding="utf8")
    prisma.register(path, kind, "initial")
    (path / "raw/test.txt").write_text(SAMPLE, encoding="utf8")
    review.ingest(path)
    return path


def reply(task):
    return [dict(UT=task["UT"], revision=task["packet"]["tasks"][0]["revision"],
                 slot=task["slot"], decision="unclear", criterion="demo", reason="missing")]


class QueueTests(unittest.TestCase):
    def test_blind_leases(self):
        path = project()
        a, b = c.dispatch(path), c.dispatch(path)
        self.assertNotEqual(a["slot"], b["slot"])
        self.assertIsNone(c.dispatch(path)["task"])
        c.finish(path, a["token"], reply(a))
        self.assertIsNone(c.history(path)[0]["result"])
        with self.assertRaises(ValueError):
            c.finish(path, a["token"], reply(a))
        self.assertEqual(c.finish(path, b["token"], reply(b))["status"], "done")
        self.assertIsNone(c.dispatch(path)["task"])
        self.assertEqual(review.read_table(path/"decisions.csv"), [])

    def test_retry_limit_and_expiry(self):
        path = project()
        a = c.dispatch(path, now=0)
        with self.assertRaisesRegex(ValueError, "expired"):
            c.finish(path, a["token"], reply(a), now=1000)
        a = c.dispatch(path, now=1000)
        self.assertEqual(a["attempt"], 2)
        self.assertTrue(c.finish(path, a["token"], [], now=1001)["retry"])
        a = c.dispatch(path, now=1002)
        self.assertIn("Expected", a["previous_error"])
        self.assertFalse(c.finish(path, a["token"], error="timeout", now=1003)["retry"])
        b = c.dispatch(path, now=1004)
        self.assertEqual(b["slot"], "B")
        self.assertEqual(len(c.dispatch(path, now=1005)["exhausted"]), 1)

    def test_late_reply_after_protocol_revision(self):
        path = project()
        a = c.dispatch(path)
        prisma.register(path, "mapping", "coverage")
        with self.assertRaisesRegex(ValueError, "Stale"):
            c.finish(path, a["token"], reply(a))
        self.assertEqual(c.dispatch(path)["attempt"], 1)
