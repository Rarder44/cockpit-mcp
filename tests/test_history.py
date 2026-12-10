"""One feature: a command that ran is in the history, with its outcome.

    python3 tests/test_history.py
Fails fast on the first problem and prints a SUMMARY at the end.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import db, executor  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        failed += 1
        print(f"\nSUMMARY: 0/{passed + failed} ... stopping at the first failure")
        sys.exit(1)


print("=== history")
tmp = tempfile.mkdtemp()
con = db.connect(os.path.join(tmp, "history.db"))
check("database opens and creates the table", con is not None)

row = db.record(con, ["echo", "hello"], "/tmp", "read_only", "auto", connection="test")
check("a call is recorded as pending", row > 0, f"got {row}")

# tier=admin on purpose: this test is about the history, not about containment, and a machine
# without bubblewrap would otherwise refuse the command and fail for the wrong reason.
res = executor.run(["echo", "hello"], cwd="/tmp", timeout=5, tier="admin")
check("the command ran", res.exit_code == 0 and "hello" in res.output, f"got {res.exit_code}")

db.finish(con, row, res.exit_code, res.output, res.duration_ms, 65536, approval="approved")
got = db.get(con, row)
check("the outcome is stored", got and got["exit_code"] == 0 and "hello" in got["output"])
check("argv survives as json", got and '"echo"' in got["argv"])

print("=== truncation")
big = "x" * 1000
db.finish(con, row, 0, big, 1, 100, approval="approved")
got = db.get(con, row)
check("long output is truncated", got["truncated"] == 1 and len(got["output"]) == 100)
check("the real size is kept", got["output_bytes"] == 1000, f"got {got['output_bytes']}")

print("=== listing and searching")
db.record(con, ["systemctl", "status"], None, "admin", "approval")
recent = db.recent(con, 10)
check("recent returns newest first", len(recent) == 2 and recent[0]["argv"].find("systemctl") >= 0)
hits = db.search(con, "journalctl")
check("search finds nothing when it should", hits == [])
db.record(con, ["journalctl", "-n", "5"], None, "read_only", "auto")
check("search finds what is there", len(db.search(con, "journalctl")) == 1)

print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
