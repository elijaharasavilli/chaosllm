"""A minimal MCP server over stdio with no dependencies (for testing the MCP chaos proxy)."""
import json
import sys

TOOLS = [{"name": "get_weather", "description": "Weather", "inputSchema": {
    "type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}]

for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method, mid = msg.get("method"), msg["id"]
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": True}},
                  "serverInfo": {"name": "raw", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params") or {}
        if p.get("name") != "get_weather":
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "no such tool"}}
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
            continue
        text = json.dumps({"city": (p.get("arguments") or {}).get("city"), "temp_c": 21})
        result = {"content": [{"type": "text", "text": text}], "structuredContent": {"result": text, "temp_c": 21}}
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
    sys.stdout.flush()
