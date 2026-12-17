import unittest
from engineering import compare, convert


class MeasurementTests(unittest.TestCase):
    def test_conversions(self):
        for src, dst, expected in [
            ("MPa", "Pa", 1e6), ("mA", "A", 0.001), ("ms", "s", 0.001),
            ("mg/L", "g/m^3", 1), ("kWh", "J", 3600000), ("degC", "K", 274.15),
            ("percent", "dimensionless", 0.01), ("mm", "m", 0.001),
        ]:
            with self.subTest(src=src):
                self.assertAlmostEqual(float(convert("1", src, dst)), expected)

    def test_context(self):
        a = dict(id="E1", group="a", metric="latency", method="median",
                 conditions="load=50%", unit="ms", target_unit="s", value="10")
        for change, status in [
            (dict(unit="s", value="0.01"), "candidate"),
            (dict(conditions="load=80%"), "context_mismatch"),
            (dict(metric="runtime"), "context_mismatch"),
            (dict(method="mean"), "context_mismatch"),
            (dict(conditions=""), "missing_data"),
            (dict(unit="kg"), "invalid_quantity"),
            (dict(value="nan"), "invalid_quantity"),
        ]:
            with self.subTest(change=change):
                result = compare([a, dict(a, id="E2", **change)])
                self.assertEqual(result[1]["status"], status)
