"""One feature: the tiers actually contain the command.

    python3 tests/test_sandbox.py          # meaningful as root; as a normal user most checks SKIP

The read-only tier promises "reads anything, writes nothing, signals nobody". Each half is tested,
because a read-only mount alone does not deliver the last one (measured: a ro mount does not stop
connect() on a unix socket, and signals are not filesystem writes at all).
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import executor, sandbox  # noqa: E402

passed = failed = skipped = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        sys.exit(1)


def skip(name, why):
    global skipped
    print(f"  SKIP  {name} ({why})")
    skipped += 1


CFG = {"command_timeout_sec": 10, "max_output_bytes": 65536, "writable_paths": ["/tmp"],
       "bwrap_path": "bwrap", "drop_caps": True, "unshare_net": False,
       "user_uid": 65534, "user_home": "/tmp"}
IS_ROOT = os.geteuid() == 0
HAVE_BWRAP = shutil.which("bwrap") is not None

print("=== environment")
print(f"  root: {IS_ROOT}   bwrap: {HAVE_BWRAP}   capsh: {shutil.which('capsh') is not None}")

print("=== the argv that gets built")
argv = sandbox.build(["echo", "hi"], "admin", CFG)
check("admin tier adds no sandbox", "bwrap" not in argv, argv)
check("admin passes argv through last", argv[-2:] == ["echo", "hi"], argv)
check("the limits shell ends in exec", "exec" in argv[2], argv[2])

if not HAVE_BWRAP:
    skip("the read_only argv", "bwrap is not installed here")
else:
    argv = sandbox.build(["echo", "hi"], "read_only", CFG)
    check("read_only uses bwrap", argv[0].endswith("bwrap"), argv[0])
    check("host root is bound read-only", ["--ro-bind", "/", "/"] == argv[1:4], argv[1:4])
    check("/proc is a ro bind, not a fresh mount", "--proc" not in argv,
          "a fresh procfs lets root write /proc/sys on the real host")
    check("/tmp is the writable exception", "--tmpfs" in argv)

print("=== refusal, not silent weakening")
if not HAVE_BWRAP:
    try:
        sandbox.build(["echo"], "read_only", CFG)
        check("missing bwrap is refused", False, "it built a command anyway")
    except sandbox.SandboxError:
        check("missing bwrap is refused", True)
    r = executor.run(["echo", "hi"], tier="read_only", cfg=CFG)
    check("the executor reports the refusal as data", r.exit_code == 78, r.exit_code)
else:
    skip("missing bwrap is refused", "bwrap is installed here")
try:
    sandbox.build(["echo"], "nonsense", CFG)
    check("an unknown tier is refused", False)
except sandbox.SandboxError:
    check("an unknown tier is refused", True)

if not IS_ROOT:
    print("\n=== containment checks need root: reading everything is what the tier is for")
    skip("write blocking", "not root")
    skip("signal blocking", "not root")
    print(f"\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped")
    sys.exit(1 if failed else 0)

print("=== read_only: writes are blocked, reads are not")
r = executor.run(["/bin/sh", "-c", "echo x > /etc/cockpit-mcp-test"], tier="read_only", cfg=CFG)
check("a write to /etc fails", r.exit_code != 0, r.output)
check("the reason is the filesystem, not a policy", "Read-only file system" in r.output, r.output)
r = executor.run(["/bin/sh", "-c", "echo x > /tmp/cockpit-mcp-test"], tier="read_only", cfg=CFG)
check("the declared exception works", r.exit_code == 0, r.output)
os.path.exists("/tmp/cockpit-mcp-test") and os.remove("/tmp/cockpit-mcp-test")

r = executor.run(["/bin/sh", "-c", "echo x > /proc/sys/kernel/domainname"], tier="read_only", cfg=CFG)
check("a write to /proc/sys fails", r.exit_code != 0, r.output)

r = executor.run(["/bin/sh", "-c", "head -c 6 /etc/shadow"], tier="read_only", cfg=CFG)
check("reading a root-only file still works", r.exit_code == 0 and r.output.strip(),
      f"exit={r.exit_code} out={r.output!r}")

r = executor.run(["/bin/sh", "-c", "ls -d /proc/[0-9]* | wc -l"], tier="read_only", cfg=CFG)
inside = int(r.output.strip() or 0)
host = len([d for d in os.listdir("/proc") if d.isdigit()])
check("host processes stay visible", inside >= host - 2, f"{inside} vs {host}")

print("=== read_only: signals are blocked, which is the part a ro mount does not give")
# The victim must be owned by ANOTHER uid: kill() on a same-uid process succeeds without CAP_KILL,
# so a root-owned victim would report success no matter what we dropped.
if shutil.which("setpriv") is None:
    skip("signal blocking", "setpriv not installed")
else:
    nobody = subprocess.Popen(["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
                               "sleep", "30"])
    time.sleep(0.5)
    r = executor.run(["/bin/sh", "-c", f"kill -0 {nobody.pid}"], tier="read_only", cfg=CFG)
    if shutil.which("capsh") is None:
        skip("CAP_KILL drop", "capsh not installed")
    else:
        check("cannot signal another uid's process", r.exit_code != 0, r.output)
    nobody.kill(); nobody.wait()

print("=== admin tier is genuinely unsandboxed")
r = executor.run(["/bin/sh", "-c", "echo x > /tmp/cockpit-mcp-admin"], tier="admin", cfg=CFG)
check("admin can write to /tmp", r.exit_code == 0, r.output)
os.path.exists("/tmp/cockpit-mcp-admin") and os.remove("/tmp/cockpit-mcp-admin")

print("=== argv survives the limits shell untouched")
r = executor.run(["/bin/sh", "-c", "printf '%s' \"$1\"", "sh", "a b'c\"d"],
                 tier="read_only", cfg=CFG)
check("arguments with quotes and spaces arrive intact", r.output == "a b'c\"d", repr(r.output))

print(f"\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)
