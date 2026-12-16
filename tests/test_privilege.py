"""One feature: privilege requests (issue 67) - the model asks the operator for a permission it
lacks, the page decides, the grant lands on the caller's scope (system token = system-wide,
named connection = its own row).

    python3 tests/test_privilege.py
No root, no docker: the container list is patched with a fixed answer so the id resolution is
deterministic, and the name-rule fallback is checked with a target nothing matches.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import control, db, docker_ro_proxy, privilege  # noqa: E402

passed = failed = 0
SOCK = None

# The container list is a live thing; for this test it is pinned, so the id resolution is
# deterministic and no real daemon is needed. "web" answers to name and id-prefix probes.
docker_ro_proxy.list_containers = lambda *a, **k: {
    "docker": [{"id": "abc123def456789", "names": ["web"], "project": ""}],
    "podman": [],
    "errors": {},
}


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        sys.exit(1)


def ask(obj):
    """Send one request, get one response - exactly what the cockpit stream channel would do."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(SOCK)
    s.sendall((json.dumps(obj) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        d = s.recv(65536)
        if not d:
            break
        buf += d
    s.close()
    return json.loads(buf.decode())


def watch(events, n=1):
    """Open a watching connection and collect n events into the list."""
    def reader():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(SOCK)
        s.sendall(b'{"cmd":"watch"}\n')
        buf = b""
        while len(events) < n:
            d = s.recv(65536)
            if not d:
                break
            buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    events.append(json.loads(line))
        s.close()
    t = threading.Thread(target=reader, daemon=True)
    t.start()
    return t


def model_thread(out, kind, target=None, path=None, conn_row=None, conn_name="system",
                 reason="the model needs it"):
    """One privilege.request() on its own thread, like the MCP handler would run it."""
    def run():
        out["res"] = privilege.request(ctx, "read_only", conn_name, conn_row,
                                       kind, path, target, reason)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def wait_for(cond, cap=4.0):
    """Poll until cond() or the cap: tight interval, no fixed sleeps (AGENTS.md)."""
    deadline = time.monotonic() + cap
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


print("=== setup")
tmp = tempfile.mkdtemp()
SOCK = os.path.join(tmp, "run", "daemon.sock")
con = db.connect(os.path.join(tmp, "history.db"))
check("history opens", con is not None)
cfg = {"default_tier": "read_only", "default_mode": "approval", "writable_paths": ["/tmp"],
       "approval_timeout_sec": 2, "http_bind": "0.0.0.0", "http_port": 9090}
ctx = {"cfg": cfg, "con": con}
srv = control.serve(ctx, SOCK)
check("control socket is up", os.path.exists(SOCK))

print("=== a request parks, the page sees it, approve grants it (system scope)")
events = []
watch(events, 4)
time.sleep(0.2)
out = {}
model_thread(out, "writable_path", path="/srv/data", reason="need to write the app log")
check("it parks on the queue", wait_for(lambda: len(db.priv_pending(con)) == 1))
rid = db.priv_pending(con)[0]["id"]
r = ask({"cmd": "priv_requests"})
check("the page fetch sees it", r["ok"] and len(r["requests"]) == 1 and
      r["requests"][0]["kind"] == "writable_path" and r["requests"][0]["target"] == "/srv/data", r)
check("the row says where the grant would apply", r["requests"][0]["scope"] == "system", r)
r = ask({"cmd": "priv_decide", "id": rid, "decision": "approved"})
check("approve is ok and carries the note", r["ok"] and "writable paths" in r["note"], r)
check("the model thread woke up granted",
      wait_for(lambda: out.get("res")) and out["res"][1] == "granted", out)
check("the grant reached the live cfg", "/srv/data" in cfg["writable_paths"], cfg["writable_paths"])
check("and the settings table", json.loads(db.get_setting(con, "writable_paths") or "null")
      == ["/tmp", "/srv/data"], db.get_setting(con, "writable_paths"))
check("the row is decided", db.get_priv_request(con, rid)["status"] == "approved")

print("=== an identical pending request is not created twice")
out_a, out_b = {}, {}
model_thread(out_a, "create_containers")
check("the first one parks", wait_for(lambda: len(db.priv_pending(con)) == 1))
rid2 = db.priv_pending(con)[0]["id"]
model_thread(out_b, "create_containers")
time.sleep(0.3)
check("still one row on the page", len(db.priv_pending(con)) == 1, db.priv_pending(con))
ask({"cmd": "priv_decide", "id": rid2, "decision": "approved"})
check("both callers got the one decision",
      wait_for(lambda: out_a.get("res") and out_b.get("res"))
      and out_a["res"][0] == out_b["res"][0] == rid2
      and out_a["res"][1] == "granted" and out_b["res"][1] == "granted", (out_a, out_b))
pol = json.loads(db.get_setting(con, "container_policy") or "{}")
check("the create flag is on", pol.get("create") is True, pol)

print("=== decline marks it and says who said no")
out = {}
model_thread(out, "container_write", target="web")
check("it parks", wait_for(lambda: len(db.priv_pending(con)) == 1))
rid3 = db.priv_pending(con)[0]["id"]
r = ask({"cmd": "priv_decide", "id": rid3, "decision": "declined"})
check("decline is ok", r["ok"] and "declined" in r["note"], r)
check("the model thread woke up declined",
      wait_for(lambda: out.get("res")) and out["res"][1] == "declined", out)

print("=== a container target resolves to its full id in the policy")
out = {}
model_thread(out, "container_read", target="web")
wait_for(lambda: len(db.priv_pending(con)) == 1)
rid4 = db.priv_pending(con)[0]["id"]
ask({"cmd": "priv_decide", "id": rid4, "decision": "approved"})
pol = json.loads(db.get_setting(con, "container_policy") or "{}")
check("the decision is keyed by the full id", pol["decisions"].get("abc123def456789") == "read", pol)
check("the note says what was granted",
      wait_for(lambda: out.get("res")) and "1 container" in (out["res"][2] or ""), out)

print("=== a target nothing matches is stored as a name rule, not refused")
out = {}
model_thread(out, "container_read", target="ghost")
wait_for(lambda: len(db.priv_pending(con)) == 1)
rid5 = db.priv_pending(con)[0]["id"]
ask({"cmd": "priv_decide", "id": rid5, "decision": "approved"})
pol = json.loads(db.get_setting(con, "container_policy") or "{}")
check("the name rule is in the policy", pol["decisions"].get("ghost") == "read", pol)
check("the model is told it matched nothing",
      wait_for(lambda: out.get("res")) and "by name" in (out["res"][2] or ""), out)

print("=== the docker sockets switch grants system-wide")
out = {}
model_thread(out, "docker_sockets")
wait_for(lambda: len(db.priv_pending(con)) == 1)
rid6 = db.priv_pending(con)[0]["id"]
ask({"cmd": "priv_decide", "id": rid6, "decision": "approved"})
check("the live cfg exposes the sockets", cfg["expose_container_sockets"] is True, cfg)
check("the setting persisted", db.get_setting(con, "expose_container_sockets") == "true")

print("=== timeout: nobody answered, the model is told so")
out = {}
model_thread(out, "docker_sockets", reason="another one")
wait_for(lambda: len(db.priv_pending(con)) == 1)
rid7 = db.priv_pending(con)[0]["id"]
check("it timed out by itself",
      wait_for(lambda: out.get("res"), cap=5) and out["res"][1] == "timeout", out)
check("the row says timeout", db.get_priv_request(con, rid7)["status"] == "timeout",
      db.get_priv_request(con, rid7))
check("a stale decide is refused, not crashed",
      ask({"cmd": "priv_decide", "id": 99999, "decision": "approved"})["ok"] is False)

print("=== connection scope: the grant stays inside the caller's row")
cid = db.add_connection(con, "client-a", "tok-a", "read_only", "approval")
conn_row = db.lookup_token(con, "tok-a")
check("the connection exists", conn_row is not None and conn_row["id"] == cid)
out = {}
model_thread(out, "writable_path", path="/srv/app", conn_row=conn_row, conn_name="client-a")
wait_for(lambda: len(db.priv_pending(con)) == 1)
r = ask({"cmd": "priv_requests"})
check("the page sees the scope", r["requests"][0]["scope"] == "connection" and
      r["requests"][0]["connection"] == "client-a", r)
ask({"cmd": "priv_decide", "id": r["requests"][0]["id"], "decision": "approved"})
check("the model got it", wait_for(lambda: out.get("res")) and out["res"][1] == "granted", out)
row = db.lookup_token(con, "tok-a")
check("the path went to the connection row",
      json.loads(row["extra_writable"] or "[]") == ["/srv/app"], row["extra_writable"])
check("the system list was NOT touched", "/srv/app" not in cfg["writable_paths"],
      cfg["writable_paths"])
# the other kinds land on their own columns
for kind, col, want in (("docker_sockets", "docker_access", 1),
                        ("create_containers", "can_create", 1),
                        ("container_read", "read_list", "web")):
    out = {}
    model_thread(out, kind, target="web", conn_row=conn_row, conn_name="client-a")
    wait_for(lambda: len(db.priv_pending(con)) == 1)
    ask({"cmd": "priv_decide", "id": db.priv_pending(con)[0]["id"], "decision": "approved"})
    wait_for(lambda: out.get("res"))
    row = db.lookup_token(con, "tok-a")
    got = row[col]
    check(f"{kind} -> {col}", (want in str(got)) if isinstance(want, str) else got == want,
          f"{col}={got!r}")

print("=== bad arguments are data, not a parked request")
rid, status, note = privilege.request(ctx, "read_only", "system", None, "nonsense", None, None, None)
check("an unknown kind is refused", status == "invalid" and "kind must be" in note, (status, note))
rid, status, note = privilege.request(ctx, "read_only", "system", None, "writable_path",
                                      "relative/path", None, None)
check("a relative path is refused", status == "invalid" and "absolute" in note, (status, note))
rid, status, note = privilege.request(ctx, "read_only", "system", None, "container_read",
                                      None, "  ", None)
check("an empty target is refused", status == "invalid", (status, note))

print("=== the events were pushed, the page did not poll")
kinds = [e.get("event") for e in events]
check("priv_pending and priv_resolved arrived",
      "priv_pending" in kinds and "priv_resolved" in kinds, events)
pend = [e for e in events if e.get("event") == "priv_pending"]
check("the pending event carries what the banner shows",
      pend and pend[0].get("kind") and "reason" in pend[0], pend[:1])

print("=== end to end over HTTP: the tool the model really calls")
import urllib.request  # noqa: E402  (stdlib only, like the rest of the tests)

from daemon import mcp_http  # noqa: E402
cfg["require_token"] = True
cfg["http_port"] = 0   # an ephemeral port: server_address below tells us which one it got
db.set_setting(con, "system_token", "tok-e2e")
httpd = mcp_http.serve(cfg, con)
threading.Thread(target=httpd.serve_forever, daemon=True).start()   # like test_mcp_tools
port = httpd.server_address[1]
url = f"http://127.0.0.1:{port}/mcp"


def rpc(body, token=None):
    """One JSON-RPC call over HTTP. Returns (status, parsed body)."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def priv_call(arguments, out, token="tok-e2e"):
    """One tools/call of request_privilege on its own thread, like the MCP client would."""
    def run():
        _, res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": "request_privilege", "arguments": arguments}},
                     token=token)
        out["res"] = res
    threading.Thread(target=run, daemon=True).start()


status, res = rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "request_privilege",
                              "arguments": {"kind": "docker_sockets", "reason": "no token"}}})
check("without a token the request is refused", status == 401, (status, res))
check("and nothing was parked", db.priv_pending(con) == [], db.priv_pending(con))

out = {}
priv_call({"kind": "writable_path", "path": "/srv/e2e", "reason": "e2e check"}, out)
check("the HTTP request parks on the queue", wait_for(lambda: len(db.priv_pending(con)) == 1))
rid8 = db.priv_pending(con)[0]["id"]
ask({"cmd": "priv_decide", "id": rid8, "decision": "approved"})
check("the model got granted",
      wait_for(lambda: out.get("res")) and
      json.loads(out["res"]["result"]["content"][0]["text"])["status"] == "granted", out)
check("the granted call is not marked isError",
      out["res"]["result"].get("isError") is False, out["res"])
check("and the grant is in effect", "/srv/e2e" in cfg["writable_paths"], cfg["writable_paths"])

out = {}
priv_call({"kind": "create_containers", "reason": "e2e decline"}, out)
wait_for(lambda: len(db.priv_pending(con)) == 1)
ask({"cmd": "priv_decide", "id": db.priv_pending(con)[0]["id"], "decision": "declined"})
check("a declined call is an error RESULT, not a protocol error",
      wait_for(lambda: out.get("res")) and
      out["res"]["result"].get("isError") is True and
      json.loads(out["res"]["result"]["content"][0]["text"])["status"] == "declined", out)
httpd.server_close()

srv.close()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)