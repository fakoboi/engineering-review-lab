"""Shared delivery checks for source and standalone builds."""
import unittest

import claims
import matched
import review


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def check_inventory(expected, actual):
    missing = sorted(set(expected) - set(actual))
    if not expected or missing or len(actual) != len(set(actual)):
        raise ValueError(f"Missing or duplicate tests. Missing: {missing}")


def check_study(path):
    matched.gate(path)
    if (path / "research.json").exists():
        if not (path / "peer-review.json").is_file() or not (path / "revisions").is_dir():
            raise ValueError("Study requires a manuscript revision and referee configuration")
        if not (path / "protocols").is_dir():
            raise ValueError("Study requires a registered protocol")
    errors = review.audit(path) + claims.check(path)
    if (path / "integrity").exists():
        import integrity
        integrity.gate(path)
    if (path / "revisions").exists() or (path / "source-reviews").exists():
        import manuscript
        import referee
        manuscript.gate(path)
        referee.gate(path)
    if (path / "protocols").exists():
        import prisma
        protocol = prisma.current(path)
        if protocol["kind"] not in ("narrative", "bibliometric"):
            prisma.report(path, final=True)
    if errors:
        raise ValueError("\n".join(errors))
