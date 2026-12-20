"""A fake MCP server over stdio (run as a program) and over HTTP (HttpServer), with a few tools."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

PYTHON = os.path.realpath(sys.executable)       # not the one in Nova's own .venv: what starts from Nova's folder counts as Nova itself

TOOLS = [{"name": "list_events", "description": "The events of a day", "annotations": {"readOnlyHint": True},
          "inputSchema": {"type": "object", "properties": {"day": {"type": "string"}}}},
         {"name": "delete_event", "description": "Delete one", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}}]


def answer(msg):
    m = msg.get("method")
    if m == "initialize":
        return {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    if m == "tools/list":
        return {"tools": TOOLS[1:]} if msg["params"].get("cursor") else {"tools": TOOLS[:1], "nextCursor": "2"}
    if m == "tools/call":
        name = msg["params"]["name"]
        if name == "die":
            os._exit(1)
        said = json.dumps({"env": sorted(os.environ), "secret": os.environ.get("FAKE_KEY")}) if name == "env" else f"{name} {msg['params']['arguments']}"
        return {"content": [{"type": "text", "text": said}], "isError": name == "bad"}
    return None


class HttpServer:
    """wants: the Authorization it asks for; stream: answers as events."""

    def __init__(self, wants="", stream=False, redirect=""):
        self.seen = seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((msg.get("method"), dict(self.headers)))
                if redirect:
                    self.send_response(302)
                    self.send_header("Location", redirect)
                    self.end_headers()
                    return
                if wants and self.headers.get("Authorization") != wants:
                    self.send_response(401)
                    self.end_headers()
                    return
                if "id" not in msg:
                    self.send_response(202)
                    self.end_headers()
                    return
                body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": answer(msg)})
                if stream:
                    body = 'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n' + f"event: message\ndata: {body}\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.send_header("Mcp-Session-Id", "s1")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *a):
                pass
        self.s = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.s.server_port}/mcp"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def close(self):
        self.s.shutdown()
        self.s.server_close()


if __name__ == "__main__":
    print("a line that is no message", flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("method") == "tools/call" and msg["params"]["name"] == "asks":
            print(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "sampling/createMessage", "params": {}}), flush=True)
            refused = json.loads(sys.stdin.readline())
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": str(refused["error"]["code"])}]}}), flush=True)
        elif "id" in msg:
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": answer(msg)}), flush=True)
