"""Read-only comparison checks for two arms in one source."""
import argparse
import json
from pathlib import Path

REQUIRED = ("study", "method", "specimen", "geometry", "load", "initial",
            "environment", "control", "window", "metric", "location", "unit")
UNKNOWN = {"", "?", "unknown", "unclear", "n/a", "nr", "pending", "missing", "not reported"}


def known(value):
    return isinstance(value, str) and value.strip().casefold() not in UNKNOWN


def assess(pair):
    reasons = []
    arms = [pair["baseline"], pair["intervention"]]
    for arm, expected in zip(arms, ("absent", "present"), strict=True):
        if arm.get("feature") != expected:
            reasons.append("feature:" + expected)
        for key in ("series", "locator"):
            if not known(arm.get(key)):
                reasons.append("missing:" + key)
    if arms[0].get("series") == arms[1].get("series"):
        reasons.append("same_series")
    for key in sorted(set(REQUIRED).union(*arms) - {"feature", "series", "locator"}):
        a, b = (arm.get(key) for arm in arms)
        if not known(a) or not known(b):
            reasons.append("missing:" + key)
        elif a.strip() != b.strip():
            reasons.append("mismatch:" + key)
    checks = pair.get("observations", [])
    directions = set()
    for check in checks:
        if not known(check.get("locator")) or check.get("direction") not in ("lower", "equal", "higher"):
            reasons.append("unresolved_source")
        else:
            directions.add(check["direction"])
    if not checks:
        reasons.append("missing:observations")
    if len(directions) > 1:
        reasons.append("source_conflict")
    return {"status": "hold" if reasons else "candidate", "reasons": sorted(set(reasons))}


def inspect_file(path):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("Duplicate JSON field")
        return obj

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(data, dict) or not data or not all(map(known, data)):
        raise ValueError("Expected named comparisons")
    return {name: assess(pair) for name, pair in data.items()}


def gate(path):
    source = path / "matched.json"
    if source.exists():
        reports = inspect_file(source)
        holds = [key for key, item in reports.items() if item["status"] != "candidate"]
        if holds:
            raise ValueError(f"Unresolved comparisons: {holds}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    reports = inspect_file(parser.parse_args().input)
    print(json.dumps(reports, indent=2))
    raise SystemExit(int(any(r["status"] == "hold" for r in reports.values())))
