import json
import unittest
from unittest.mock import Mock, patch

import coordinator
import platforms_cli as cli
import screening_cache as cache
import screening_trial as trial
from test_coordinator import project


def replies(packet):
    return [dict(slot=packet["slot"], UT=t["UT"], revision=t["revision"],
                 decision=case[2], criterion="test", reason="synthetic")
            for t, case in zip(packet["tasks"], trial.CASES)]


class CostTests(unittest.TestCase):
    def test_page_navigation(self):
        from pdf_evidence import find_pages
        from pdf_trial import fixture
        data = fixture()
        result = find_pages(data, ["TABLE   1", "absent term"])
        self.assertIn(2, result["matches"]["table 1"])
        self.assertEqual(result["matches"]["absent term"], [])
        self.assertEqual(result["purpose"], "navigation_only")
        self.assertNotIn("proposals", result)
        with self.assertRaises(ValueError):
            find_pages(data, [" "])

    def test_cache_isolation(self):
        folder = project()/"cache"
        packet = trial.packet()
        run = Mock(return_value=(replies(packet), {}))
        self.assertFalse(cache.recover(folder, packet, "v1", run)[2])
        self.assertTrue(cache.recover(folder, packet, "v1", run)[2])
        run.assert_called_once()
        cache.recover(folder, packet, "v2", run)
        cache.recover(folder, dict(packet, protocol="changed"), "v1", run)
        other = dict(packet, slot="B")
        with self.assertRaises(ValueError):
            cache.recover(folder, other, "v1", run)
        self.assertEqual(run.call_count, 4)
        run.return_value = replies(other), {}
        self.assertFalse(cache.recover(folder, other, "v1", run)[2])
        key = cache.digest([other, "v1"])
        file = folder/(key+".json")
        data = json.loads(file.read_text(encoding="utf8"))
        data["payload"]["rows"][0]["reason"] = "modified"
        file.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Corrupt"):
            cache.recover(folder, other, "v1", run)

    def test_validation(self):
        packet = trial.packet()
        rows = replies(packet)
        self.assertEqual(trial.score(rows)["correct"], len(rows))
        rows[0]["decision"] = "exclude"
        self.assertEqual(trial.score(rows)["false_exclusions"], 1)
        for invalid in (rows[:-1], rows[1:]+[rows[1]], [dict(rows[0], revision="bad")]+rows[1:]):
            with self.assertRaises(ValueError):
                trial.score(invalid)
            with self.assertRaises(ValueError):
                cache.validate(packet, invalid)
        rows[2]["decision"] = "exclude"
        with self.assertRaises(ValueError):
            cache.validate(packet, rows)

    def test_source_gate(self):
        path = project()
        task = dict(role="wos_extractor", UT="demo", packet={"source_excerpts":[]})
        with patch.object(coordinator, "jobs", return_value=[task]):
            result = coordinator.dispatch(path, ready_only=True)
            self.assertIsNone(result["task"])
            self.assertEqual(result["awaiting_source"][0]["UT"], "demo")
            self.assertEqual(coordinator.history(path), [])
            task["packet"]["source_excerpts"].append(dict(locator="p1", text="example"))
            self.assertEqual(coordinator.dispatch(path, ready_only=True)["attempt"], 1)

    def test_lean_usage(self):
        usage = {"input_tokens":100, "cached_input_tokens":80, "output_tokens":5}
        def invoke(**kwargs):
            events = [dict(type="item.completed", item=dict(type="agent_message",text="[]")),
                      dict(type="turn.completed",usage=usage)]
            return Mock(returncode=0, stdout="\n".join(map(json.dumps, events)))
        with patch.object(cli, "executable",return_value="codex"), patch.object(
                cli.subprocess, "check_output", return_value="test"), patch.object(
                cli.subprocess, "run",side_effect=lambda *a,**kw: invoke()) as run:
            _, info = cli.invoke_synthetic("codex","demo",".",lean=True)
            self.assertIn("plugins",run.call_args.args[0])
            self.assertEqual(info["uncached_input_tokens"],20)
            del usage["cached_input_tokens"]
            _, info = cli.invoke_synthetic("codex","demo",".")
            self.assertNotIn("plugins",run.call_args.args[0])
            self.assertIsNone(info["uncached_input_tokens"])
            with self.assertRaises(ValueError):
                cli.invoke_synthetic("claude","demo",".",lean=True)
