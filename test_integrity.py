import json
import unittest

import integrity as audit
import review
from test_exchange import study


RECORD = {"UT":"WOS:T", "DI":"https://doi.org/10.1234/Test", "TI":"Time & energy"}


def service(cross=None, alex=None):
    def get(url):
        if "api.crossref.org" in url:
            return {"message": {"DOI":"10.1234/test", "title":["Time &amp; energy"], **(cross or {})}}
        return {"doi":"https://doi.org/10.1234/test", "is_retracted":False, **(alex or {})}
    return get


class IntegrityTests(unittest.TestCase):
    def test_identity_and_privacy(self):
        urls = []
        result = audit.inspect(RECORD, lambda url: urls.append(url) or service()(url))
        self.assertEqual(result["identity"], "match")
        self.assertEqual(result["status"], "no_signal")
        self.assertEqual(urls, ["https://api.crossref.org/works/10.1234/test",
                                "https://api.openalex.org/works/https://doi.org/10.1234/test?select=doi,is_retracted"])
        for key in ("", "not a doi", "10.1234/a\nb"):
            result = audit.inspect(dict(RECORD, DI=key), lambda url: self.fail(url))
            self.assertIn(result["status"], ("invalid_doi","missing_doi"))
        self.assertEqual(audit.inspect(RECORD,service({"title":["Other"]}))["status"],"title_mismatch")

    def test_notices_and_signal_direction(self):
        entry = dict(type="retraction", DOI="10.1234/n")
        for side, expected in [("updated-by","retraction_signal"), ("update-to","review_update")]:
            info = audit.inspect(RECORD, service({side:[entry]}))
            self.assertEqual(info["status"], expected)
        for kind in ("correction", "expression-of-concern"):
            info = audit.inspect(RECORD, service({"updated-by":[dict(entry, type=kind)]}))
            self.assertEqual(info["status"],"review_update")
        info = audit.inspect(RECORD, service({"title":[]}, {"is_retracted":True}))
        self.assertEqual(info["status"],"retraction_signal")

    def test_inconclusive_is_not_a_clearance(self):
        def fail(url):
            raise TimeoutError("synthetic failure")
        for get in (fail, service({"DOI":"10.1234/other"}), service({"title":[]}),
                    service(alex={"is_retracted":None}), service(alex={"doi":"wrong"})):
            item = audit.inspect(RECORD,get)
            self.assertEqual(item["status"],"unknown")
            self.assertTrue(item["errors"])

    def test_delivery_gate_and_snapshot_binding(self):
        p,_ = study()
        fields = review.SCHEMA["decisions"].split()
        review.write_table(p/"decisions.csv",fields,[dict(UT="WOS:TEST0",stage="full",decision="include")])
        source = service({"DOI":"10.0000/demo0","title":["Battery cooling"]},
                         {"doi":"10.0000/demo0"})
        f,_ = audit.run(p, source)
        audit.gate(p)
        f.write_text(f.read_text(encoding="utf8").replace("no_signal","bad"),encoding="utf8")
        with self.assertRaisesRegex(ValueError,"altered"):
            audit.gate(p)
        for retracted in (False, True):
            f,_ = audit.run(p,service({"DOI":"10.0000/demo0"},
                                      {"doi":"10.0000/demo0","is_retracted":retracted}))
            with self.assertRaisesRegex(ValueError,"Resolve"):
                audit.gate(p)
            row = dict(UT="WOS:TEST0", checksum=json.loads(f.read_text(encoding="utf8"))["checksum"],
                       verdict="resolved", reviewer="fixture", source="synthetic", reason="test",date="2026-12-17")
            review.write_table(p/"doi_reviews.csv",list(row),[row])
            if retracted:
                with self.assertRaisesRegex(ValueError,"retraction_signal"):
                    audit.gate(p)
            else:
                audit.gate(p)
