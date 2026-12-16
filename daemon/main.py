"""Entry point: read the config, open the history, start the MCP endpoint.

    python3 -m daemon.main            # uses config.ini
    python3 -m daemon.main path.ini   # uses another file
"""
import configparser
import json
import os
import secrets
import sys
from datetime import datetime

from . import config


# ===== Log file (issue 20) =====

class _Tee:
    """print() to the original stream AND the log file. The terminal keeps working, the page
    reads the file. A write to the file that fails is swallowed: the log is a convenience.
    Issue 40: every line in the FILE gets an ISO timestamp at its start - the log is the only
    record of when things happened (the journal sees nothing: stdout is replaced by this tee).
    The terminal stream stays raw."""

    def __init__(self, stream, f):
        self.stream = stream
        self.f = f
        self._at_line = True   # the next write starts a line: it gets the timestamp first

    def write(self, s):
        self.stream.write(s)
        try:
            if not s:
                return
            if self._at_line:
                self.f.write(datetime.now().astimezone().isoformat(timespec="seconds") + " ")
                self._at_line = False
            self.f.write(s)
            # print() may split a line across writes ("text" then "\n"): the flag flips only
            # after the newline, so a line gets exactly one timestamp however it is written.
            if s.endswith("\n"):
                self._at_line = True
            self.f.flush()
        except Exception:
            pass

    def flush(self):
        self.stream.flush()


def open_log(path):
    """Open the log file for appending and return it, or None if it cannot be written (a warning,
    not a failure: the daemon must run even when the log directory does not)."""
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        f = open(path, "a")
        # The Cockpit page reads it as the logged-in user; the log holds command history that the
        # page already shows, so world-readable is not a new exposure.
        os.chmod(path, 0o644)
        return f
    except OSError as e:
        print(f"[main] cannot open log file {path}: {e} - continuing without the log",
              file=sys.stderr)
        return None


def pre_log_path(path):
    """[daemon] log_path with a bare parse, BEFORE the real config load (issue 70): the tee must
    be up before config.load() can fail, or a bad config.ini prints its reason to stderr only -
    the journal - and the page, which reads the log file, stays silent exactly when it matters.
    Fallback: the documented default, the same value config.load() would settle on."""
    try:
        cp = configparser.ConfigParser()
        cp.read(path or config.CONFIG)
        return cp.get("daemon", "log_path", fallback="/var/log/cockpit-mcp.log").strip() \
            or "/var/log/cockpit-mcp.log"
    except Exception:
        return "/var/log/cockpit-mcp.log"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else None

    # issue 70: the tee goes up FIRST, from a bare parse of log_path. A config.ini that fails
    # validation used to print its reason to stderr only (the journal): the log file the page
    # reads never saw a word of it. If the file cannot be opened at all, the daemon runs as
    # before - warning on stderr, without the log.
    logf = open_log(pre_log_path(path))
    if logf is not None:
        sys.stdout = _Tee(sys.stdout, logf)
        sys.stderr = _Tee(sys.stderr, logf)

    # issue 73: the runtime modules are imported HERE, after the tee is up. One of them (the
    # chain reaching privilege/approval) was missing from a release zip, and the daemon died
    # with an ImportError at import time - before any output existed, so the page's log stayed
    # silent. Imported after the tee, even that traceback lands in the log file. config stays
    # at module top: pre_log_path needs it, and config.py has been in every zip since phase 1.
    from . import control, db, docker_ro_proxy, mcp_http

    print("[main] stage 1/5 config")
    cfg = config.load(path)
    if cfg is None:
        print("[main] SUMMARY: failed (bad config)", file=sys.stderr)
        return 1

    print("[main] stage 2/5 log file")
    # no reopen: the tee above already writes this very file (pre_log_path and config.load
    # settle on the same path); reopening would nest the tees and double-write every line.
    print(f"[main]   {cfg['log_path']}")

    print("[main] stage 3/5 history database")
    con = db.connect(cfg["db_path"])
    if con is None:
        print(f"[main] SUMMARY: failed (cannot open {cfg['db_path']})", file=sys.stderr)
        return 1
    print(f"[main]   {cfg['db_path']}")

    # settings (issue 24): the page's tier/mode dropdowns and the Bearer token persist here and
    # win over the config defaults, so what the operator set on the page survives a restart.
    t = db.get_setting(con, "default_tier")
    if t in config.TIERS:
        cfg["default_tier"] = t
    m = db.get_setting(con, "default_mode")
    if m in config.MODES:
        cfg["default_mode"] = m
    e = db.get_setting(con, "expose_container_sockets")
    if e in ("true", "false"):
        cfg["expose_container_sockets"] = (e == "true")
    # issue 60: the writable-path exceptions persist here too and win over the config.ini
    # default. Corrupt JSON must not stop the daemon: the config list stays, like container_policy.
    try:
        wp = json.loads(db.get_setting(con, "writable_paths") or "null")
        if isinstance(wp, list):
            cfg["writable_paths"] = wp
    except Exception:
        pass
    if not db.get_setting(con, "system_token"):
        db.set_setting(con, "system_token", secrets.token_urlsafe(24))
        print("[main]   no system token yet: generated one (the page shows it)")

    print("[main] stage 4/5 control socket")
    ctl = None
    try:
        ctl = control.serve({"cfg": cfg, "con": con}, cfg["socket_path"])
    except OSError as e:
        print(f"[main] cannot bind {cfg['socket_path']}: {e}", file=sys.stderr)
        print("[main] SUMMARY: failed (cannot bind control socket)", file=sys.stderr)
        return 1

    # issue 44: the read-only docker relay. Not fatal: if it cannot start, the sandbox masks the
    # real socket instead (fail-closed, see sandbox.py).
    dro = None
    try:
        dro = docker_ro_proxy.serve(cfg)
    except OSError as e:
        print(f"[main] docker-ro proxy not started ({e}); the checkbox will mask instead",
              file=sys.stderr)

    # issue 48: the same for podman's service socket. serve_podman returns None when there is no
    # socket to target: the sandbox fail-closes to the mask. Restart the daemon after installing
    # podman, or the listener will not appear until then.
    pmo = None
    try:
        pmo = docker_ro_proxy.serve_podman(cfg)
    except OSError as e:
        print(f"[main] podman-ro proxy not started ({e}); the sandbox will mask",
              file=sys.stderr)

    # issue 52 UI: the system container policy (the page's Docker section) shapes the shared
    # proxies. Load what the operator saved; every set_container_policy re-applies it.
    try:
        docker_ro_proxy.apply_policy(json.loads(db.get_setting(con, "container_policy") or "{}"),
                                     cfg.get("writable_paths"))
    except Exception:
        pass   # a corrupt policy must not stop the daemon: the proxies keep their defaults

    print("[main] stage 5/5 mcp endpoint")
    try:
        httpd = mcp_http.serve(cfg, con)
    except OSError as e:
        # port busy, no permission: report it and stop, do not raise into the service manager.
        # Clean the control socket up first, or a second instance that failed to start leaves a
        # stale socket behind that the page would dial and get "connection refused" from.
        print(f"[main] cannot bind {cfg['http_bind']}:{cfg['http_port']}: {e}", file=sys.stderr)
        print("[main] SUMMARY: failed (cannot bind)", file=sys.stderr)
        if ctl is not None:
            ctl.close()
            try:
                os.unlink(cfg["socket_path"])
            except OSError:
                pass
        con.close()
        return 1

    print(f"[main] tier={cfg['default_tier']} mode={cfg['default_mode']} "
          f"writable={','.join(cfg['writable_paths'])}")
    print("[main] SUMMARY: running (stop with ctrl-c)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("[main] interrupted, shutting down")
    finally:
        httpd.server_close()
        if ctl is not None:
            ctl.close()
            try:
                os.unlink(cfg["socket_path"])
            except OSError:
                pass  # already gone
        if dro is not None:
            dro.close()
        if pmo is not None:
            pmo.close()
        con.close()
    if logf is not None:
        logf.close()
    print("[main] SUMMARY: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
