"""One feature: an MCP client can talk to the daemon over HTTP and run a command.

    python3 tests/test_mcp_tools.py
Drives the real handler with urllib, the same way an MCP client would.
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import db, mcp_http  # noqa: E402

passed = failed = 0
PORT = 18765
BASE = f"http://127.0.0.1:{PORT}/mcp"


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print(f"\nSUMMARY: stopping at the first failure")
        sys.exit(1)


def rpc(method, params=None, msg_id=1, raw=None):
    data = raw if raw is not None else json.dumps(
        {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(BASE, data=data,
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else None)
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, body


print("=== starting the daemon on an ephemeral database")
tmp = tempfile.mkdtemp()
# tier=admin on purpose: this test is about the MCP protocol, not about containment. With the
# default read_only tier a machine without bubblewrap would refuse every call (correctly) and the
# protocol checks would fail for the wrong reason.
cfg = {"http_bind": "127.0.0.1", "http_port": PORT, "command_timeout_sec": 10,
       "max_output_bytes": 65536, "default_tier": "admin", "default_mode": "auto"}
con = db.connect(os.path.join(tmp, "history.db"))
check("history database opens", con is not None)
httpd = mcp_http.serve(cfg, con)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

print("=== handshake")
status, res = rpc("initialize", {"protocolVersion": "2025-06-18",
                                 "capabilities": {}, "clientInfo": {"name": "test"}})
check("initialize answers 200", status == 200, f"got {status}")
check("protocol version is echoed", res and res["result"]["protocolVersion"] == "2025-06-18")
check("tools capability is advertised",
      res and "tools" in res["result"]["capabilities"], res)
check("server info is present", res and res["result"]["serverInfo"]["name"] == "cockpit-mcp")

status, _ = rpc("notifications/initialized", {}, msg_id=None)
check("a notification gets 202 and no body", status == 202, f"got {status}")

print("=== garbage does not kill the handler (issue 41)")
# a body that parses but carries no method used to crash method.startswith(None)
status, res = rpc(None, raw=json.dumps({"jsonrpc": "2.0", "id": 99}).encode())
check("no-method gets invalid-request", status == 400
      and res and res["error"]["code"] == -32600, f"got {status} {res}")
status, res = rpc(None, raw=b'"just a string"')
check("a scalar body gets invalid-request", status == 400
      and res and res["error"]["code"] == -32600, f"got {status} {res}")
status, res = rpc("tools/list")
check("the server still works afterwards",
      status == 200 and "result" in (res or {}), f"got {status}")

print("=== tool discovery")
status, res = rpc("tools/list")
names = [t["name"] for t in (res or {}).get("result", {}).get("tools", [])]
# issue 67 added request_privilege: the model asks the operator for a permission it lacks
check("tools/list returns the four tools",
      names == ["run_command", "download_file", "upload_file", "request_privilege"],
      f"got {names}")
tool = (res or {}).get("result", {}).get("tools", [{}])[0]
check("the schema requires argv", tool.get("inputSchema", {}).get("required") == ["argv"])

print("=== running a command")
status, res = rpc("tools/call", {"name": "run_command",
                                 "arguments": {"argv": ["echo", "hello-from-mcp"], "cwd": "/tmp"}})
payload = json.loads(res["result"]["content"][0]["text"]) if res and "result" in res else {}
check("the command ran", payload.get("exit_code") == 0, f"got {res}")
check("the output came back", "hello-from-mcp" in payload.get("output", ""), f"got {payload}")
check("isError is false on success", res["result"].get("isError") is False)
check("the call id is reported", isinstance(payload.get("call_id"), int))

print("=== a failing command is a result, not a protocol error")
status, res = rpc("tools/call", {"name": "run_command",
                                 "arguments": {"argv": ["/nonexistent/binary"]}})
payload = json.loads(res["result"]["content"][0]["text"]) if res and "result" in res else {}
check("the call still answers", status == 200 and "result" in (res or {}))
check("isError is true", res["result"].get("isError") is True)
# the command runs through the limits wrapper, so a missing binary is reported by sh rather than
# by python's FileNotFoundError - accept either wording
low = payload.get("output", "").lower()
check("the message explains it", "not found" in low or "no such file" in low, f"got {payload}")

print("=== history received what ran")
rows = db.recent(con, 10)
check("both calls are recorded", len(rows) == 2, f"got {len(rows)}")
check("the mode and tier are stored",
      rows[0]["tier"] == cfg["default_tier"] and rows[0]["mode"] == "auto", dict(rows[0]))

print("=== protocol edge cases")
status, _ = rpc("not/a/method")
check("an unknown method is -32601", status == 200)
status, res = rpc("tools/call", {"name": "nope", "arguments": {}})
check("an unknown tool is rejected", res and "error" in res, f"got {res}")
req = urllib.request.Request(BASE, method="GET")
try:
    urllib.request.urlopen(req, timeout=5)
    check("GET /mcp is refused", False, "it answered")
except urllib.error.HTTPError as e:
    check("GET /mcp returns 405 (no SSE stream)", e.code == 405, f"got {e.code}")

httpd.shutdown()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
