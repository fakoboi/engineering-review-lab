"""Conservative comparison of scalar engineering measurements."""
from collections import defaultdict
from math import isfinite
import re

from pint import UnitRegistry
from pint.errors import PintError

UNITS = UnitRegistry()


def convert(value, source, target):
    for unit in (source, target):
        if not re.fullmatch(r"[a-zA-Z0-9µμΩ°%_*/^(). -]{1,64}", unit):
            raise ValueError("Invalid unit syntax")
        if any(len(number) > 3 for number in re.findall(r"\d+", unit)):
            raise ValueError("Unit exponent too large")
    quantity = UNITS.Quantity(float(value), UNITS.Unit(source))
    result = quantity.to(UNITS.Unit(target)).magnitude
    if not isfinite(result):
        raise ValueError("Non-finite measurement")
    return format(result, ".12g")


def compare(rows):
    groups = defaultdict(list)
    results = []
    for row in rows:
        out = dict(row, converted="", status="review")
        results.append(out)
        if not all((row.get(k) or "").strip() for k in
                   ("id", "group", "metric", "method", "conditions", "unit", "target_unit", "value")):
            out["status"] = "missing_data"
            continue
        try:
            out["converted"] = convert(row["value"], row["unit"], row["target_unit"])
        except (ValueError, TypeError, ArithmeticError, PintError, SyntaxError, AssertionError, KeyError):
            out["status"] = "invalid_quantity"
            continue
        groups[row["group"]].append(out)
    for members in groups.values():
        contexts = {tuple(row[k] for k in ("metric", "method", "conditions", "target_unit"))
                    for row in members}
        for row in members:
            row["status"] = ("single" if len(members) == 1 else
                             "context_mismatch" if len(contexts) > 1 else "candidate")
    return results
