import unittest

from pdf_evidence import visual_index


class VisualTests(unittest.TestCase):
    def test_linked_captions_before_keyword_noise(self):
        pages = ["Fig. 1. Heat flow during cooling.",
                 "See Fig. 1, Figure 2 and Figure 3 for heat.",
                 "Figure 2. Detail. Figure 3. Results. Figure 3. Results."]
        idx = visual_index(pages, ["heat", "flow", "cooling"], [2])
        self.assertEqual(idx["additional_pages"], [3, 1])
        self.assertEqual(idx["purpose"], "navigation_only")
        self.assertEqual(len(idx["locations"]), 3)
        self.assertEqual(idx["locations"][0]["mentions"], [1, 2])

    def test_roman_table_and_ligature(self):
        idx = visual_index(["See Table III for ?ow", "TABLE III FLOW DATA"], ["flow"])
        self.assertEqual(idx["ranked_pages"], [2])
        self.assertEqual(idx["locations"][0]["label"], "table III")
        self.assertEqual(idx["locations"][0]["mentions"], [1, 2])

    def test_unresolved_and_empty(self):
        idx = visual_index(["", "See Fig. 7(b) for comparison", "stable 5"], ["heat"])
        self.assertEqual(idx["no_text"], [1])
        self.assertEqual(idx["ranked_pages"], [2])
        self.assertFalse(idx["locations"][0]["possible_caption"])
        self.assertEqual(visual_index(["no labels"], ["heat"])["locations"], [])

    def test_invalid_inputs(self):
        for terms, seeds in [([], []), ([" "], []), (["x"], [0]), (["x"], [2]), (["x"], [True])]:
            with self.assertRaises(ValueError):
                visual_index(["x"], terms, seeds)
