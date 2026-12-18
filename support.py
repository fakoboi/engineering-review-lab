"""Validate non-effect sources without treating them as included studies."""
import re

import claims
import prisma
import review


METHODS = {"methods", "materials and methods", "methodology", "yöntem", "yöntemler"}
SECTIONS = {
    "B": {"introduction", "background", "giriş", "arka plan"},
    "M": METHODS,
    "C": METHODS | {"study selection", "prisma", "çalışma seçimi"},
}


def rows(path):
    """The optional ledger shares evidence.csv fields but has disjoint IDs."""
    file = path / "support.csv"
    result = {}
    if file.is_file():
        for row in review.read_table(file):
            ref = row.get("id", "")
            if (not re.fullmatch(r"[BMC][1-9]\d*", ref or "") or ref in result
                    or set(row) != set(review.SCHEMA["evidence"].split())):
                raise ValueError(f"Invalid or duplicate support ID: {ref}")
            result[ref] = row
    return result


def section_text(protocol, locator):
    """Only the prose under one unambiguous heading can substantiate methods."""
    blocks = []
    for raw in protocol.splitlines():
        match = re.match(r"^#{1,6}\s+(.+)$", raw.strip())
        if match:
            blocks.append((match[1].strip(), []))
        elif blocks:
            blocks[-1][1].append(raw)
    matches = ["\n".join(lines) for heading, lines in blocks if heading == locator]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous protocol heading: {locator}")
    return matches[0]


def count_value(report, locator):
    value = report
    for field in locator.split("."):
        if not isinstance(value, dict) or field not in value:
            raise ValueError(f"Unknown PRISMA count: {locator}")
        value = value[field]
    if type(value) is not int or value < 0:
        raise ValueError(f"Expected a PRISMA count: {locator}")
    return f"{locator}={value}"


def resolve(path, draft):
    """Return only explicitly authorized excerpts for cited supporting rows."""
    refs = set(claims.MARKER.findall(draft))
    if not any(ref[0] in SECTIONS for ref in refs):
        return {}
    if not any(ref.startswith("E") for ref in refs):
        raise ValueError("Support cannot replace included effect evidence")
    ledger = rows(path)
    records, pairs = review.imported(path)
    blocked = {r["first"] for r in pairs if r["field"].startswith("conflict_")}
    excerpts = {}
    for row in review.read_table(path / "excerpts.csv"):
        if row["approved"] == "yes" and (row["text"] or "").strip():
            excerpts.setdefault((row["UT"], row["locator"]), []).append(row["text"])
    protocol = prisma.current(path) if any(ref[0] == "M" for ref in refs) else None
    counts = prisma.report(path, final=True) if any(ref[0] == "C" for ref in refs) else None
    result = {}
    for ref in sorted(refs):
        if ref[0] not in SECTIONS:
            continue
        row = ledger.get(ref, {})
        if row.get("verified") != "yes" or not all(
                (row.get(k) or "").strip() for k in ("UT", "locator", "finding", "limitations")):
            raise ValueError(f"Unsupported reference {ref}")
        uid, locator = row["UT"], row["locator"]
        sources = excerpts.get((uid, locator), [])
        if len(sources) != 1:
            raise ValueError(f"Need exactly one approved source at {ref}")
        text = sources[0]
        if ref[0] == "B":
            if uid not in records or uid in blocked:
                raise ValueError(f"Unresolved background publication {ref}")
        elif ref[0] == "M":
            if uid != "protocol" or not protocol or text not in section_text(protocol["text"], locator):
                raise ValueError(f"Unsubstantiated protocol excerpt {ref}")
        elif (uid != "prisma" or text != count_value(counts, locator)
              or row["finding"] != text):
            raise ValueError(f"Inconsistent PRISMA count {ref}")
        result[ref] = (row, text)

    blocks = dict(claims.paragraphs(draft))
    heading = ""
    for number, raw in enumerate(draft.splitlines(), 1):
        if raw.strip().startswith("#"):
            if claims.MARKER.search(raw):
                raise ValueError("Markers belong in prose")
            heading = raw.strip()[3:].strip().casefold() if raw.strip().startswith("## ") else ""
        if number not in blocks:
            continue
        block = blocks[number]
        keys = claims.MARKER.findall(block)
        for key in keys:
            if key in result and heading not in SECTIONS[key[0]]:
                raise ValueError(f"Wrong section for {key} at line {number}")
        if any(k.startswith("C") for k in keys):
            # Keep counts separate from effect estimates and protocol numerals.
            values = {result[k][1].rsplit("=", 1)[-1] for k in keys if k.startswith("C")}
            if any(not k.startswith("C") for k in keys) or claims.numbers(
                    claims.MARKER.sub("", block)) != values:
                raise ValueError(f"Unmatched PRISMA count at line {number}")
    return result
