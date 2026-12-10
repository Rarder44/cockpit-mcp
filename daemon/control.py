"""Unix socket API for the Cockpit page.

The page connects with a cockpit `stream` channel to this socket (the same mechanism cockpit-podman
uses for podman.socket) and speaks one JSON object per line: a request in, a response out.

    {"cmd": "status"}                       what the daemon is configured to do
    {"cmd": "recent", "limit": 50}          newest calls
    {"cmd": "get", "id": 12}                one call, including its output
    {"cmd": "search", "pattern": "journal"} calls whose argv contains the pattern

NOTE: approve/reject commands belong to phase 3, when the approval queue exists. This file only
reads history today, so the page can be built against it before the gate is real.
"""
import json
import os
import socket
import sys
import threading

from . import db


def handle_line(line, ctx):
    """Turn one request line into a response line. Never raises."""
    try:
        req = json.loads(line)
    except Exception as e:
        return json.dumps({"ok": False, "error": f"bad json: {e}"})

    cmd = req.get("cmd")
    try:
        if cmd == "status":
            cfg = ctx["cfg"]
            return json.dumps({"ok": True, "tier": cfg["default_tier"], "mode": cfg["default_mode"],
                               "writable_paths": cfg["writable_paths"], "tools": ["run_command"]})
        if cmd == "recent":
            rows = db.recent(ctx["con"], int(req.get("limit", 50)))
            return json.dumps({"ok": True, "calls": [_slim(r) for r in rows]})
        if cmd == "get":
            row = db.get(ctx["con"], int(req.get("id", 0)))
            return json.dumps({"ok": True, "call": _slim(row, full=True) if row else None})
        if cmd == "search":
            rows = db.search(ctx["con"], str(req.get("pattern", "")), int(req.get("limit", 50)))
            return json.dumps({"ok": True, "calls": [_slim(r) for r in rows]})
    except Exception as e:
        return json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"})

    return json.dumps({"ok": False, "error": f"unknown cmd: {cmd}"})


def _slim(row, full=False):
    """A call as the page wants it. Without full=True the output is dropped: the page lists first
    and fetches the body only when a row is opened, which keeps this channel small (cockpit #12580)."""
    out = {k: row[k] for k in ("id", "created_at", "connection", "tier", "mode", "approval",
                               "reason", "exit_code", "duration_ms", "output_bytes", "truncated")}
    out["argv"] = json.loads(row["argv"]) if row["argv"] else []
    if full:
        out["output"] = row["output"]
        out["cwd"] = row["cwd"]
    return out


def _client(conn, ctx):
    buf = b""
    try:
        with conn:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                buf += data
                while b"\n" in buf:  # one request per line; a partial line waits for more
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        reply = handle_line(line.decode("utf-8", "replace"), ctx)
                        conn.sendall((reply + "\n").encode())
    except Exception as e:
        print(f"[control] client error: {type(e).__name__}: {e}", file=sys.stderr)


def serve(ctx, path):
    """Start listening on the unix socket. Returns the listener so main can close it."""
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    if os.path.exists(path):
        os.unlink(path)  # a stale socket from a killed daemon would otherwise refuse to bind

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(8)
    print(f"[control] listening on {path}")

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return  # serve_forever ended and closed the listener
            threading.Thread(target=_client, args=(conn, ctx), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv
