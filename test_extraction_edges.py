import unittest

import pdf_evidence as pdf


class ColumnTests(unittest.TestCase):
    def test_boundary_must_not_split_measurement(self):
        lines = ["Table 1", "Force (N)", "A    1500", "End"]
        spec = dict(kind="table", anchor="Table 1", end="End", header="Force",
                    columns=[5, 7, 12])
        with self.assertRaisesRegex(ValueError, "splits a token"):
            list(pdf.table(lines, spec, "p.1"))
        spec["columns"] = [5, 12]
        self.assertEqual([r["value"] for r in pdf.table(lines, spec, "p.1")], ["1500"])
