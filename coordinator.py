"""Durable local job leases. Agents never write human decisions."""
import argparse
from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from routing import jobs
import review
from workflow import Workflow, digest

MAX_ATTEMPTS = 3
LEASE_SECONDS = 900


@contextmanager
def connection(path):
    db = sqlite3.connect(path / "queue.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS attempts(
            job TEXT, number INTEGER, token TEXT UNIQUE, role TEXT, uid TEXT,
            expires REAL, status TEXT, result TEXT, PRIMARY KEY(job,number))""")
        db.execute("""CREATE TABLE IF NOT EXISTS usage(
            token TEXT PRIMARY KEY, host TEXT, model TEXT, input_tokens INTEGER,
            output_tokens INTEGER, cost_usd REAL)""")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    finally:
        db.close()


def dispatch(path, role=None, now=None, *, host=None, model=None, ready_only=False):
    """Lease one task. Expired leases count toward the same persistent budget."""
    if bool(host) != bool(model) or (host and host not in ("codex", "claude", "gemini", "opencode")):
        raise ValueError("Specify both host and model or neither")
    now = time.time() if now is None else now
    with connection(path) as db:
        db.execute("UPDATE attempts SET status='expired' WHERE status='active' AND expires<=?", (now,))
        held = []
        awaiting = []
        for task in jobs(path):
            if role and task["role"] != role:
                continue
            if (ready_only and task["role"] in ("wos_auditor", "wos_extractor")
                    and not task["packet"].get("source_excerpts")):
                awaiting.append(dict(UT=task["UT"], role=task["role"]))
                continue
            key = digest(task)
            previous = db.execute("SELECT * FROM attempts WHERE job=? ORDER BY number DESC LIMIT 1",
                                  (key,)).fetchone()
            number = 1
            if previous:
                if previous["status"] in ("active", "done"):
                    continue
                number = previous["number"] + 1
                if number > MAX_ATTEMPTS:
                    held.append(dict(job=key, UT=task["UT"], role=task["role"]))
                    continue
            token = uuid4().hex
            db.execute("INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?)",
                       (key, number, token, task["role"], task["UT"], now + LEASE_SECONDS, "active", None))
            db.execute("INSERT INTO usage(token, host, model) VALUES(?,?,?)", (token, host, model))
            return dict(task, host=host, model=model, token=token, attempt=number, expires=now + LEASE_SECONDS,
                        previous_error=previous["result"] if previous else None)
        result = dict(task=None, exhausted=held)
        if ready_only:
            result["awaiting_source"] = awaiting
        return result


def accept(path, task, result):
    if task["role"] == "wos_screener":
        if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict):
            raise ValueError("Expected one screening response")
        if result[0].get("UT") != task["UT"]:
            raise ValueError("Wrong UT")
        with Workflow(path) as flow:
            flow.submit(task["slot"], result)
    else:
        fields = task.get("fields", ["locator", "finding", "limitations"])
        if (not isinstance(result, dict) or result.get("UT") != task["UT"]
                or set(result) != set(fields) | {"UT"}
                or not all(isinstance(result[f], str) and result[f].strip() for f in fields)):
            raise ValueError(f"Expected a proposal with UT and {fields}")
        if task["role"] == "wos_auditor" and result["verdict"] not in (
                "supported", "partial", "contradicted", "unverifiable"):
            raise ValueError("Invalid audit verdict")
        if task["role"] in ("wos_extractor", "wos_auditor"):
            excerpts = task["packet"]["source_excerpts"]
            if not excerpts:
                return dict(UT=task["UT"], verdict="unverifiable", reason="no approved excerpt")
            if (result.get("verdict") != "unverifiable" and
                    result["locator"] not in {row["locator"] for row in excerpts}):
                raise ValueError("Locator is absent from the supplied excerpts")
    return result


def finish(path, token, result=None, *, error=None, now=None, input_tokens=None,
           output_tokens=None, cost_usd=None):
    now = time.time() if now is None else now
    for amount in (input_tokens, output_tokens):
        if amount is not None and (type(amount) is not int or not 0 <= amount < 2**63):
            raise ValueError("Invalid token count")
    if cost_usd is not None and (not math.isfinite(cost_usd) or cost_usd < 0):
        raise ValueError("Invalid cost")
    with connection(path) as db:
        row = db.execute("SELECT * FROM attempts WHERE token=?", (token,)).fetchone()
        if not row or row["status"] != "active" or row["expires"] <= now:
            raise ValueError("Unknown, expired or completed lease")
        task = next((t for t in jobs(path) if digest(t) == row["job"]), None)
        if not task:
            raise ValueError("Stale job. Refresh the queue.")
        if error is None:
            try:
                result = accept(path, task, result)
            except ValueError as exc:
                error = str(exc)
        status = "failed" if error is not None else "done"
        payload = str(error)[:800] if error is not None else json.dumps(result, ensure_ascii=False)
        db.execute("UPDATE attempts SET status=?,result=? WHERE token=?", (status, payload, token))
        db.execute("UPDATE usage SET input_tokens=?, output_tokens=?, cost_usd=? WHERE token=?",
                   (input_tokens, output_tokens, cost_usd, token))
        out = dict(status=status, error=error, retry=status == "failed" and row["number"] < MAX_ATTEMPTS)
        if not error and isinstance(result, dict) and result.get("verdict") == "unverifiable":
            out["blocked"] = "unverifiable"
        return out


def history(path):
    with connection(path) as db:
        rows = db.execute("SELECT job,number,role,uid, status,expires,result FROM attempts ORDER BY rowid")
        # Screening outcomes are visible only through Workflow after both opinions.
        return [{**dict(row), "result": None if row["role"] == "wos_screener" else row["result"]}
                for row in rows]


def usage(path):
    with connection(path) as db:
        return [dict(row) for row in db.execute("""
            SELECT host,model,COUNT(*) attempts,SUM(input_tokens) input_tokens,
            SUM(output_tokens) output_tokens,SUM(cost_usd) known_cost_usd,
            COUNT(*)-COUNT(cost_usd) unknown_costs
            FROM attempts LEFT JOIN usage USING(token) GROUP BY host,model ORDER BY host,model
        """)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    sub = parser.add_subparsers(required=True, dest="action")
    lease = sub.add_parser("next")
    lease.add_argument("--role")
    lease.add_argument("--host")
    lease.add_argument("--model")
    lease.add_argument("--ready-only", action="store_true",
                       help="Defer extraction and audit jobs without approved source excerpts")
    complete = sub.add_parser("finish")
    complete.add_argument("token")
    complete.add_argument("file", type=Path)
    failure = sub.add_parser("fail")
    failure.add_argument("token")
    failure.add_argument("error")
    for command in (complete, failure):
        command.add_argument("--input-tokens", type=int)
        command.add_argument("--output-tokens", type=int)
        command.add_argument("--cost-usd", type=float)
    sub.add_parser("usage")
    sub.add_parser("history")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", args.project):
        parser.error("Invalid study id")
    path = review.ROOT / args.project
    accounting = {key: getattr(args, key, None) for key in ("input_tokens", "output_tokens", "cost_usd")}
    if args.action == "history":
        out = history(path)
    elif args.action == "usage":
        out = usage(path)
    elif args.action == "next":
        out = dispatch(path, args.role, host=args.host, model=args.model, ready_only=args.ready_only)
    elif args.action == "fail":
        out = finish(path, args.token, error=args.error, **accounting)
    else:
        try:
            data = json.loads(args.file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            out = finish(path, args.token, error=str(exc), **accounting)
        else:
            out = finish(path, args.token, data, **accounting)
    print(json.dumps(out, indent=2))
    if isinstance(out, dict) and out.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
