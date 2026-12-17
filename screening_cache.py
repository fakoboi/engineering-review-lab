"""Per-study recovery of validated, uncommitted screening replies."""
import json
import os
from uuid import uuid4

from workflow import digest


def validate(packet, rows):
    tasks = {item["UT"]: item for item in packet["tasks"]}
    if (packet["slot"] not in ("A", "B") or not tasks or len(tasks) != len(packet["tasks"])
            or not isinstance(rows, list) or len(rows) != len(tasks)):
        raise ValueError("Invalid screening batch")
    for row in rows:
        if (not isinstance(row, dict)
                or set(row) != {"slot", "UT", "revision", "decision", "criterion", "reason"}
                or not all(isinstance(v, str) and v.strip() for v in row.values())
                or row["UT"] not in tasks or row["slot"] != packet["slot"]):
            raise ValueError("Invalid or duplicate response")
        task = tasks.pop(row["UT"])
        if (task["revision"] != row["revision"]
                or row["decision"] not in ("include", "exclude", "unclear")
                or (not task["abstract"].strip() and row["decision"] != "unclear")):
            raise ValueError("Wrong revision or unsupported decision")


def recover(folder, packet, identity, invoke):
    """Caller scopes identity to prompt, backend and current source revisions."""
    key = digest([packet, identity])
    path = folder / (key + ".json")
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf8"))
        payload = saved["payload"]
        if payload["key"] != key or digest(payload) != saved["checksum"]:
            raise ValueError("Corrupt or misplaced screening cache")
        validate(packet, payload["rows"])
        return payload["rows"], payload["usage"], True
    rows, usage = invoke()
    validate(packet, rows)
    payload = dict(key=key, rows=rows, usage=usage)
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / (uuid4().hex + ".part")
    temp.write_text(json.dumps(dict(payload=payload, checksum=digest(payload)),
                               ensure_ascii=False), encoding="utf8")
    os.replace(temp, path)
    return rows, usage, False
