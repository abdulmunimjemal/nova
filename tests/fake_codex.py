#!/usr/bin/env python3
"""A fake `codex app-server`: the few requests Nova makes of it, over stdio. Every request is written to $HOME/codex-seen."""
import json
import os
import sys

READ, WRITE = {"readOnlyHint": True}, {"readOnlyHint": False}


def tool(about, hints=None):
    return {"description": about, "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}, "annotations": hints}


SERVERS = [
    {"name": "codex_apps", "authStatus": "bearerToken", "tools": {
        "post.search": tool("Find mail", READ), "post.send": tool("Send mail", WRITE), "post.labels": tool("The labels"),
        "days.list": tool("Events", READ), "days.create": tool("New event", WRITE)}},
    {"name": "board", "authStatus": "notLoggedIn", "tools": {}}]


def answer(m, p):
    if m == "account/read":
        return {"account": {"type": "chatgpt", "email": "me@x.org"} if not os.environ.get("SIGNED_OUT") else None}
    if m == "thread/start":
        return {"thread": {"id": "t1"}}
    if m == "mcpServerStatus/list":
        return {"data": SERVERS[1:]} if p.get("cursor") else {"data": SERVERS[:1], "nextCursor": "x"}
    if m == "mcpServer/tool/call":
        return {"content": [{"type": "text", "text": f"{p['tool']} says {p['arguments']}"}], "isError": False}
    return {}


for line in sys.stdin:
    msg = json.loads(line)
    with open(os.path.join(os.environ["HOME"], "codex-seen"), "a") as f:
        f.write(json.dumps([msg["method"], msg.get("params"), os.environ.get("CODEX_HOME", "")]) + "\n")
    if "id" in msg:
        if msg["method"] == "mcpServer/tool/call" and msg["params"]["tool"] == "post.labels":
            print(json.dumps({"id": msg["id"], "error": {"message": "no such label"}}), flush=True)
        else:
            print(json.dumps({"id": msg["id"], "result": answer(msg["method"], msg.get("params") or {})}), flush=True)
