"""One feature: a config.ini written BEFORE the [sandbox] section existed still loads (issue 72):
load() claims to tolerate it, but the final None loop used to reject the intentional
user_uid/user_home Nones of the else branch - silently.

    python3 tests/test_config_no_sandbox.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from daemon import config  # noqa: E402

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


tmp = os.path.join(ROOT, ".tmp_test_config_no_sandbox")
os.makedirs(tmp, exist_ok=True)

# strip the [sandbox] section from the shipped defaults: the era the else branch exists for
text = open(os.path.join(ROOT, "config-DEFAULT.ini")).read()
no_sb = re.sub(r"\n\[sandbox\]\n(?:(?!^\[).|\n)*", "\n", text, flags=re.M)
check("the defaults really carry a [sandbox] section to strip", "[sandbox]" in text)
check("the strip removed it", "[sandbox]" not in no_sb)
p = os.path.join(tmp, "no_sandbox.ini")
open(p, "w").write(no_sb)

cfg = config.load(p)
check("a config.ini without [sandbox] loads", cfg is not None)
if cfg is not None:
    check("the sandbox fallbacks are filled", cfg.get("bwrap_path") == "bwrap"
          and cfg.get("drop_caps") is True and cfg.get("unshare_net") is False, cfg)
    check("user_name is empty, the uid stays None (issue 47 resolves it from the name)",
          cfg.get("user_name") == "" and cfg.get("user_uid") is None
          and cfg.get("user_home") is None, cfg)

# control: a genuine cast failure must STILL return None (get() prints the reason itself)
bad = re.sub(r"^http_port\s*=.*$", "http_port = abc", no_sb, flags=re.M)
p2 = os.path.join(tmp, "bad_port.ini")
open(p2, "w").write(bad)
check("a cast failure still fails the load", config.load(p2) is None)

import shutil  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)

print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)