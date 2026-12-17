"""Reproduce the two independent PDF checks without any model or network access."""
import argparse
from io import BytesIO
import json
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as Name

import pdf_evidence as pdf

GOLD = Path(__file__).parent/"docs/pdf-benchmark.json"


def fixture():
    """Low-level PDF operators intentionally exercise drawing transforms and paths."""
    writer = PdfWriter()
    writer.add_blank_page(600, 720)
    page = writer.add_blank_page(600, 720)
    font = DictionaryObject({Name("/Type"): Name("/Font"), Name("/Subtype"): Name("/Type1"),
                             Name("/BaseFont"): Name("/Courier")})
    page[Name("/Resources")] = DictionaryObject({
        Name("/Font"): DictionaryObject({Name("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(rb"""BT /F1 16 Tf 60 660 Td (Synthetic engineering fixture) Tj ET
BT /F1 12 Tf 60 605 Td (Temperature: -5 +/- 0.5 degC) Tj ET
BT /F1 12 Tf 60 580 Td (Delay: 2.5e2 +/- 2 ms) Tj ET
BT /F1 12 Tf 60 520 Td (Table 1 - Repeatability) Tj ET
BT /F1 12 Tf 60 494 Td (Sample               Force \(N\)) Tj ET
BT /F1 12 Tf 60 470 Td (Frame A              1500 +/- 30) Tj ET
BT /F1 12 Tf 60 446 Td (Frame B              2000 +/- 40) Tj ET
BT /F1 12 Tf 60 390 Td (Figure 1 - Electrical test) Tj ET
BT /F1 12 Tf 60 356 Td (Power \(W\)) Tj ET
BT /F1 12 Tf 64 296 Td (100) Tj ET
BT /F1 12 Tf 71 196 Td (50) Tj ET
BT /F1 12 Tf 78 96 Td (0) Tj ET
BT /F1 12 Tf 137 75 Td (Motor A) Tj ET
BT /F1 12 Tf 257 75 Td (Motor B) Tj ET
BT /F1 12 Tf 377 75 Td (Motor C) Tj ET
0.7 G 100 300 m 470 300 l 100 200 m 470 200 l S
0 G 100 300 m 100 100 l 470 100 l S
q 1 0 0 2 100 100 cm 0.13 0.45 0.56 rg
30 0 60 25 re f 150 0 60 75 re f 270 0 60 50 re f Q
""")
    page[Name("/Contents")] = writer._add_object(content)
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


def benchmark(data, case):
    result = pdf.extract(data, case["regions"])
    if case.get("sha256", result["pdf_sha256"]) != result["pdf_sha256"]:
        raise ValueError("Wrong PDF edition")
    rows = result["proposals"]
    if len(rows) != len(case["labels"]):
        raise ValueError("Wrong proposal count")
    for row, label in zip(rows, case["labels"], strict=True):
        for key, value in zip(case["fields"], label, strict=True):
            if row.get(key) != value:
                raise ValueError(f"{row['locator']} {key}: {row.get(key)!r} != {value!r}")
    return dict(matched=len(rows), expected=len(case["labels"]), sha256=result["pdf_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cases = json.loads(GOLD.read_text(encoding="utf8"))
    if "nist" in cases:
        parser.add_argument("--nist", type=Path)
    args = parser.parse_args()
    print("Synthetic", benchmark(fixture(), cases["synthetic"]))
    if getattr(args, "nist", None):
        print("NIST", benchmark(args.nist.read_bytes(), cases["nist"]))
