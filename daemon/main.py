"""Entry point: read the config, open the history, start the MCP endpoint.

    python3 -m daemon.main            # uses config.ini
    python3 -m daemon.main path.ini   # uses another file
"""
import os
import sys

from . import config, control, db, mcp_http


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else None
    print("[main] stage 1/4 config")
    cfg = config.load(path)
    if cfg is None:
        print("[main] SUMMARY: failed (bad config)", file=sys.stderr)
        return 1

    print("[main] stage 2/4 history database")
    con = db.connect(cfg["db_path"])
    if con is None:
        print(f"[main] SUMMARY: failed (cannot open {cfg['db_path']})", file=sys.stderr)
        return 1
    print(f"[main]   {cfg['db_path']}")

    print("[main] stage 3/4 control socket")
    ctl = None
    try:
        ctl = control.serve({"cfg": cfg, "con": con}, cfg["socket_path"])
    except OSError as e:
        print(f"[main] cannot bind {cfg['socket_path']}: {e}", file=sys.stderr)
        print("[main] SUMMARY: failed (cannot bind control socket)", file=sys.stderr)
        return 1

    print("[main] stage 4/4 mcp endpoint")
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
        con.close()
    print("[main] SUMMARY: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
