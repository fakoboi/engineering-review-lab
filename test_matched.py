import json
import unittest
from uuid import uuid4

import matched
import review


class MatchedTests(unittest.TestCase):
    def setUp(self):
        common = dict.fromkeys(matched.REQUIRED, "synthetic")
        self.pair = dict(baseline=dict(common, feature="absent", series="A", locator="Table 1"),
                         intervention=dict(common, feature="present", series="B", locator="Table 1"),
                         observations=[dict(locator="Table 1", direction="lower")])

    def test_source_direction(self):
        self.assertEqual(matched.assess(self.pair), dict(status="candidate", reasons=[]))
        self.pair["observations"].append(dict(locator="Figure 1", direction="higher"))
        self.assertIn("source_conflict", matched.assess(self.pair)["reasons"])
        for observations in ([], [dict(direction="lower")], [dict(locator="p1", direction="?")]):
            self.assertEqual(matched.assess(dict(self.pair, observations=observations))["status"], "hold")

    def test_confounders_and_missing_values(self):
        for key in (*matched.REQUIRED, "series", "feature", "locator", "flow"):
            for val in ("?", None, " Unknown "):
                arm = dict(self.pair["baseline"], **{key: val})
                self.assertEqual(matched.assess(dict(self.pair, baseline=arm))["status"], "hold")
        for change in [dict(control="intermittent"), dict(geometry="zigzag"),
                       dict(location="outlet"), dict(metric="end"), dict(series="B"),
                       dict(feature="present"), dict(flow="2")]:
            arm = dict(self.pair["baseline"], **change)
            self.assertEqual(matched.assess(dict(self.pair, baseline=arm))["status"], "hold")

    def test_delivery_gate(self):
        path = review.ROOT / ("paired-" + uuid4().hex)
        path.mkdir(parents=True)
        file = path / "matched.json"
        matched.gate(path)
        file.write_text(json.dumps({"demo": self.pair}))
        matched.gate(path)
        self.pair["baseline"]["control"] = "different"
        for data in (json.dumps({"demo": self.pair}), "{}", '{"a": {}, "a": {}}'):
            file.write_text(data)
            with self.assertRaises(ValueError):
                matched.gate(path)
