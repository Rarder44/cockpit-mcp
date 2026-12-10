"""One feature: the whole loop works - an MCP client asks, a human on the page decides, the model
gets the answer.

    python3 tests/test_integration.py

Starts the real daemon as a subprocess (no mocks anywhere), then plays both roles at once: an MCP
client over HTTP, and the Cockpit page over the unix socket.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18799
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        proc.kill()
        sys.exit(1)


def rpc(method, params=None, msg_id=1):
    data = json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method,
                       "params": params or {}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/mcp", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def page_ask(sock, obj, timeout=10):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(sock)
    s.sendall((json.dumps(obj) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        d = s.recv(65536)
        if not d:
            break
        buf += d
    s.close()
    return json.loads(buf.decode())


tmp = tempfile.mkdtemp()
sock = os.path.join(tmp, "daemon.sock")
cfg_path = os.path.join(tmp, "config.ini")
with open(cfg_path, "w") as fh:
    fh.write(f"""
[daemon]
http_bind = 127.0.0.1
http_port = {PORT}
socket_path = {sock}
db_path = {tmp}/history.db
[limits]
command_timeout_sec = 10
max_output_bytes = 65536
approval_timeout_sec = 8
[tiers]
default_tier = admin
default_mode = approval
writable_paths = /tmp
[sandbox]
bwrap_path = bwrap
drop_caps = false
unshare_net = false
user_uid = 1000
user_home = /tmp
""")

print("=== starting the real daemon")
proc = subprocess.Popen([sys.executable, "-m", "daemon.main", cfg_path], cwd=HERE,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for _ in range(50):
    if os.path.exists(sock):
        break
    time.sleep(0.1)
else:
    check("the daemon started", False, proc.stdout.read() if proc.stdout else "")
check("the control socket exists", os.path.exists(sock))

print("=== the page sees the daemon's configuration")
st = page_ask(sock, {"cmd": "status"})
check("status answers", st["ok"], st)
check("the tier is what the config says", st["tier"] == "admin", st)
check("the mode is approval", st["mode"] == "approval", st)

print("=== an MCP client asks for something, in approval mode")
result = {}


def client():
    result["r"] = rpc("tools/call", {"name": "run_command",
                                     "arguments": {"argv": ["echo", "integration-ok"]}})


threading.Thread(target=client, daemon=True).start()
time.sleep(0.8)

pend = page_ask(sock, {"cmd": "pending"})
check("the call is waiting for a human", pend["ok"] and len(pend["calls"]) == 1, pend)
check("the page can show the exact command",
      pend["calls"][0]["argv"] == ["echo", "integration-ok"], pend["calls"])
call_id = pend["calls"][0]["id"]

print("=== the page approves it and the model gets the output")
r = page_ask(sock, {"cmd": "approve", "id": call_id})
check("approval accepted", r["ok"] and r["was_waiting"] is True, r)
threading.Event().wait(1.0)
check("the client got an answer", "r" in result, "the call never returned")
payload = json.loads(result["r"]["result"]["content"][0]["text"])
check("the command ran", payload.get("exit_code") == 0, payload)
check("the output came back to the model", "integration-ok" in payload.get("output", ""), payload)
check("it is not flagged as an error", result["r"]["result"].get("isError") is False)

print("=== a rejection carries the operator's reason back to the model")
result2 = {}


def client2():
    result2["r"] = rpc("tools/call", {"name": "run_command",
                                      "arguments": {"argv": ["cat", "/etc/shadow"]}})


threading.Thread(target=client2, daemon=True).start()
time.sleep(0.8)
pend = page_ask(sock, {"cmd": "pending"})
check("the second call is waiting", len(pend["calls"]) == 1, pend)
r = page_ask(sock, {"cmd": "reject", "id": pend["calls"][0]["id"],
                   "reason": "do not read secrets in this session"})
check("rejection accepted", r["ok"] and r["decision"] == "rejected", r)
threading.Event().wait(1.0)
payload = json.loads(result2["r"]["result"]["content"][0]["text"])
check("the command did NOT run", "root:" not in payload.get("output", ""), payload)
check("the model is told it was refused", result2["r"]["result"].get("isError") is True, payload)
check("the operator's reason reached the model verbatim",
      "do not read secrets in this session" in payload.get("output", ""), payload)

print("=== the history shows both, with their decisions")
recent = page_ask(sock, {"cmd": "recent", "limit": 10})
decs = [c["approval"] for c in recent["calls"]]
check("both calls are recorded", len(recent["calls"]) == 2, recent["calls"])
check("one approved and one rejected", "approved" in decs and "rejected" in decs, decs)
check("the rejected one keeps the reason",
      any(c["reason"] == "do not read secrets in this session" for c in recent["calls"]),
      recent["calls"])

print("=== a timeout refuses rather than running")
result3 = {}


def client3():
    result3["r"] = rpc("tools/call", {"name": "run_command",
                                      "arguments": {"argv": ["echo", "nobody-was-watching"]}})


threading.Thread(target=client3, daemon=True).start()
time.sleep(9.5)  # longer than approval_timeout_sec = 8
payload = json.loads(result3["r"]["result"]["content"][0]["text"])
check("nothing ran", "nobody-was-watching" not in payload.get("output", ""), payload)
check("the model is told nobody answered", "nobody answered" in payload.get("output", "").lower(),
      payload)

proc.kill()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
