"""Evidence-linked drafting and append-only source review for local studies."""
import argparse
import json
from pathlib import Path
import re
import sys

import claims
import review
import support
from workflow import digest


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def create(path, value):
    with path.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def line(value):
    if (not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1
            or any(s in value for s in ("[[", "]]", "\n", "\r", "\0"))
            or value.lstrip().startswith("#")):
        raise ValueError("Expected nonempty plain text without internal markers")
    return value.strip()


def compose(path, outline):
    """Generate a cited writing proposal; never replace a hand-edited draft."""
    evidence = {r["id"]: r for r in review.read_table(path/"evidence.csv")}
    evidence.update(support.rows(path))
    parts = ["# " + line(outline["title"])]
    for section in outline["sections"]:
        parts.append("## " + line(section["heading"]))
        for block in section["paragraphs"]:
            refs = block["refs"]
            if not refs or len(set(refs)) != len(refs) or any(k not in evidence for k in refs):
                raise ValueError("Invalid evidence selection")
            if "text" in block:
                text = line(block["text"])
            else:
                text = " ".join(line(evidence[k]["finding"]) + " (" +
                                line(evidence[k]["limitations"]) + ")" for k in refs)
            parts.append(text + " " + " ".join(f"[[{k}]]" for k in refs))
    draft = "\n\n".join(parts) + "\n"
    state(path, draft)
    out = path/"generated"/f"proposal-{digest(draft)}.md"
    out.write_text(draft, encoding="utf8")
    return out


def structure(draft):
    """Restrict headings and prose to the same rendering as the audit."""
    title = None
    sections = []
    for raw in draft.splitlines():
        if "\0" in raw:
            raise ValueError("Invalid draft text")
        text = raw.strip()
        if not text:
            continue
        if text.startswith("# ") and title is None:
            title = line(text[2:])
        elif text.startswith("## ") and title:
            sections.append(line(text[3:]))
        elif text.startswith("#") or not sections:
            raise ValueError("Use one title, then level-two section headings")
    blocks = dict(claims.paragraphs(draft))
    if not sections or len(set(sections)) != len(sections) or not blocks:
        raise ValueError("Missing or duplicate sections")
    lines = draft.splitlines()
    grouped = []
    for n, raw in enumerate(lines, 1):
        if raw.strip().startswith("## "):
            grouped.append([line(raw.strip()[3:]), []])
        if n in blocks:
            grouped[-1][1].append(blocks[n])
    if any(not body for _, body in grouped):
        raise ValueError("Empty section")
    return title, grouped


def state(path, draft=None):
    records, pairs = review.imported(path)
    if draft is None:
        draft = (path/"draft.md").read_text(encoding="utf-8-sig")
    structure(draft)
    errors = claims.coverage(draft)
    if (errors or re.search(r"\[\[\[|\]\]\]", draft)
            or draft.count("[[") != len(claims.MARKER.findall(draft))
            or draft.count("]]") != draft.count("[[")):
        raise ValueError(f"Invalid citations: {errors}")
    evidence = review.read_table(path/"evidence.csv")
    rows = {r["id"]: r for r in evidence}
    if len(rows) != len(evidence):
        raise ValueError("Duplicate evidence")
    secondary = support.resolve(path, draft)
    decisions = review.read_table(path/"decisions.csv")
    included = {r["UT"] for r in decisions if r["stage"] == "full" and r["decision"] == "include"}
    blocked = {r["UT"] for r in decisions if r["decision"] == "exclude"}
    blocked.update(r["first"] for r in pairs if r["field"].startswith("conflict_"))
    sources = {}
    for r in review.read_table(path/"excerpts.csv"):
        if r["approved"] == "yes" and (r["text"] or "").strip():
            sources.setdefault((r["UT"], r["locator"]), []).append(r["text"])
    tasks = []
    for number, block in claims.paragraphs(draft):
        for ref in dict.fromkeys(claims.MARKER.findall(block)):
            if ref in secondary:
                row, source = secondary[ref]
                tasks.append(dict(UT=row["UT"], evidence_id=ref, line=number, claim=block,
                                  locator=row["locator"], source=source))
                continue
            row = rows.get(ref, {})
            uid = row.get("UT")
            if (uid not in records or uid not in included or uid in blocked
                    or row.get("verified") != "yes" or
                    not all((row.get(k) or "").strip() for k in ("locator", "finding"))):
                raise ValueError(f"Unsupported evidence {ref}")
            excerpts = sources.get((uid, row["locator"]), [])
            if len(excerpts) != 1:
                raise ValueError(f"Need exactly one approved source at {ref}")
            tasks.append(dict(UT=uid, evidence_id=ref, line=number, claim=block,
                              locator=row["locator"], source=excerpts[0]))
    # Bind the entire draft and context, including changes to section titles.
    inputs = ["protocol.md", "decisions.csv", "measurements.csv", "evidence.csv",
              "excerpts.csv", "searches.csv", "reports.csv", "generated/manifest.csv",
              "peer-review.json", "matched.json", "search-runs.csv"]
    if secondary:
        inputs.append("support.csv")
    files = [path/name for name in inputs if (path/name).is_file()]
    files += sorted((path/"protocols").glob("*.json"))
    if (path/"integrity").exists():
        files += sorted((path/"integrity").glob("*.json"))
        if (path/"doi_reviews.csv").is_file():
            files.append(path/"doi_reviews.csv")
    files += sorted(p for p in (path/"pdf").rglob("*") if p.suffix.lower() == ".pdf" and p.is_file())
    return dict(draft=draft, tasks=tasks, files={p.relative_to(path).as_posix(): claims.file_hash(p)
                                               for p in files})


def history(path):
    previous = None
    versions = []
    for n, file in enumerate(sorted((path/"revisions").glob("*.json")), 1):
        row = load(file)
        if (file.name != f"{n:06}.json" or row["previous"] != previous or
                row["revision"] != digest({k: v for k, v in row.items() if k != "revision"})):
            raise ValueError("Broken revision chain")
        previous = row["revision"]
        versions.append(row)
    return versions


def snapshot(path, writer, reason):
    versions = history(path)
    content = state(path)
    previous = versions[-1] if versions else {}
    row = dict(previous=previous.get("revision"), writer=line(writer), reason=line(reason),
               content=content)
    if previous and previous["writer"] != row["writer"]:
        raise ValueError("Keep the same writer identifier")
    if previous.get("content") == content:
        raise ValueError("No changes to review")
    row["revision"] = digest(row)
    (path/"revisions").mkdir(exist_ok=True)
    create(path/"revisions"/f"{len(versions)+1:06}.json", row)
    return row["revision"]


def current(path):
    versions = history(path)
    if not versions or versions[-1]["content"] != state(path):
        raise ValueError("Missing or stale revision. Snapshot the current draft.")
    return versions[-1]


def packets(version):
    for task in version["content"]["tasks"]:
        token = digest([version["revision"], task])
        yield dict(role="wos_auditor", UT=task["UT"], revision=version["revision"],
                   fields=["token", "verdict", "locator", "quote", "rationale", "correction"],
                   packet=dict(token=token, claim=task["claim"], evidence_id=task["evidence_id"],
                               instructions="Copy token and locator. Quote verbatim from source_excerpts. "
                               "Check units, magnitude, direction, methods and limitations. "
                               "Use 'none' for correction only when supported.",
                               source_excerpts=[dict(locator=task["locator"], text=task["source"])]))


def validate(version, feedback):
    reviewer = line(feedback["reviewer"])
    if reviewer.casefold() == version["writer"].casefold():
        raise ValueError("Independent reviewer required")
    expected = {p["packet"]["token"]: p for p in packets(version)}
    issues = []
    for answer in feedback["answers"]:
        task = expected.pop(answer["token"], None)
        if not task or set(answer) != {"UT", *task["fields"]}:
            raise ValueError("Stale, unknown or duplicate response")
        source = task["packet"]["source_excerpts"][0]
        if (not all(isinstance(v, str) and v.strip() for v in answer.values())
                or answer["UT"] != task["UT"] or answer["locator"] != source["locator"]
                or answer["quote"].strip() not in source["text"]
                or answer["verdict"] not in {"supported", "partial", "contradicted", "unverifiable"}):
            raise ValueError("Invalid verdict, locator or quote")
        if answer["verdict"] != "supported":
            if answer["correction"].strip().casefold() == "none":
                raise ValueError("Correction required")
            issues.append(answer)
        elif answer["correction"].strip().casefold() != "none":
            raise ValueError("Unresolved correction")
    if expected:
        raise ValueError("Incomplete feedback")
    return issues


def audit_file(path, version):
    return path/"source-reviews"/(version["revision"] + ".json")


def submit(path, feedback):
    version = current(path)
    issues = validate(version, feedback)
    import referee
    active = referee.enabled(path)
    if active and not issues:
        referee.target(path)
        referee.previous(path, version)
    file = audit_file(path, version)
    file.parent.mkdir(exist_ok=True)
    create(file, dict(feedback=feedback, checksum=digest(feedback)))
    if active and not issues:
        referee.queue(path)
    return issues


def gate(path):
    version = current(path)
    file = audit_file(path, version)
    if not file.is_file():
        raise ValueError("Missing independent source review")
    record = load(file)
    if digest(record["feedback"]) != record["checksum"]:
        raise ValueError("Modified source review")
    if validate(version, record["feedback"]):
        raise ValueError("Revise unsupported claims and repeat review")
    return version


def export(path, profile):
    from journal import render
    from verify import check_study
    import referee

    version = gate(path)
    referee.gate(path, profile)
    check_study(path)
    texts = render(path, version["content"]["draft"], profile)
    if current(path) != version:
        raise ValueError("Study changed during export")
    folder = path/"generated"/f"journal-{digest([version['revision'], profile, texts])}"
    folder.mkdir(exist_ok=True)
    for name, text in texts.items():
        (folder/name).write_text(text, encoding="utf8", newline="\n")
    return folder


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("compose", "submit", "export", "referee-submit"):
        sub.add_parser(action).add_argument("file", type=Path)
    snap = sub.add_parser("snapshot")
    snap.add_argument("writer")
    snap.add_argument("reason")
    sub.add_parser("packets")
    sub.add_parser("history")
    sub.add_parser("check")
    sub.add_parser("referee-next")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid project slug")
    path = review.ROOT / args.project
    if args.action == "compose":
        print(compose(path, load(args.file)))
    elif args.action == "snapshot":
        print(snapshot(path, args.writer, args.reason))
    elif args.action == "history":
        for v in history(path):
            print(v["revision"], v["reason"], audit_file(path, v).is_file())
    elif args.action == "packets":
        for task in packets(current(path)):
            file = path/"generated"/f"audit-{task['packet']['token']}.json"
            file.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf8")
            print(file)
    elif args.action == "submit":
        issues = submit(path, load(args.file))
        import referee
        result = referee.status(path) if not issues and referee.enabled(path) else issues
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.action == "check":
        print(gate(path)["revision"])
    elif args.action in ("referee-next", "referee-submit"):
        import referee
        result = referee.status(path) if args.action == "referee-next" else referee.submit(path, load(args.file))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(export(path, load(args.file)))


if __name__ == "__main__":
    main()
