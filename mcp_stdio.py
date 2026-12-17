"""Minimal read-only MCP stdio endpoint for role discovery and delivery status."""
import json
import sys

from platforms_cli import ROOT, role

TOOLS = [
    {"name": "review_roles", "description": "List local engineering review roles.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "delivery_status", "description": "Last verification status without study identifiers.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]


def handle(request):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in request:
        return None
    base = dict(jsonrpc="2.0", id=request["id"])
    method = request.get("method")
    params = request.get("params", {})
    if not isinstance(params, dict):
        return dict(base, error=dict(code=-32602, message="Invalid parameters"))
    if method == "initialize":
        version = params.get("protocolVersion")
        if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            version = "2025-11-25"
        result = dict(protocolVersion=version, capabilities={"tools": {}},
                      serverInfo=dict(name="engineering-review-lab", version="0.1.0"))
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if params.get("arguments", {}) != {} or name not in [t["name"] for t in TOOLS]:
            return dict(base, error=dict(code=-32602, message="Unknown tool or unexpected arguments"))
        if name == "review_roles":
            value = {p.stem: role(p.stem)["description"] for p in sorted((ROOT / ".codex/agents").glob("*.toml"))}
        else:
            f = ROOT / ".checks/latest.json"
            receipt = json.loads(f.read_text(encoding="utf8")) if f.exists() else {}
            value = {k: receipt.get(k) for k in ("commit", "finished", "checks", "status")}
        result = dict(content=[dict(type="text", text=json.dumps(value))])
    else:
        return dict(base, error=dict(code=-32601, message="Unknown method"))
    return dict(base, result=result)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        else:
            try:
                response = handle(request)
            except (ValueError, OSError):
                response = dict(jsonrpc="2.0", id=request.get("id"),
                                error=dict(code=-32603, message="Local status unavailable"))
        if response is not None:
            print(json.dumps(response), flush=True)
