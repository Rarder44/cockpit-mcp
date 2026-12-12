"""One feature: the MCP file tools (issue 51) — download and upload through the tier sandbox.

    python3 tests/test_file_tools.py     # read_only checks need root; admin checks run anywhere

The tools are argv builders in mcp_http plus the executor; this test exercises exactly that:
download relays the file base64 (every tier), the size cap refuses big files inside the sandbox,
and upload is gated by the tier alone — read_only writes its declared writable folders and gets
EROFS everywhere else, admin writes anywhere. No HTTP, no daemon, no network.
"""
import base64
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import executor, mcp_http, sandbox  # noqa: E402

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
       "user_uid": 65534, "user_home": "/tmp",
       "socket_path": "/tmp/cockpit-mcp-filetest/daemon.sock"}
IS_ROOT = os.geteuid() == 0
HAVE_BWRAP = shutil.which("bwrap") is not None
SANDBOXED = IS_ROOT and HAVE_BWRAP

print("=== environment")
print(f"  root: {IS_ROOT}   bwrap: {HAVE_BWRAP}")

# ===== download =====
print("=== download_file: the file comes back base64, the cap is enforced")
rec, run, stdin = mcp_http.download_argv("/etc/hostname", 5242880)
check("the recorded argv is readable on the page", rec == ["download_file", "/etc/hostname"], rec)
r = executor.run(run, tier="admin", cfg=CFG)
want = open("/etc/hostname", "rb").read()
check("admin downloads /etc/hostname", r.exit_code == 0
      and base64.b64decode(r.output) == want, r.output[:100])
if SANDBOXED:
    r = executor.run(run, tier="read_only", cfg=CFG)
    check("read_only downloads /etc/hostname (the tier reads anything)", r.exit_code == 0
          and base64.b64decode(r.output) == want, r.output[:100])
else:
    skip("read_only download", "needs root and bwrap")

rec, run, stdin = mcp_http.download_argv("/nonexistent/mcp-file", 5242880)
r = executor.run(run, tier="admin", cfg=CFG)
check("a missing file is an error, not a crash", r.exit_code != 0
      and "DOWNLOAD-ERROR" in r.output, r.output[:100])

rec, run, stdin = mcp_http.download_argv("/etc/hostname", 10)
r = executor.run(run, tier="admin", cfg=CFG)
check("the size cap refuses a big file with a message", r.exit_code != 0
      and "limit is 10" in r.output, r.output[:100])

# ===== upload =====
print("=== upload_file: containment is the tier's, nothing is bypassed")
content = base64.b64encode(b"mcp file test\n").decode()
rec, run, stdin = mcp_http.upload_argv("/tmp/mcp-file-upload-test", content)
check("the recorded argv never carries the content",
      rec[2].startswith("<base64 content,"), rec)
check("the content rides on stdin", stdin == content)

r = executor.run(run, tier="admin", cfg=CFG, stdin=stdin)
ok = r.exit_code == 0 and open("/tmp/mcp-file-upload-test", "rb").read() == b"mcp file test\n"
check("admin uploads anywhere", ok, r.output[:100])
os.path.exists("/tmp/mcp-file-upload-test") and os.remove("/tmp/mcp-file-upload-test")

if SANDBOXED:
    rec, run, stdin = mcp_http.upload_argv("/tmp/mcp-file-upload-test", content)
    r = executor.run(run, tier="read_only", cfg=CFG, stdin=stdin)
    check("read_only uploads to its declared writable folder (/tmp): the write succeeds",
          r.exit_code == 0, r.output[:100])
    # NOTE: the tier's /tmp is a fresh ephemeral tmpfs - the file is GONE when the command ends,
    # exactly like every other write of the tier. Not a bug; the semantics of writable_paths.

    rec, run, stdin = mcp_http.upload_argv("/etc/mcp-file-upload-test", content)
    r = executor.run(run, tier="read_only", cfg=CFG, stdin=stdin)
    check("read_only CANNOT upload to /etc: the sandbox refuses, as data",
          r.exit_code != 0 and not os.path.exists("/etc/mcp-file-upload-test"),
          r.output[:100])
else:
    skip("read_only upload", "needs root and bwrap")

rec, run, stdin = mcp_http.upload_argv("/tmp/mcp-file-bad-b64", "not valid base64!!!")
r = executor.run(run, tier="admin", cfg=CFG, stdin=stdin)
check("invalid base64 content is an error", r.exit_code != 0, r.output[:100])

check("uploads are gated to user/admin: read_only is not an upload tier",
      "read_only" not in mcp_http.UPLOAD_TIERS, mcp_http.UPLOAD_TIERS)

print(f"\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)