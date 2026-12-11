"""One feature: the dedicated sandbox account name resolves to a uid (issue 47).

    python3 tests/test_user_name.py

Three paths through config.load(): an existing user_name becomes the uid, an unknown name falls
back to the legacy user_uid with a warning, and an empty name keeps the legacy value untouched.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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


def make_ini(user_name, user_uid="1234", user_home="/home/cockpit-mcp"):
    """A minimal config.ini carrying the three keys under test."""
    fd, path = tempfile.mkstemp(suffix=".ini")
    with os.fdopen(fd, "w") as f:
        f.write(f"""
[daemon]
http_bind = 127.0.0.1
http_port = 8765
socket_path = /tmp/x.sock
db_path = /tmp/x.db
log_path = /tmp/x.log

[limits]
command_timeout_sec = 30
max_output_bytes = 65536
approval_timeout_sec = 120

[tiers]
default_tier = read_only
default_mode = approval
writable_paths = /tmp

[sandbox]
bwrap_path = bwrap
drop_caps = true
unshare_net = false
user_name = {user_name}
user_uid = {user_uid}
user_home = {user_home}

[auth]
require_token = true
""")
    return path


# root exists everywhere: its name must resolve to uid 0 (and gid 0: the recipe must use the
# account's real primary group, not the uid number - issue 47 follow-up 3)
p = make_ini("root", user_uid="1234")
cfg = config.load(p)
check("an existing user_name resolves to its uid", cfg and cfg["user_uid"] == 0,
      cfg and cfg["user_uid"])
check("the account's real gid is resolved too", cfg and cfg.get("user_gid") == 0,
      cfg and cfg.get("user_gid"))
os.unlink(p)

# an unknown name must not kill the daemon: warn and keep the legacy uid, no gid resolution
p = make_ini("nosuch-sandbox-user-xyz", user_uid="4321")
cfg = config.load(p)
check("an unknown user_name falls back to user_uid", cfg and cfg["user_uid"] == 4321,
      cfg and cfg["user_uid"])
check("no gid is resolved for an unknown name", cfg and "user_gid" not in cfg, cfg)
os.unlink(p)

# empty user_name: the legacy path, uid untouched
p = make_ini("", user_uid="4321")
cfg = config.load(p)
check("an empty user_name keeps the legacy uid", cfg and cfg["user_uid"] == 4321,
      cfg and cfg["user_uid"])
os.unlink(p)

# and the shipped default must name the account the installer creates
default = config.load(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "config-DEFAULT.ini"))
check("config-DEFAULT.ini ships user_name = cockpit-mcp",
      default and default.get("user_name") == "cockpit-mcp", default and default.get("user_name"))
check("config-DEFAULT.ini home is the dedicated home, not /home",
      default and default.get("user_home") == "/home/cockpit-mcp",
      default and default.get("user_home"))

print(f"\nSUMMARY: {passed} passed, 0 failed")
sys.exit(0)