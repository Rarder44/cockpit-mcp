"""Read config.ini. One assert per key, with a message that says what to do about it."""
import configparser
import os
import sys

DEFAULTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config-DEFAULT.ini")
CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.ini")

TIERS = ("read_only", "user", "admin")
MODES = ("auto", "approval")


def load(path=None):
    """Return a dict of settings, or None if the config is unusable (the reason is logged)."""
    path = path or CONFIG
    cp = configparser.ConfigParser()
    if not os.path.exists(path):
        print(f"[config] {path} does not exist. Copy config-DEFAULT.ini to config.ini and edit it.",
              file=sys.stderr)
        return None
    try:
        cp.read(path)
    except Exception as e:
        print(f"[config] cannot parse {path}: {e}", file=sys.stderr)
        return None

    def get(section, key, cast, allowed=None):
        # one assert per key: a missing or bad value must say which key and what is acceptable
        assert cp.has_option(section, key), \
            f"[config] {path} is missing [{section}] {key}. Copy it from config-DEFAULT.ini."
        raw = cp.get(section, key).strip()
        assert raw != "", f"[config] [{section}] {key} is empty. Set it in {path}."
        try:
            val = cast(raw)
        except Exception:
            print(f"[config] [{section}] {key} = {raw!r} is not a valid {cast.__name__}.", file=sys.stderr)
            return None
        if allowed is not None:
            assert val in allowed, \
                f"[config] [{section}] {key} = {val!r} must be one of {allowed}."
        return val

    cfg = {}
    cfg["http_bind"] = get("daemon", "http_bind", str)
    cfg["http_port"] = get("daemon", "http_port", int)
    cfg["socket_path"] = get("daemon", "socket_path", str)
    cfg["db_path"] = get("daemon", "db_path", str)
    # log_path is new (issue 20), so an older config.ini keeps working: default, not assert.
    cfg["log_path"] = get("daemon", "log_path", str) if cp.has_option("daemon", "log_path") \
        else "/var/log/cockpit-mcp.log"
    cfg["command_timeout_sec"] = get("limits", "command_timeout_sec", int)
    cfg["max_output_bytes"] = get("limits", "max_output_bytes", int)
    cfg["approval_timeout_sec"] = get("limits", "approval_timeout_sec", int)
    # file_max_bytes is new (issue 51), so an older config.ini keeps working: default, not assert.
    cfg["file_max_bytes"] = get("limits", "file_max_bytes", int) \
        if cp.has_option("limits", "file_max_bytes") else 5242880
    cfg["default_tier"] = get("tiers", "default_tier", str, TIERS)
    cfg["default_mode"] = get("tiers", "default_mode", str, MODES)
    cfg["writable_paths"] = get("tiers", "writable_paths", str).split(",")

    # the sandbox section is new in phase 2, so tolerate a config.ini written before it existed
    if cp.has_section("sandbox"):
        cfg["bwrap_path"] = get("sandbox", "bwrap_path", str)
        cfg["drop_caps"] = get("sandbox", "drop_caps", lambda v: v.lower() in ("true", "1", "yes"))
        cfg["unshare_net"] = get("sandbox", "unshare_net", lambda v: v.lower() in ("true", "1", "yes"))
        cfg["user_uid"] = get("sandbox", "user_uid", int)
        cfg["user_home"] = get("sandbox", "user_home", str)
        # user_name is new (issue 47), so an older config.ini keeps working: empty string, not a
        # missing key, and the legacy user_uid stays the fallback.
        cfg["user_name"] = cp.get("sandbox", "user_name", fallback="").strip()
    else:
        cfg["bwrap_path"] = "bwrap"
        cfg["drop_caps"] = True
        cfg["unshare_net"] = False
        cfg["user_uid"] = None
        cfg["user_home"] = None
        cfg["user_name"] = ""

    # auth is new in phase 5; an older config.ini keeps working with the safe default
    if cp.has_section("auth"):
        cfg["require_token"] = get("auth", "require_token",
                                   lambda v: v.lower() in ("true", "1", "yes"))
    else:
        cfg["require_token"] = False

    # container sockets (issue 27): a page toggle, persisted in the DB like tier/mode. Default off
    # (the sockets are hidden), which is the safe state; the page can enable them knowingly.
    cfg["expose_container_sockets"] = False

    # issue 47: resolve the dedicated sandbox account name to a uid. An empty or unknown name
    # keeps the legacy user_uid value, so an old config.ini behaves exactly as before.
    if cfg.get("user_name"):
        import pwd
        try:
            pw = pwd.getpwnam(cfg["user_name"])
            cfg["user_uid"] = pw.pw_uid
            # the account's real primary group, NOT the uid number used as a group: measured on
            # the live host, uid 997's group 997 is crontab while the account's own group is 986.
            cfg["user_gid"] = pw.pw_gid
        except KeyError:
            print(f"[config] user_name {cfg['user_name']!r} does not exist on this host; "
                  f"falling back to user_uid={cfg.get('user_uid')}", file=sys.stderr)

    # the loop propagates a get() cast failure (get() already printed the reason). The exemption:
    # user_uid/user_home are INTENTIONALLY None when there is no [sandbox] section - the else
    # branch above fills them so a config.ini written before [sandbox] existed keeps working
    # (issue 47 resolves the uid from user_name instead; sandbox.py treats None as no account).
    for k, v in cfg.items():
        if v is None and k not in ("user_uid", "user_home"):
            return None
    assert cfg["http_port"] > 0 and cfg["http_port"] < 65536, \
        f"[config] http_port = {cfg['http_port']} is not a port number."
    return cfg


if __name__ == "__main__":
    # quick check without starting anything: python3 daemon/config.py
    cfg = load(sys.argv[1] if len(sys.argv) > 1 else None)
    if cfg:
        for k in sorted(cfg):
            print(f"  {k} = {cfg[k]}")
        print("[config] SUMMARY: config is usable")
    else:
        print("[config] SUMMARY: config is NOT usable")
