"""Unix socket API for the Cockpit page.

The page connects with a cockpit `stream` channel to this socket (the same mechanism cockpit-podman
uses for podman.socket) and speaks one JSON object per line: a request in, a response out.

    {"cmd": "status"}                       what the daemon is configured to do
    {"cmd": "recent", "limit": 50}          newest calls
    {"cmd": "get", "id": 12}                one call, including its output
    {"cmd": "delete", "id": 12}             remove one call from the history
    {"cmd": "search", "pattern": "journal"} calls whose argv contains the pattern
    {"cmd": "pending"}                     calls waiting for a human
    {"cmd": "approve", "id": 12}            run it
    {"cmd": "reject", "id": 12, "reason": "why"}   refuse it, with an optional reason
    {"cmd": "watch"}                       then receive one JSON line per event, unprompted
    {"cmd": "connections"}                 registered MCP clients (never their tokens)
    {"cmd": "settings"}                    the system tier/mode (issue 24)
    {"cmd": "set_settings", "tier": "...", "mode": "..."}   change and persist them
    {"cmd": "token"} / {"cmd": "regenerate_token"}          the one Bearer token, or a new one
    {"cmd": "add_connection", "name": "...", "tier": "...", "mode": "...",
     "read_list": "web,db", "write_list": "web", "can_create": false}
    {"cmd": "update_connection", "id": 3, "read_list": "...", "write_list": "...", "can_create": true}
    {"cmd": "revoke_connection", "id": 3}
    {"cmd": "container_list"}                      what the daemons run, for the Docker section
    {"cmd": "container_policy"} / {"cmd": "set_container_policy", "policy": {...}}
                                                   the system-wide per-container policy
    {"cmd": "priv_requests"}                       privilege requests waiting for the operator
    {"cmd": "priv_decide", "id": 4, "decision": "approved"|"declined", "reason": "..."}

`watch` exists so the page does not poll: the daemon pushes "pending", "resolved" (decision made)
and "done" (the row is final, carries its exit code) events as they happen. cockpit issue #12580
warns that a chatty stream channel can get stuck, so events carry ids and the page fetches any
body it needs with "get".
"""
import json
import os
import socket
import sys
import threading

import secrets

from . import approval, db, docker_ro_proxy, privilege

db_TIERS = ("read_only", "user", "admin")
db_MODES = ("auto", "approval")

# Page connections subscribed to events. One lock, a set of sockets; that is all the scale needs.
_WATCH_LOCK = threading.Lock()
_WATCHERS = set()
_CTX = {}


def handle_line(line, ctx, conn=None):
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
        if cmd == "delete":
            return json.dumps({"ok": db.delete(ctx["con"], int(req.get("id", 0)))})

        if cmd == "search":
            rows = db.search(ctx["con"], str(req.get("pattern", "")), int(req.get("limit", 50)))
            return json.dumps({"ok": True, "calls": [_slim(r) for r in rows]})

        if cmd == "pending":
            out = []
            for row_id, parked_at in approval.QUEUE.pending():
                row = db.get(ctx["con"], row_id)
                if row:
                    row["parked_at"] = parked_at
                    out.append(_slim(row))
            # "kind" tells the page this is the connect-time queue fetch, not a history answer
            # (issue 36): same calls shape as "recent".
            return json.dumps({"ok": True, "kind": "pending", "calls": out})

        if cmd in ("approve", "reject"):
            row_id = int(req.get("id", 0))
            decision = approval.APPROVED if cmd == "approve" else approval.REJECTED
            reason = (req.get("reason") or "").strip() or None
            if cmd == "reject" and reason is None:
                reason = "the operator did not approve this command"
            # resolve() reports whether anybody was still waiting; a stale approval is not an error
            # the page must act on, so the answer just says what happened.
            waited = approval.QUEUE.resolve(row_id, decision, reason)
            broadcast({"event": "resolved", "id": row_id, "decision": decision, "reason": reason})
            return json.dumps({"ok": True, "id": row_id, "decision": decision, "was_waiting": waited})

        if cmd == "connections":
            return json.dumps({"ok": True, "connections": db.connections(ctx["con"])})

        # ===== system settings (issue 24): tier/mode for the whole daemon, one Bearer token =====
        if cmd == "settings":
            # mcp_url (issue 25): the address the page shows next to the token so it can be
            # pasted into the LLM client. 0.0.0.0 is swapped for the page's own hostname by the
            # page: the daemon cannot know the address the browser reached Cockpit on.
            bind = ctx["cfg"]["http_bind"]
            url = f"http://{bind}:{ctx['cfg']['http_port']}/mcp"
            return json.dumps({"ok": True, "kind": "settings",
                               "tier": ctx["cfg"]["default_tier"],
                               "mode": ctx["cfg"]["default_mode"],
                               "expose_container_sockets": bool(ctx["cfg"].get("expose_container_sockets")),
                               # issue 60: the operator's writable-path exceptions, so the gear
                               # window opens with them already in the textarea.
                               "writable_paths": ctx["cfg"].get("writable_paths", []),
                               "mcp_url": url})
        if cmd == "set_settings":
            tier = req.get("tier") or ctx["cfg"]["default_tier"]
            mode = req.get("mode") or ctx["cfg"]["default_mode"]
            if tier not in db_TIERS or mode not in db_MODES:
                return json.dumps({"ok": False, "error": f"tier must be {db_TIERS}, mode {db_MODES}"})
            ctx["cfg"]["default_tier"] = tier
            ctx["cfg"]["default_mode"] = mode
            db.set_setting(ctx["con"], "default_tier", tier)
            db.set_setting(ctx["con"], "default_mode", mode)
            # container sockets (issue 27): optional in the request, so a tier/mode-only change leaves it
            expose = req.get("expose_container_sockets")
            if expose is not None:
                expose = bool(expose)
                ctx["cfg"]["expose_container_sockets"] = expose
                db.set_setting(ctx["con"], "expose_container_sockets", "true" if expose else "false")
            # issue 60: the writable-path exceptions, optional like the others. One path per line on
            # the page arrives as a list of strings; strip and drop empties here. No denylist: "/"
            # is accepted as it comes (operator decision - "leave it like that"). Non-existent paths
            # are skipped later by sandbox.py's isdir guard, silently, as asked.
            paths = req.get("writable_paths")
            if paths is not None:
                if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                    return json.dumps({"ok": False, "error": "writable_paths must be a list of strings"})
                paths = [p.strip() for p in paths if p.strip()]
                ctx["cfg"]["writable_paths"] = paths
                db.set_setting(ctx["con"], "writable_paths", json.dumps(paths))
                # issue 64: the writable paths double as the create-time bind allowlist - rebuild
                # the shared filters with the new list, and drop the per-connection proxies (they
                # carry their own copy of the allowlist) so the next run gets fresh ones
                try:
                    pol = json.loads(db.get_setting(ctx["con"], "container_policy") or "{}")
                except Exception:
                    pol = {}
                docker_ro_proxy.apply_policy(pol, paths)
                docker_ro_proxy.close_all_connections()
            return json.dumps({"ok": True, "kind": "settings", "tier": tier, "mode": mode,
                               "expose_container_sockets": bool(ctx["cfg"].get("expose_container_sockets")),
                               "writable_paths": ctx["cfg"].get("writable_paths", [])})
        if cmd in ("token", "regenerate_token"):
            # plaintext on purpose: the page shows it again so the operator can copy it.
            tok = db.get_setting(ctx["con"], "system_token")
            if cmd == "regenerate_token" or not tok:
                tok = secrets.token_urlsafe(24)
                db.set_setting(ctx["con"], "system_token", tok)
            return json.dumps({"ok": True, "kind": "token", "token": tok})

        if cmd == "add_connection":
            name = (req.get("name") or "").strip()
            tier = req.get("tier") or ctx["cfg"]["default_tier"]
            mode = req.get("mode") or ctx["cfg"]["default_mode"]
            if not name:
                return json.dumps({"ok": False, "error": "a name is required"})
            if tier not in db_TIERS or mode not in db_MODES:
                return json.dumps({"ok": False, "error": f"tier must be {db_TIERS}, mode {db_MODES}"})
            # generate the token here, on the host: it never travels over the socket and is never
            # stored, only shown once so the operator can paste it into their MCP client.
            token = secrets.token_urlsafe(24)
            # issue 52: the container permissions are optional at creation; empty = no filter
            read_list = (req.get("read_list") or "").strip() or None
            write_list = (req.get("write_list") or "").strip() or None
            can_create = bool(req.get("can_create"))
            if db.add_connection(ctx["con"], name, token, tier, mode,
                                 read_list=read_list, write_list=write_list,
                                 can_create=can_create) is None:
                return json.dumps({"ok": False, "error": "cannot register that name (already taken?)"})
            return json.dumps({"ok": True, "name": name, "tier": tier, "mode": mode,
                               "token": token, "note": "shown once, never stored"})

        if cmd == "update_connection":
            # issue 52: change the container permissions of one registration. The cached
            # per-connection proxies are dropped so the next command is served by proxies built
            # from the new lists.
            conn_id = int(req.get("id", 0))
            read_list = (req.get("read_list") or "").strip() or None
            write_list = (req.get("write_list") or "").strip() or None
            can_create = bool(req.get("can_create"))
            ok = db.update_connection(ctx["con"], conn_id, read_list, write_list, can_create)
            if ok:
                docker_ro_proxy.close_for_connection(conn_id)
            return json.dumps({"ok": ok})

        if cmd == "revoke_connection":
            ok = db.revoke_connection(ctx["con"], int(req.get("id", 0)))
            return json.dumps({"ok": ok})

        # ===== the system container policy (issue 52 UI): the page's Docker section =====
        if cmd == "container_list":
            # what the daemons run right now, for the per-container dropdowns
            return json.dumps({"ok": True, "kind": "container_list",
                               "containers": docker_ro_proxy.list_containers()})
        if cmd == "container_policy":
            try:
                pol = json.loads(db.get_setting(ctx["con"], "container_policy") or "{}")
            except Exception:
                pol = {}
            return json.dumps({"ok": True, "kind": "container_policy", "policy": pol})
        if cmd == "set_container_policy":
            pol = req.get("policy") or {}
            decisions = {str(k): v for k, v in (pol.get("decisions") or {}).items()
                         if v in ("hidden", "read", "rw")}
            clean = {"create": bool(pol.get("create")), "decisions": decisions}
            db.set_setting(ctx["con"], "container_policy", json.dumps(clean))
            # the shared proxies pick the policy up immediately; per-connection proxies keep
            # their own filters (issue 52 lists) and are untouched
            docker_ro_proxy.apply_policy(clean, ctx["cfg"].get("writable_paths"))
            return json.dumps({"ok": True, "kind": "container_policy", "policy": clean})

        # ===== privilege requests (issue 67): the model asks the operator for a permission.
        # Separate from the command approvals above on purpose - different ids, different table,
        # different events - so the two decision zones can never be confused.
        if cmd == "priv_requests":
            rows = db.priv_pending(ctx["con"])
            return json.dumps({"ok": True, "kind": "priv_requests",
                               "requests": [_priv_slim(r) for r in rows]})
        if cmd == "priv_decide":
            row_id = int(req.get("id", 0))
            decision = req.get("decision")
            if decision not in ("approved", "declined"):
                return json.dumps({"ok": False, "error": "decision must be approved or declined"})
            row = db.get_priv_request(ctx["con"], row_id)
            if row is None or row["status"] != "pending":
                # stale: timed out, or decided already. Not an error the page must act on.
                return json.dumps({"ok": False, "error": f"no pending privilege request {row_id}"})
            reason = (req.get("reason") or "").strip()
            # the grant is applied HERE, before the parked thread is woken: when the model reads
            # its outcome the privilege is already in effect
            note = privilege.apply_grant(ctx, row) if decision == "approved" \
                else (reason or "declined by the operator")
            db.set_priv_decision(ctx["con"], row_id, decision, note)
            privilege.QUEUE.resolve(row_id)
            broadcast({"event": "priv_resolved", "id": row_id, "decision": decision, "note": note})
            print(f"[privilege] request {row_id} {decision} by the operator: {note}")
            return json.dumps({"ok": True, "id": row_id, "decision": decision, "note": note})

        if cmd == "watch":
            if conn is None:
                return json.dumps({"ok": False, "error": "watch needs a connection"})
            with _WATCH_LOCK:
                _WATCHERS.add(conn)
            return None  # no response: this connection stays open and receives events
    except Exception as e:
        return json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"})

    return json.dumps({"ok": False, "error": f"unknown cmd: {cmd}"})


def broadcast(obj):
    """Send an event to every watching page connection. A dead one is dropped, not raised on."""
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
    with _WATCH_LOCK:
        watchers = list(_WATCHERS)
    dead = []
    for w in watchers:
        try:
            w.sendall(line)
        except Exception:
            dead.append(w)
    if dead:
        with _WATCH_LOCK:
            for w in dead:
                _WATCHERS.discard(w)
                try:
                    w.close()
                except Exception:
                    pass  # already gone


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


def _priv_slim(row):
    """A privilege request as the page wants it: they are small, everything goes. "scope" is the
    grant's reach - a named connection's row, or the whole system for the system token."""
    out = {k: row[k] for k in ("id", "created_at", "connection", "conn_id", "tier", "kind",
                               "target", "reason", "status")}
    out["scope"] = "connection" if row["conn_id"] else "system"
    return out


def _client(conn, ctx):
    buf = b""
    watching = False
    try:
        with conn:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                buf += data
                while b"\n" in buf:  # one request per line; a partial line waits for more
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    reply = handle_line(line.decode("utf-8", "replace"), ctx, conn)
                    if reply is None:
                        watching = True  # "watch": stay open, events come from broadcast()
                        continue
                    conn.sendall((reply + "\n").encode())
    except Exception as e:
        print(f"[control] client error: {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        if watching:
            with _WATCH_LOCK:
                _WATCHERS.discard(conn)


def serve(ctx, path):
    """Start listening on the unix socket. Returns the listener so main can close it."""
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    if os.path.exists(path):
        # A socket file left behind by a killed daemon is safe to remove. A socket that ANSWERS is
        # not: unlinking it would let a second daemon steal the path from the first and leave the
        # running one deaf. So ask first.
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1)
        try:
            probe.connect(path)
            probe.close()
            raise OSError(f"another cockpit-mcp daemon is already listening on {path}")
        except (ConnectionRefusedError, socket.timeout, OSError) as e:
            if isinstance(e, OSError) and "already listening" in str(e):
                raise
            os.unlink(path)  # stale, nothing is behind it

    global _CTX
    _CTX = ctx

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    # NOTE: the socket would inherit the daemon's umask (022 -> rwxr-xr-x), and connecting to a
    # unix socket needs WRITE permission on it, so a non-root connecting process gets EACCES -
    # the page shows that as "[Errno 13] Permission denied". cockpit-podman solves the same
    # problem with SocketMode=0666 on podman.socket; we create the socket ourselves, so the
    # equivalent is a chmod here. Trade-off: any local user may connect and approve/reject -
    # access to the machine is the trust boundary, the same one the Cockpit page itself lives by.
    os.chmod(path, 0o666)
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
