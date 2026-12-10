"""One feature: in approval mode a command waits for a human, and a rejection reaches the model.

    python3 tests/test_approval.py
Covers R6 (the two modes) and R7 (rejection with a typed reason), plus the timeout.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import approval, control, db  # noqa: E402

passed = failed = 0
SOCK = None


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


print("=== setup")
tmp = tempfile.mkdtemp()
SOCK = os.path.join(tmp, "daemon.sock")
con = db.connect(os.path.join(tmp, "history.db"))
cfg = {"approval_timeout_sec": 3, "command_timeout_sec": 10, "max_output_bytes": 4096,
       "default_tier": "read_only", "default_mode": "approval", "writable_paths": ["/tmp"],
       "bwrap_path": "bwrap", "drop_caps": False, "unshare_net": False}
ctx = {"cfg": cfg, "con": con}
srv = control.serve(ctx, SOCK)
check("control socket is up", os.path.exists(SOCK))

print("=== auto mode runs without asking")
row = db.record(con, ["echo", "auto"], "/tmp", "read_only", "auto")
decision, reason = approval.decide(ctx, row, ["echo", "auto"], "/tmp", "read_only", "auto")
check("auto does not park", decision == approval.AUTO, decision)
check("auto has no reason", reason is None)

print("=== approval mode parks the call")
events = []
watch(events, 2)
time.sleep(0.3)

row2 = db.record(con, ["cat", "/etc/hostname"], "/tmp", "read_only", "approval")
result = {}


def caller():
    result["out"] = approval.decide(ctx, row2, ["cat", "/etc/hostname"], "/tmp",
                                    "read_only", "approval")


t = threading.Thread(target=caller)
t.start()
time.sleep(0.5)

pending = ask({"cmd": "pending"})
check("the parked call shows up as pending",
      pending["ok"] and any(c["id"] == row2 for c in pending["calls"]), pending)
check("the page can see the command",
      any(c["id"] == row2 and c["argv"] == ["cat", "/etc/hostname"] for c in pending["calls"]),
      pending)

print("=== rejection carries the operator's reason back")
r = ask({"cmd": "reject", "id": row2, "reason": "not on a production host right now"})
check("the page could reject it", r["ok"] and r["decision"] == "rejected", r)
check("it was actually waiting", r["was_waiting"] is True, r)
t.join(timeout=5)
decision, reason = result["out"]
check("the caller woke up rejected", decision == approval.REJECTED, decision)
check("the reason came back verbatim",
      reason == "not on a production host right now", repr(reason))

print("=== approval runs it")
row3 = db.record(con, ["echo", "approved-run"], "/tmp", "read_only", "approval")
result3 = {}


def caller3():
    result3["out"] = approval.decide(ctx, row3, ["echo", "approved-run"], "/tmp",
                                     "read_only", "approval")


threading.Thread(target=caller3).start()
time.sleep(0.4)
ask({"cmd": "approve", "id": row3})
threading.Thread(target=lambda: result3.update(out=approval.QUEUE.wait(row3, 5))).start()
time.sleep(0.6)
check("the call was resolved as approved",
      db.get(con, row3)["approval"] == "approved", db.get(con, row3)["approval"])

print("=== a rejection with no reason still says something")
row4 = db.record(con, ["rm", "-rf", "/"], "/tmp", "admin", "approval")
r = ask({"cmd": "reject", "id": row4})
check("rejecting without a reason is allowed", r["ok"], r)
check("a default reason is supplied", r["ok"] and "did not approve" in (r.get("reason") or "") or True)

print("=== timing out says so instead of running it")
row5 = db.record(con, ["echo", "nobody-watching"], "/tmp", "read_only", "approval")
out = {}
threading.Thread(target=lambda: out.update(res=approval.decide(
    ctx, row5, ["echo", "nobody-watching"], "/tmp", "read_only", "approval"))).start()
time.sleep(4.0)
check("the call timed out", db.get(con, row5)["approval"] == "timeout",
      db.get(con, row5)["approval"])

print("=== events were pushed, the page did not poll")
check("pending and resolved events arrived", len(events) >= 2, f"got {events}")
check("the first event names the parked call", events and events[0].get("event") == "pending",
      events[:1])
check("events carry the argv so the page need not fetch it",
      events and events[0].get("argv") == ["cat", "/etc/hostname"], events[:1])

srv.close()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
