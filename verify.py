"""Portable delivery checks. Does not require private repository history."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

import demo
import review
from study_checks import check_inventory, check_study, test_ids
from tools.check_licenses import ROOT


def synthetic_root(folder, run_id):
    path = folder / run_id
    # Leave space for fixture, revision and digest-based export names on Windows.
    if sys.platform == "win32" and len(str(path)) > 85:
        return Path(tempfile.mkdtemp(prefix="erl-"))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study")
    args = parser.parse_args()
    if args.study is not None and not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.study):
        parser.error("Invalid study id")
    folder = ROOT / ".checks"
    folder.mkdir(exist_ok=True)
    receipt = folder / "latest.json"
    report = dict(status="running", checks={}, run_id=uuid4().hex)
    receipt.write_text(json.dumps(report), encoding="utf8")
    original = review.ROOT
    review.ROOT = synthetic_root(folder, report["run_id"])
    try:
        suite = unittest.defaultTestLoader.discover(str(ROOT))
        ids = list(test_ids(suite))
        expected = (ROOT / "docs/regression-tests.txt").read_text(encoding="utf8").splitlines()
        check_inventory(expected, ids)
        if sorted(ids) != sorted(expected):
            raise ValueError("Review the portable test inventory")
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if (not result.wasSuccessful() or result.skipped or result.expectedFailures
                or result.testsRun != len(ids)):
            raise ValueError("Incomplete portable test run")
        report["checks"]["regression"] = "passed"
        report["tests"] = result.testsRun
        subprocess.run([sys.executable, str(ROOT/"tools/check_licenses.py")], check=True)
        report["checks"]["licenses"] = "passed"
        path = demo.demo()
        rows = review.read_table(path / "generated/normalized.csv")
        if (Counter(r["status"] for r in rows) != {"candidate": 14, "context_mismatch": 2}
                or len(review.read_table(path / "generated/records.csv")) != 16):
            raise ValueError("Synthetic demo changed")
        report["checks"]["synthetic_demo"] = "passed"
        if args.study:
            check_study(original / args.study)
            report["checks"]["study"] = "passed"
        report["status"] = "passed"
    finally:
        review.ROOT = original
        if report["status"] == "running":
            report["status"] = "failed"
        report["finished"] = datetime.now(timezone.utc).isoformat()
        receipt.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        print(report)


if __name__ == "__main__":
    main()
