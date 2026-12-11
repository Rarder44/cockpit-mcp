"""One feature: the daemon copies its output to a log file the page can read (issue 20).

    python3 tests/test_daemon_log.py
"""
import io
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import config, main  # noqa: E402

passed = failed = 0
DEFAULT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "config-DEFAULT.ini")


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        sys.exit(1)


tmp = tempfile.mkdtemp()

print("=== config: the key is read, and an old config.ini without it still works")
text = open(DEFAULT).read()
check("the shipped defaults carry log_path", "log_path =" in text)
check("the default is the documented path",
      re.search(r"log_path\s*=\s*/var/log/cockpit-mcp\.log", text) is not None)

old = re.sub(r"^log_path\s*=.*$", "", text, flags=re.M)  # a config.ini written before issue 20
p_old = os.path.join(tmp, "old.ini")
open(p_old, "w").write(old)
cfg = config.load(p_old)
check("an old config.ini loads", cfg is not None)
check("log_path falls back to the default", cfg["log_path"] == "/var/log/cockpit-mcp.log", cfg)

p_new = os.path.join(tmp, "new.ini")
open(p_new, "w").write(text)
cfg2 = config.load(p_new)
check("a new config.ini keeps its value", cfg2["log_path"] == "/var/log/cockpit-mcp.log", cfg2)

print("=== open_log: world-readable, and the tee writes both places")
log = os.path.join(tmp, "logs", "cockpit-mcp.log")
f = main.open_log(log)
check("the log file opens (parent dir created too)", f is not None)
mode = os.stat(log).st_mode & 0o777
check("the log file is world-readable", mode & 0o004 == 0o004, oct(mode))

stream = io.StringIO()
tee = main._Tee(stream, f)
tee.write("[main] hello\n")
check("the tee reaches the original stream", stream.getvalue() == "[main] hello\n")
logged = open(log).read()
check("the tee reaches the file", "[main] hello" in logged)
# issue 40: the FILE gets a timestamp, the terminal does not
check("the logged line starts with an ISO timestamp",
      re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:?\d{0,2} \[main\] hello", logged) is not None,
      logged)
check("the terminal line has no timestamp", stream.getvalue().startswith("[main]"))
# a line split across writes (print() does this) still gets exactly one timestamp
tee.write("[main] split")
tee.write(" line\n")
logged = open(log).read()
check("a split line is timestamped once",
      logged.count("[main] split line") == 1
      and re.search(r"\d{4}-\d{2}-\d{2}T\S+ \[main\] split line", logged) is not None, logged)
f.close()

print("=== open_log on an unusable path is a warning, not a crash")
bad = main.open_log("/proc/definitely/not/writable.log")
check("a broken log path returns None", bad is None)

print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)