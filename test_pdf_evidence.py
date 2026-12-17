import json
import unittest
from uuid import uuid4

from pint.errors import DimensionalityError

import pdf_evidence as pdf
import pdf_trial as trial
import review
from test_review import SAMPLE


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.data = trial.fixture()
        self.case = json.loads(trial.GOLD.read_text(encoding="utf8"))["synthetic"]
        self.regions = self.case["regions"]

    def test_all_labels_and_mismatch(self):
        self.assertEqual(trial.benchmark(self.data, self.case)["matched"], 7)
        self.case["labels"][4][1] = "26"
        with self.assertRaisesRegex(ValueError, "bar 1"):
            trial.benchmark(self.data, self.case)

    def test_measurements_and_offsets(self):
        result = pdf.extract(self.data, self.regions)["proposals"]
        self.assertEqual((result[0]["converted"], result[0]["converted_uncertainty"]), ("268.15", "0.5"))
        self.assertTrue(all(r["status"] == "needs_review" for r in result))
        self.assertEqual(result[3]["locator"], "PDF p. 2, Table 1, row 2, col 1")
        self.assertTrue(result[-1]["approximate"])
        with self.assertRaises(DimensionalityError):
            pdf.extract(self.data, [dict(self.regions[0], target_unit="kg")])

    def test_ambiguous_or_malformed_regions(self):
        text, delay, table, chart = self.regions
        for change in [dict(page=0), dict(page=3), dict(page=1), dict(anchor="Motor"),
                       dict(anchor="Temperature:" + " 500"), dict(kind="unknown")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                pdf.extract(self.data, [dict(text, **change)])
        for region in [dict(table, columns=[19, 19]), dict(table, columns=[17, 23]),
                       dict(table, header="Delay"), dict(table, end="Sample")]:
            with self.assertRaises(ValueError):
                pdf.extract(self.data, [region])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            pdf.extract(self.data, [delay, delay])

    def test_chart_bad_axes_labels_and_geometry(self):
        chart = self.regions[-1]
        for change in [dict(ticks=[0, 99]), dict(scale="log"), dict(plot=[100,100,470,200]),
                       dict(labels=["Motor A"]), dict(labels=chart["labels"][::-1])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                pdf.extract(self.data, [dict(chart, **change)])

    def test_private_import_and_wrong_source(self):
        path = review.ROOT / ("pdf-" + uuid4().hex)
        review.initialize(path)
        (path/"raw/example.txt").write_text(SAMPLE, encoding="utf8")
        review.ingest(path)
        (path/"pdf/sample.pdf").write_bytes(self.data)
        out = pdf.run(path, "WOS:DEMO1", "sample.pdf", self.regions)
        payload = json.loads(out.read_bytes())
        self.assertEqual(payload["pdf_sha256"], pdf.sha256(self.data).hexdigest())
        self.assertEqual(payload["identity"], "manual_check_required")
        self.assertEqual(review.read_table(path/"evidence.csv"), [])
        for uid, name in [("OTHER", "sample.pdf"), ("WOS:DEMO1", "../sample.pdf")]:
            with self.assertRaises(ValueError):
                pdf.run(path, uid, name, self.regions)
