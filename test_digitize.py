import unittest

from pdf_evidence import digitize_linear


class CalibrationTests(unittest.TestCase):
    def test_inverted_and_regular_scales(self):
        result = digitize_linear([(10, 55), (60, 45), (110, 35)], 40, 2)
        self.assertEqual(result["estimate"], 49)
        self.assertAlmostEqual(result["reading_margin"], 0.4)
        self.assertEqual(result["status"], "graph_estimate_only")
        self.assertEqual(digitize_linear([(0, 0), (10, 5), (20, 10)], 8, 1)["estimate"], 4)

    def test_invalid_calibration(self):
        valid = [(0, 1), (10, 2), (20, 3)]
        for ticks in (valid[:2], [(0, 1), (10, 10), (20, 100)],
                      [(0, 0), (0, 1), (20, 2)], [(0, 1), (1, 1), (2, 1)]):
            with self.assertRaises(ValueError):
                digitize_linear(ticks, 5, 1)
        for pixel, radius in [(-1, 1), (21, 2), (10, 0), (float("nan"), 1), (1, True)]:
            with self.assertRaises(ValueError):
                digitize_linear(valid, pixel, radius)
