"""Local, page-scoped PDF measurements. All results are proposals."""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys
import unicodedata

from pypdf import PdfReader

from engineering import UNITS, convert
import review

NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
SCALAR = rf"(?P<value>[+-]?{NUMBER})(?:\s*(?:±|\+/-)\s*(?P<spread>{NUMBER}))?"
UNIT = r"[a-zA-ZµμΩ°%][a-zA-Z0-9µμΩ°%_*/^.-]*"
QUANTITY = re.compile(rf"{SCALAR}\s*(?P<unit>{UNIT})")
CELL = re.compile(SCALAR)


def unique_line(lines, anchor):
    hits = [i for i, line in enumerate(lines) if anchor and anchor in line]
    if len(hits) != 1:
        raise ValueError(f"Missing or ambiguous line: {anchor!r}")
    return hits[0]


def ordered(values):
    if (not values or not all(math.isfinite(v) for v in values)
            or any(x >= y for x, y in zip(values, values[1:]))):
        raise ValueError("Expected finite increasing boundaries")


def quantity(value, spread, unit, spec, locator, **extra):
    target = spec.get("target_unit", unit)
    converted = convert(value, unit, target)
    delta = None
    if spread is not None:
        # Offsets cancel for intervals, including degrees Celsius to kelvin.
        scale = (UNITS.Quantity(1, unit).to(target) - UNITS.Quantity(0, unit).to(target))
        interval = abs(float(spread) * scale.magnitude)
        if not math.isfinite(interval):
            raise ValueError("Non-finite interval")
        delta = format(interval, ".12g")
    return dict(kind=spec["kind"], locator=locator, value=value, unit=unit,
                uncertainty=spread, uncertainty_type=spec.get("uncertainty_type", "unspecified"),
                target_unit=target, converted=converted, converted_uncertainty=delta,
                status="needs_review", **extra)


def table(lines, spec, prefix):
    start = unique_line(lines, spec["anchor"])
    stop = unique_line(lines, spec["end"])
    bounds = spec["columns"]  # zero-based character boundaries in layout text
    ordered(bounds)
    if stop <= start or len(bounds) < 2 or not all(type(b) is int and b >= 0 for b in bounds):
        raise ValueError("Invalid table bounds")
    header = unique_line(lines, spec["header"])
    if not start <= header < stop:
        raise ValueError("Header outside table")
    units = re.findall(rf"\(({UNIT})\)", lines[header])
    if not units or len(set(units)) != 1:
        raise ValueError("Expected a shared unit in parentheses")
    label = []
    row = 0
    body = unique_line(lines, spec["after"]) if "after" in spec else header
    if not header <= body < stop:
        raise ValueError("Invalid table body")
    for i in range(body + 1, stop):
        line = lines[i]
        if not line.strip():
            continue
        for cut in bounds:
            if 0 < cut < len(line) and not line[cut-1].isspace() and not line[cut].isspace():
                raise ValueError(f"Column boundary splits a token at line {i+1}")
        if line[:bounds[0]].strip():
            label.append(line[:bounds[0]].strip())
        cells = []
        for j, (left, right) in enumerate(zip(bounds, bounds[1:]), 1):
            text = line[left:right].strip()
            if not text:
                continue
            match = CELL.fullmatch(text)
            if not match:
                raise ValueError(f"Unreadable table cell at line {i+1}, column {j}")
            cells.append((j, match))
        if line[bounds[-1]:].strip():
            raise ValueError("Unexpected data outside table")
        if not cells:
            continue
        if not label:
            raise ValueError("Missing row label")
        row += 1
        for j, match in cells:
            yield quantity(match["value"], match["spread"], units[0], spec,
                           f"{prefix}, row {row}, col {j}", row=row, column=j,
                           label=" ".join(label), line=i+1)
        label.clear()
    if label or not row:
        raise ValueError("Incomplete or empty table")


def rectangles(page):
    paths, filled = [], []

    def op(operator, args, cm, tm):
        if operator == b"re":
            a, b, c, d, tx, ty = cm
            x, y, w, h = map(float, args)
            if not b and not c:
                paths.append((x*a+tx, y*d+ty, w*a, h*d))
        elif operator in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
            filled.extend(paths)
            paths.clear()
        elif operator in (b"S", b"s", b"n"):
            paths.clear()

    page.extract_text(visitor_operand_before=op)
    return filled


def chart(page, lines, spec, prefix):
    # Calibrated linear axes in PDF user coordinates. Never infer a log scale.
    if page.rotation or spec["scale"] != "linear":
        raise ValueError("Only unrotated linear bar charts supported")
    left, bottom, right, top = spec["plot"]
    low, high = spec["ticks"]
    ordered([left, right])
    ordered([bottom, top])
    ordered([low, high])
    header = lines[unique_line(lines, spec["axis"])]
    units = re.findall(rf"\(({UNIT})\)", header)
    if len(units) != 1:
        raise ValueError("Ambiguous axis unit")
    bars = sorted((x, w, h) for x, y, w, h in rectangles(page)
                  if left <= x < right and abs(y-bottom) <= .01 and w > 0)
    if not bars or len(bars) != len(spec["labels"]):
        raise ValueError("Unexpected number of bars")
    positions = [(unique_line(lines, label), label) for label in spec["labels"]]
    offsets = [lines[i].index(label) for i, label in positions]
    if len({i for i, _ in positions}) != 1 or any(lines[i].count(label) != 1 for i, label in positions):
        raise ValueError("Ambiguous bar labels")
    ordered(offsets)
    for tick in (low, high):
        if not any(line.strip() == format(tick, "g") for line in lines):
            raise ValueError("Axis endpoint not found")
    for j, (x, w, h) in enumerate(bars):
        if h <= 0 or x+w > right or bottom+h > top or (j and x < sum(bars[j-1][:2])):
            raise ValueError("Invalid or overlapping bar")
        label = spec["labels"][j]
        value = low + h*(high-low)/(top-bottom)
        yield quantity(format(value, ".12g"), None, units[0], spec, f"{prefix}, bar {j+1}",
                       label=label, approximate=True, rectangle=[x, bottom, w, h])


def page_text(page):
    text = page.extract_text(extraction_mode="layout")
    if not text.strip():
        raise ValueError("No text layer. Manual review or OCR required")
    return text.splitlines()


def extract(data, specs):
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted or not specs:
        raise ValueError("Provide an unencrypted PDF and at least one region")
    rows, cache = [], {}
    for spec in specs:
        n = spec["page"]
        if type(n) is not int or not 1 <= n <= len(reader.pages):
            raise ValueError("PDF page out of bounds")
        page = reader.pages[n-1]
        if n not in cache:
            cache[n] = page_text(page)
        lines = cache[n]
        i = unique_line(lines, spec["anchor"])
        prefix = f"PDF p. {n}, {spec['anchor']}"
        if spec["kind"] == "table":
            rows.extend(table(lines, spec, prefix))
        elif spec["kind"] == "bar":
            rows.extend(chart(page, lines, spec, prefix))
        elif spec["kind"] == "text":
            raw = lines[i].split(spec["anchor"], 1)[1].strip(" :=\t")
            match = QUANTITY.fullmatch(raw.replace("−", "-").removesuffix("."))
            if not match:
                raise ValueError(f"Expected one explicit measurement: {raw}")
            rows.append(quantity(match["value"], match["spread"], match["unit"],
                                 spec, prefix, line=i+1, raw=raw))
        else:
            raise ValueError("Unknown region type")
    if len({r["locator"] for r in rows}) != len(rows):
        raise ValueError("Duplicate locator")
    return dict(pdf_sha256=sha256(data).hexdigest(), regions=specs, proposals=rows)


VISUAL = re.compile(
    r"\b(?P<kind>figure|fig\.?|table|tab\.)\s*"
    r"(?P<num>S?\d+|[IVXLCDM]+)(?![\w]|\.\d)", re.I)


def digitize_linear(ticks, pixel, radius):
    """Estimate a point on a manually identified linear axis, never extrapolate."""
    if len(ticks) < 3:
        raise ValueError("Supply two endpoints and at least one intermediate tick")
    if any(type(v) not in (int, float) or not math.isfinite(v)
           for v in [pixel, radius, *(v for pair in ticks for v in pair)]):
        raise ValueError("Expected finite numbers")
    (a, low), (b, high) = ticks[0], ticks[-1]
    if a < 0 or b <= a or low == high or radius <= 0 or not a <= pixel <= b:
        raise ValueError("Invalid axis, radius or point outside axis")
    slope = (high - low) / (b - a)
    for (p, v), (q, w) in zip(ticks, ticks[1:]):
        if q <= p or (w - v) * slope <= 0 or abs((w - low) / slope + a - q) > 1:
            raise ValueError("Inconsistent linear calibration")
    return dict(estimate=low + (pixel - a) * slope, pixel_radius=radius,
                reading_margin=abs(slope) * radius, status="graph_estimate_only")


def visual_index(pages, terms, seeds=()):
    """Rank likely caption pages, preserving references and unsearchable pages."""
    def norm(t):
        return " ".join(unicodedata.normalize("NFKC", t).casefold().split())

    if not terms or any(not isinstance(t, str) or not norm(t) for t in terms):
        raise ValueError("Supply nonempty literal search terms")
    keys = sorted({norm(t) for t in terms})
    originals = [" ".join(unicodedata.normalize("NFKC", t).split()) for t in pages]
    texts = [t.casefold() for t in originals]
    seeds = set(seeds)
    if any(type(i) is not int or not 1 <= i <= len(texts) for i in seeds):
        raise ValueError("Seed page out of bounds")
    refs = {}
    for page, text in enumerate(texts, 1):
        for m in VISUAL.finditer(text):
            kind = "figure" if m["kind"].startswith("fig") else "table"
            label = kind + " " + m["num"].upper()
            tail = text[m.end():]
            caption = bool(re.match(r"\s*[.:|–—-]", tail))
            if kind == "table" and not caption:
                header = rf"\bTABLE\s*{m['num'].upper()}\s+[A-Z]{{2,}}\b"
                caption = bool(re.search(header, originals[page-1]))
            item = refs.setdefault(label, {"pages": set(), "captions": set(), "terms": set()})
            item["pages"].add(page)
            if caption:
                item["captions"].add(page)
            context = text[max(0, m.start()-180):m.end()+260]
            item["terms"].update(k for k in keys if k in context)
    rows = []
    for label, item in refs.items():
        for page in sorted(item["captions"] or item["pages"]):
            local = [k for k in keys if k in texts[page-1]]
            score = len(local) + len(item["terms"]) + 2 * bool(item["captions"])
            rows.append(dict(label=label, page=page, score=score, terms=local,
                             nearby_terms=sorted(item["terms"]), mentions=sorted(item["pages"]),
                             possible_caption=bool(item["captions"])))
    rows.sort(key=lambda x: (-x["score"], x["page"], x["label"]))
    ranked = list(dict.fromkeys(x["page"] for x in rows))
    linked = [x["page"] for x in rows if x["page"] not in seeds and
              x["possible_caption"] and seeds.intersection(x["mentions"])]
    # Reserve one position for a cited visual. Keep the rest topic-ranked.
    strongest = [p for p, _ in Counter(linked).most_common(1)]
    extra = list(dict.fromkeys(strongest + [i for i in ranked if i not in seeds]))
    return dict(pages=len(texts), no_text=[i for i, t in enumerate(texts, 1) if not t],
                ranked_pages=ranked, seed_pages=sorted(seeds), additional_pages=extra,
                locations=rows, purpose="navigation_only")


def find_pages(data, terms):
    """Local navigation only. Never infer eligibility from a missing match."""
    def normalize(text):
        return " ".join(text.casefold().split())

    if not terms or not all(isinstance(t, str) and normalize(t) for t in terms):
        raise ValueError("Supply nonempty literal search terms")
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("Provide an unencrypted PDF")
    hits = {normalize(t): [] for t in terms}
    blank = []
    for number, page in enumerate(reader.pages, 1):
        text = normalize(page.extract_text() or "")
        if not text:
            blank.append(number)
        for term in hits:
            if term in text:
                hits[term].append(number)
    return dict(pdf_sha256=sha256(data).hexdigest(), pages=len(reader.pages),
                matches=hits, no_text=blank, purpose="navigation_only")


def local_pdf(path, name):
    folder = (path / "pdf").resolve()
    pdf = (folder / name).resolve()
    if folder.parent != path.resolve() or pdf.parent != folder or pdf.suffix.lower() != ".pdf":
        raise ValueError("Expected a local PDF")
    return pdf


def run(path, uid, name, specs):
    records, _ = review.imported(path)
    if uid not in records:
        raise ValueError("Unknown WoS record")
    data = local_pdf(path, name).read_bytes()
    result = extract(data, specs)
    result.update(UT=uid, file=name, doi=records[uid]["DI"], title=records[uid]["TI"],
                  identity="manual_check_required")
    payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False).encode()
    out = path/"generated"/("pdf-" + sha256(payload).hexdigest() + ".json")
    out.write_bytes(payload)
    return out


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("pdf")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inspect", type=int, metavar="PAGE")
    group.add_argument("--find", nargs="+", metavar="TERM", help="Return page numbers only")
    group.add_argument("--visuals", nargs="+", metavar="TERM", help="Rank figure and table locations")
    parser.add_argument("--seed-pages", nargs="+", type=int, help="Pages already sampled")
    group.add_argument("--regions", type=Path)
    parser.add_argument("--ut")
    args = parser.parse_args()
    if args.seed_pages and not args.visuals:
        parser.error("--seed-pages requires --visuals")
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid project slug")
    path = review.ROOT / args.project
    if args.visuals:
        data = local_pdf(path, args.pdf).read_bytes()
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Provide an unencrypted PDF")
        result = visual_index((page.extract_text() or "" for page in reader.pages),
                              args.visuals, args.seed_pages or ())
        result["pdf_sha256"] = sha256(data).hexdigest()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    elif args.find:
        result = find_pages(local_pdf(path, args.pdf).read_bytes(), args.find)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    elif args.inspect is not None:
        reader = PdfReader(local_pdf(path, args.pdf))
        if not 1 <= args.inspect <= len(reader.pages):
            parser.error("Page out of bounds")
        page = reader.pages[args.inspect-1]
        print(page.mediabox)
        print("\n".join(page_text(page)))
        print("Filled rectangles (x, y, width, height):", rectangles(page))
    elif args.ut:
        print(run(path, args.ut, args.pdf, json.loads(args.regions.read_text(encoding="utf-8-sig"))))
    else:
        parser.error("--ut required with --regions")


if __name__ == "__main__":
    main()
