"""One feature: a daemon that fails AT STARTUP writes its reason to the log file the page reads
(issue 70): the tee must be up BEFORE config.load() can fail, so a bad config.ini no longer
prints only to stderr (the journal) while the page's log stays silent.

    python3 tests/test_daemon_startup_log.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
passed = failed = 0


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
log = os.path.join(tmp, "startup.log")

print("=== a config that fails validation still lands in the log file")
text = open(os.path.join(ROOT, "config-DEFAULT.ini")).read()
# valid INI, but an asserted key removed: config.load() must fail on it
broken = re.sub(r"^command_timeout_sec\s*=.*$", "", text, flags=re.M)
broken = re.sub(r"^log_path\s*=.*$", f"log_path = {log}", broken, flags=re.M)
broken = re.sub(r"^db_path\s*=.*$", f"db_path = {os.path.join(tmp, 'history.db')}", broken, flags=re.M)
broken = re.sub(r"^socket_path\s*=.*$", f"socket_path = {os.path.join(tmp, 'ctl.sock')}", broken, flags=re.M)
p = os.path.join(tmp, "broken.ini")
open(p, "w").write(broken)

r = subprocess.run([sys.executable, "-m", "daemon.main", p], cwd=ROOT,
                   capture_output=True, text=True, timeout=30)
check("the daemon exits non-zero on a bad config", r.returncode != 0, r.returncode)
check("the log file was created (the tee went up before the failure)", os.path.exists(log))
logged = open(log).read() if os.path.exists(log) else ""
check("the reason (the missing key) is in the log file the page reads",
      "command_timeout_sec" in logged, logged[-300:])
check("the terminal got the same reason", "command_timeout_sec" in r.stderr, r.stderr[-300:])

print("=== an import-time failure (a module missing from the tree) also lands in the log")
# issue 73: a release zip shipped without daemon/privilege.py; the daemon died with an
# ImportError at import time, before any output existed. The runtime imports now sit inside
# main(), after the tee: the traceback must reach the log file too.
d = os.path.join(tmp, "tree")
os.makedirs(d)
shutil.copytree(os.path.join(ROOT, "daemon"), os.path.join(d, "daemon"),
                ignore=shutil.ignore_patterns("__pycache__"))
os.remove(os.path.join(d, "daemon", "privilege.py"))
log2 = os.path.join(tmp, "import.log")
ok_cfg = re.sub(r"^log_path\s*=.*$", f"log_path = {log2}", text, flags=re.M)
ok_cfg = re.sub(r"^db_path\s*=.*$", f"db_path = {os.path.join(tmp, 'h3.db')}", ok_cfg, flags=re.M)
ok_cfg = re.sub(r"^socket_path\s*=.*$", f"socket_path = {os.path.join(tmp, 'c3.sock')}", ok_cfg, flags=re.M)
p3 = os.path.join(tmp, "ok.ini")
open(p3, "w").write(ok_cfg)
r3 = subprocess.run([sys.executable, "-m", "daemon.main", p3], cwd=d,
                    capture_output=True, text=True, timeout=30)
check("the daemon exits non-zero when a module is missing", r3.returncode != 0, r3.returncode)
logged2 = open(log2).read() if os.path.exists(log2) else ""
check("the ImportError is in the log file the page reads",
      "privilege" in logged2, logged2[-300:])

# the fallback for a config.ini without log_path is already covered by test_daemon_log.py
# ("log_path falls back to the default"); running a healthy daemon here would just block.

print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)