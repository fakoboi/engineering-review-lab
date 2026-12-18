"""Local, version-bound journal referee loop. No network or human decisions."""
from datetime import date
from urllib.parse import urlsplit
import json

import manuscript as ms
from workflow import digest

AXES = {"novelty": "search", "methods": "protocol", "coverage": "search",
        "full_text": "extraction", "analysis": "analysis", "writing": "writing",
        "journal_fit": "journal"}
ORDER = ("protocol", "search", "extraction", "analysis", "writing", "journal")
CONFIG = "peer-review.json"


def enabled(path):
    return ((path/CONFIG).exists() or (path/"peer-reviews").exists()
            or any(CONFIG in v["content"]["files"] for v in ms.history(path)))


def target(path):
    config = ms.load(path/CONFIG)
    if set(config) != {"target"}:
        raise ValueError("Expected target journal or null")
    item = config["target"]
    if item is None:
        return None
    keys = {"journal", "scope", "review_policy", "guidelines_url", "checked", "ranking"}
    if set(item) != keys:
        raise ValueError("Incomplete publisher evidence")
    for key in keys - {"ranking"}:
        ms.line(item[key])
    def check_url(url):
        parsed = urlsplit(ms.line(url))
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Need HTTPS evidence URL")
    check_url(item["guidelines_url"])
    if date.fromisoformat(item["checked"]) > date.today():
        raise ValueError("Future journal check")
    rank = item["ranking"]
    if rank is not None:
        if (set(rank) != {"quartile","year","category","metric","source_url"}
                or rank["quartile"] not in ("Q1","Q2","Q3","Q4")
                or type(rank["year"]) is not int
                or not 1900 <= rank["year"] <= date.fromisoformat(item["checked"]).year):
            raise ValueError("Invalid journal ranking evidence")
        for key in ("category","metric"):
            ms.line(rank[key])
        check_url(rank["source_url"])
    return item


def report_file(path, revision):
    return path/"peer-reviews"/(revision+".json")


def previous(path, version):
    for old in reversed(ms.history(path)[:-1]):
        file = report_file(path, old["revision"])
        if file.exists():
            record = ms.load(file)
            if digest(record["review"]) != record["checksum"]:
                raise ValueError("Modified earlier referee report")
            review = record["review"]
            if review["revision"] != old["revision"]:
                raise ValueError("Wrong historical revision")
            if any(v["grade"] == "fatal" for v in review["checks"].values()):
                if (not (path/"protocol.md").read_text(encoding="utf-8-sig").strip()
                        or old["content"]["files"].get("protocol.md") == version["content"]["files"].get("protocol.md")):
                    raise ValueError("Restart at protocol before resubmission")
            return review


def packet(path):
    v = ms.gate(path)
    prior = previous(path, v)
    data = dict(revision=v["revision"], draft=v["content"]["draft"],
                protocol=(path/"protocol.md").read_text(encoding="utf-8-sig"),
                target=target(path), prior_review=prior, changes=v["reason"],
                schema=dict(revision=v["revision"], reviewer="independent session ID",
                            checks={k:dict(grade="pass|minor|major|fatal|unknown",
                                           reason="section and basis", fix="action or none")
                                    for k in AXES}))
    return dict(role="journal_referee", packet=data)


def queue(path):
    task = packet(path)
    file = path/"generated"/("referee-"+task["packet"]["revision"]+".json")
    if not file.exists():
        ms.create(file, task)
    elif ms.load(file) != task:
        raise ValueError("Changed referee packet")
    return file


def assess(path, answer):
    task = packet(path)["packet"]
    v = ms.current(path)
    source = ms.load(ms.audit_file(path, v))["feedback"]["reviewer"]
    if (set(answer) != {"revision","reviewer","checks"} or answer["revision"] != task["revision"]
            or ms.line(answer["reviewer"]).casefold() in {v["writer"].casefold(), source.strip().casefold()}):
        raise ValueError("Stale or non-independent referee")
    checks = answer["checks"]
    if set(checks) != set(AXES):
        raise ValueError("Incomplete referee report")
    stages = set()
    grades = set()
    for axis, item in checks.items():
        if set(item) != {"grade","reason","fix"}:
            raise ValueError("Invalid finding")
        ms.line(item["reason"])
        grade = item["grade"]
        if grade not in ("pass","minor","major","fatal","unknown"):
            raise ValueError("Invalid grade")
        if (ms.line(item["fix"]).casefold()=="none") != (grade=="pass"):
            raise ValueError("Missing or unresolved correction")
        if grade == "fatal" and axis in ("journal_fit","writing"):
            raise ValueError("Retarget or revise without a scientific restart")
        if grade != "pass":
            stages.add("protocol" if grade=="fatal" else AXES[axis])
        grades.add(grade)
    if not task["target"] and checks["journal_fit"]["grade"] != "unknown":
        raise ValueError("Journal fit unknown without a documented target")
    level = next((g for g in ("fatal","major","unknown","minor") if g in grades), "pass")
    verdict = dict(fatal="restart", major="major_revision", unknown="insufficient_evidence",
                   minor="minor_revision", **{"pass":"human_review"})[level]
    stage = next((s for s in ORDER if s in stages),"human_review")
    role = {"protocol":"wos_planner", "search":"wos_planner","extraction":"wos_extractor",
            "analysis":"coordinator","writing":"writer","journal":"coordinator","human_review":"human"}[stage]
    return dict(verdict=verdict, next=stage, assigned_to=role,
                journal_ranking=(task["target"] or {}).get("ranking"),
                actions={k:v["fix"] for k,v in checks.items() if v["grade"]!="pass"})


def submit(path, answer):
    result = assess(path, answer)
    file = report_file(path, answer["revision"])
    file.parent.mkdir(exist_ok=True)
    ms.create(file, dict(review=answer, checksum=digest(answer), route=result))
    return result


def status(path):
    if not (path/CONFIG).is_file():
        raise ValueError("Missing peer-review configuration")
    version = ms.gate(path)
    file = report_file(path, version["revision"])
    if not file.exists():
        return dict(next="journal_referee", file=str(queue(path)))
    record = ms.load(file)
    result = assess(path, record["review"])
    if digest(record["review"]) != record["checksum"] or result != record["route"]:
        raise ValueError("Modified referee report")
    return result


def gate(path, profile=None):
    if not enabled(path):
        return
    result = status(path)
    if result["next"] != "human_review":
        raise ValueError("Referee pending: "+json.dumps(result,ensure_ascii=False))
    if profile is not None and profile["journal"] != target(path)["journal"]:
        raise ValueError("Journal differs from reviewed target")
