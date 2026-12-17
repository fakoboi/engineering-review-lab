import tomllib
import unittest
from tools.check_licenses import ROOT, validate


class LicenseTests(unittest.TestCase):
    def setUp(self):
        self.packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))["package"]
        self.pint = next(p for p in self.packages if p["name"] == "pint")

    def test_new_transitive_dependency(self):
        self.packages.append({"name": "example", "version": "1.0"})
        with self.assertRaisesRegex(ValueError, "dependency licenses"):
            validate(self.packages)

    def test_version_change(self):
        self.pint["version"] = "0.0"
        with self.assertRaisesRegex(ValueError, "dependency licenses"):
            validate(self.packages)

    def test_alternate_origin(self):
        self.pint["source"] = {"path": "other"}
        with self.assertRaisesRegex(ValueError, "package origin"):
            validate(self.packages)
