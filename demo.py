"""Run a synthetic review in a fresh local directory."""
from uuid import uuid4

import review as r

CASES = [
    ("stress", "MPa", "Pa"),
    ("current", "mA", "A"),
    ("latency", "ms", "s"),
    ("concentration", "mg/L", "g/m^3"),
    ("energy", "kWh", "J"),
    ("temperature", "degC", "K"),
    ("efficiency", "percent", "dimensionless"),
    ("displacement", "mm", "m"),
]


def demo():
    path = r.ROOT / ("demo-" + uuid4().hex[:10])
    r.initialize(path)
    records, decisions, evidence, measurements, draft = [], [], [], [], []
    for i, (metric, source, target) in enumerate(CASES, 1):
        for j in range(2):
            n = len(records) + 1
            uid, eid = f"WOS:DEMO{n}", f"E{n}"
            conditions = "B" if i == 3 and j else "A"
            records.append(f"PT J\nTI Synthetic {metric} {j}\nUT {uid}\nER\n")
            decisions.append(dict(UT=uid, stage="full", decision="include",
                                  reason="synthetic", reviewer="demo", date="2026-12-16"))
            finding = f"Synthetic {metric} = {j+1} {source} under {conditions}"
            evidence.append(dict(id=eid, UT=uid, locator="Synthetic table 1",
                                 finding=finding, limitations="Demo only", verified="yes"))
            measurements.append(dict(id=eid, group=metric, metric=metric, method="synthetic",
                                     conditions=conditions, value=str(j+1), unit=source,
                                     target_unit=target, uncertainty="unknown"))
            draft.append(f"{finding} [[{eid}]]")
    (path / "raw/demo.txt").write_text("FN Synthetic\nVR 1.0\n" + "".join(records) + "EF\n",
                                       encoding="utf8")
    for name, rows in [("decisions", decisions), ("evidence", evidence),
                       ("measurements", measurements)]:
        r.write_table(path / (name + ".csv"), r.SCHEMA[name].split(), rows)
    (path / "draft.md").write_text("\n\n".join(draft), encoding="utf8")
    r.ingest(path)
    r.normalize(path)
    errors = r.audit(path)
    if errors:
        raise ValueError(errors)
    print(path)
    return path


if __name__ == "__main__":
    demo()
