"""MCP over Streamable HTTP, implemented by hand.

Only the four methods a tools-only server needs: initialize, notifications/initialized, tools/list,
tools/call. The spec allows a POST response to be plain application/json instead of an SSE stream,
which is what this does - that is the fiddliest part of the transport and we simply do not use it.

PROTOCOL_VERSION is echoed back from the client when it sends one, so an older or newer client keeps
working. If it sends nothing we answer with our own.
"""
import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import approval, control, db, executor, privilege

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "cockpit-mcp", "title": "Cockpit MCP", "version": "0.1.0"}

TOOLS = [{
    "name": "run_command",
    "description": (
        "Run a command on the host and return its output. Give the program and its arguments as a "
        "list; do not build a command line string. The host is managed by Cockpit."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "argv": {
                "type": "array",
                "items": {"type": "string"},
                "description": 'Program and arguments, e.g. ["journalctl", "-n", "50", "--no-pager"]',
            },
            "cwd": {"type": "string", "description": "Working directory. Defaults to /"},
        },
        "required": ["argv"],
    },
}, {
    "name": "download_file",
    "description": (
        "Read a file on the host and return it base64-encoded. Every tier may download; the "
        "sandbox decides what is readable. Files above the daemon's file limit are refused."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute path, e.g. /etc/hosts"},
        },
        "required": ["path"],
    },
}, {
    "name": "upload_file",
    "description": (
        "Write base64-encoded content to a path on the host. Containment is the tier's: "
        "read_only can write only its declared writable folders, user its own home, admin "
        "anywhere. A write the tier forbids comes back as an error; nothing is bypassed."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute path, e.g. /home/cockpit-mcp/notes.txt"},
            "content_b64": {"type": "string", "description": "The whole file, base64-encoded"},
        },
        "required": ["path", "content_b64"],
    },
}, {
    "name": "request_privilege",
    "description": (
        "Ask the human operator for a privilege this connection does not have. Use it when a "
        "command fails because of a restriction, or when you know you will need a permission "
        "you lack (creating a container, writing to a folder, seeing a container the logs "
        "mention but the sandbox hides). The request waits for the operator's decision and the "
        "reply says granted, declined (with the reason) or timeout - on timeout you may ask "
        "again later. The grant applies to the calling connection; requests from the system "
        "token apply system-wide. Kinds: writable_path (arg: path), docker_sockets, "
        "create_containers, container_read and container_write (arg: target - a container "
        "name, an id prefix or a compose project name). Always give a reason: it is what the "
        "operator decides on."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["writable_path", "docker_sockets", "create_containers",
                         "container_read", "container_write"],
                "description": "what the request is for",
            },
            "path": {"type": "string",
                     "description": "Absolute path, for writable_path, e.g. /srv/data"},
            "target": {"type": "string",
                       "description": "Container name, id prefix or compose project, for "
                                      "container_read / container_write"},
            "reason": {"type": "string",
                       "description": "Why you need it, in one sentence - shown to the operator"},
        },
        "required": ["kind"],
    },
}]


def download_argv(path, cap):
    """(recorded argv, real argv, stdin) for download_file (issue 51). The size check runs INSIDE
    the sandbox, where the tier's read permissions apply. No `--` before paths: busybox stat does
    not accept it and the model passes absolute paths anyway."""
    script = ('s=$(stat -c %s "$1" 2>/dev/null) || { echo "DOWNLOAD-ERROR: cannot read $1"; exit 1; }; '
              f'[ "$s" -le {int(cap)} ] || {{ echo "DOWNLOAD-ERROR: $1 is $s bytes, the limit is {int(cap)}"; exit 1; }}; '
              'base64 "$1"')
    return ["download_file", path], ["/bin/sh", "-c", script, "sh", path], None


# issue 51: uploads are an admin/user feature. The read_only tier's writable folders are
# ephemeral scratch (a fresh tmpfs per command): an upload there would "succeed" and vanish with
# the sandbox, which only confuses. The tier sandbox still decides the folders for the other two.
UPLOAD_TIERS = ("user", "admin")


def upload_argv(path, content):
    """(recorded argv, real argv, stdin) for upload_file (issue 51). The content rides on STDIN:
    argv cannot carry megabytes (MAX_ARG_STRLEN). The recorded argv never contains the content,
    only its length - the history must not fill up with base64."""
    return (["upload_file", path, f"<base64 content, {len(content)} chars>"],
            ["/bin/sh", "-c", 'base64 -d > "$1"', "sh", path],
            content)


class Handler(BaseHTTPRequestHandler):
    server_version = "cockpit-mcp/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"[mcp] {self.client_address[0]} {fmt % args}")

    def _send(self, code, body, ctype="application/json", extra=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _rpc(self, code, result, msg_id=None):
        """A JSON-RPC success envelope."""
        self._send(code, {"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _rpc_error(self, code_num, message, msg_id=None, http=200):
        self._send(http, {"jsonrpc": "2.0", "id": msg_id,
                          "error": {"code": code_num, "message": message}}, extra={})

    def do_GET(self):
        # We do not offer a server-to-client stream; the spec allows 405 here.
        if self.path.rstrip("/") in ("/mcp", ""):
            self._send(405, {"jsonrpc": "2.0", "error": {"code": -32000,
                       "message": "this server does not offer an SSE stream"}},
                       ctype="application/json")
        else:
            self._send(404, {"error": "not found"})

    def do_DELETE(self):
        # session termination: we keep no sessions, so just acknowledge
        self._send(200, b"", ctype="text/plain")

    def _identity(self):
        """Who is calling, and what they are allowed to do.

        Returns (tier, mode, connection_name, conn) - conn is the connection ROW (issue 52: its
        container lists reach the sandbox) or None for the system token and the no-token default.
        The token is never logged and never stored: only its hash is.
        """
        cfg = self.server.ctx["cfg"]
        raw = self.headers.get("Authorization") or ""
        token = raw[7:].strip() if raw.lower().startswith("bearer ") else ""
        if not token:
            token = self.headers.get("X-MCP-Token") or ""

        # The system token (issue 24) comes first: it is the one the page shows, and it grants
        # whatever tier/mode the page's settings bar currently holds.
        sys_tok = db.get_setting(self.server.ctx["con"], "system_token")
        if sys_tok and token == sys_tok:
            return cfg["default_tier"], cfg["default_mode"], "system", None

        conn = db.lookup_token(self.server.ctx["con"], token)
        if conn is not None:
            return conn["tier"], conn["mode"], conn["name"], conn

        if not cfg.get("require_token"):
            return cfg["default_tier"], cfg["default_mode"], "default", None
        return None

    def do_POST(self):
        if self.path.rstrip("/") not in ("/mcp", ""):
            self._send(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            req = json.loads(body or b"{}")
        except Exception as e:
            self._rpc_error(-32700, f"parse error: {e}", http=400)
            return

        # a batch is legal JSON-RPC but no MCP client we care about sends one
        if isinstance(req, list):
            self._rpc_error(-32600, "batch requests are not supported")
            return

        # issue 41: any other non-object or a missing/non-string method used to reach
        # method.startswith(...) and kill the handler thread. Garbage is answered, not survived.
        if not isinstance(req, dict) or not isinstance(req.get("method"), str):
            self._rpc_error(-32600, "invalid request: no method", http=400)
            return

        method = req.get("method")
        msg_id = req.get("id")
        params = req.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            version = params.get("protocolVersion") or PROTOCOL_VERSION
            self._rpc(200, {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": "Runs commands on the host managed by Cockpit.",
            }, msg_id)
            return

        if method.startswith("notifications/"):
            # a notification has no id and must not be answered
            self._send(202, b"", ctype="text/plain")
            return

        if method == "ping":
            self._rpc(200, {}, msg_id)
            return

        if method == "tools/list":
            self._rpc(200, {"tools": TOOLS}, msg_id)
            return

        if method == "tools/call":
            self._handle_call(params, msg_id)
            return

        self._rpc_error(-32601, f"method not found: {method}", msg_id)

    def _handle_call(self, params, msg_id):
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "request_privilege":
            # issue 67: no history row, no sandbox - it parks on the privilege queue until the
            # page decides, and the outcome is a tool result like every other tool's
            self._handle_privilege(args, msg_id)
            return
        if name not in ("run_command", "download_file", "upload_file"):
            self._rpc_error(-32602, f"unknown tool: {name}", msg_id)
            return

        ctx = self.server.ctx
        cwd = None

        # Per tool: rec_argv (what the page and the history show), run_argv (what actually runs),
        # stdin (issue 51: an upload carries megabytes on stdin, argv cannot).
        if name == "run_command":
            cwd = args.get("cwd")
            rec_argv = run_argv = args.get("argv")
            stdin = None
        elif name == "download_file":
            path = args.get("path")
            if not isinstance(path, str) or not path:
                self._rpc_error(-32602, "download_file needs a non-empty 'path'", msg_id)
                return
            rec_argv, run_argv, stdin = download_argv(path, ctx["cfg"]["file_max_bytes"])
        else:  # upload_file
            path = args.get("path")
            content = args.get("content_b64")
            if not isinstance(path, str) or not path:
                self._rpc_error(-32602, "upload_file needs a non-empty 'path'", msg_id)
                return
            if not isinstance(content, str) or not content:
                self._rpc_error(-32602, "upload_file needs a non-empty 'content_b64'", msg_id)
                return
            cap = ctx["cfg"]["file_max_bytes"]
            if len(content) > cap * 4 // 3 + 100:
                # errors are data: refuse before the sandbox even starts
                self._rpc(200, {"content": [{"type": "text", "text": json.dumps(
                    {"path": path, "error": f"content is larger than the {cap} byte limit"})}],
                    "isError": True}, msg_id)
                return
            rec_argv, run_argv, stdin = upload_argv(path, content)

        # Identify first: an unauthorised call must not be recorded as if it were authorised, and
        # the row has to carry the caller's real tier and mode, not the default.
        ident = self._identity()
        if ident is None:
            print(f"[mcp] refused a call from {self.client_address[0]}: no valid token")
            self._rpc_error(-32001, "unauthorised: no valid token", msg_id, http=401)
            return
        tier, mode, conn_name, conn_row = ident

        # issue 51: the read_only gate lives here, after identity, not in the sandbox: its
        # writable folders are ephemeral, so an upload there cannot mean what it looks like.
        if name == "upload_file" and tier not in UPLOAD_TIERS:
            self._rpc(200, {"content": [{"type": "text", "text": json.dumps(
                {"path": args.get("path"), "error":
                 f"upload_file is an admin/user feature; tier '{tier}' has no persistent folder "
                 "to upload into"})}],
                "isError": True}, msg_id)
            return

        row_id = db.record(ctx["con"], rec_argv, cwd, tier, mode, connection=conn_name)
        if row_id < 0:
            self._rpc_error(-32603, "cannot record the call in the history", msg_id)
            return

        # In approval mode nothing runs until the page answers. A rejection is a tool RESULT, not a
        # protocol error, so the model sees the operator's reason instead of a broken call.
        decision, reason = approval.decide(ctx, row_id, rec_argv, cwd, tier, mode)
        if decision in (approval.REJECTED, approval.TIMEOUT):
            what = ("the operator did not approve this command" if decision == approval.REJECTED
                    else "not approved: nobody answered in time")
            text = f"{what}. Reason given: {reason}" if reason else what
            db.finish(ctx["con"], row_id, 77, text, 0, ctx["cfg"]["max_output_bytes"],
                      approval=decision, reason=reason)
            # issue 39: the row is final — tell the page so the Result chip is not stale.
            control.broadcast({"event": "done", "id": row_id})
            self._rpc(200, {"content": [{"type": "text", "text": json.dumps(
                {"call_id": row_id, "decision": decision, "output": text}, ensure_ascii=False)}],
                "isError": True}, msg_id)
            return

        res = executor.run(run_argv, cwd=cwd, timeout=ctx["cfg"]["command_timeout_sec"],
                           tier=tier, cfg=ctx["cfg"], uid=ctx["cfg"].get("user_uid"), stdin=stdin,
                           conn=conn_row)
        db.finish(ctx["con"], row_id, res.exit_code, res.output, res.duration_ms,
                  ctx["cfg"]["max_output_bytes"], approval=decision)
        # issue 39: the command has run; push the finished row to the page instead of waiting for
        # a manual reload. "resolved" fired at decision time, BEFORE this ran.
        control.broadcast({"event": "done", "id": row_id})

        if name == "download_file":
            # the script printed the file as base64 on success; anything else is the error text
            if res.exit_code == 0:
                payload = {"path": path, "size": len(base64.b64decode(res.output)),
                           "content_b64": res.output, "call_id": row_id, "tier": tier}
            else:
                payload = {"path": path, "error": res.output, "call_id": row_id, "tier": tier}
        elif name == "upload_file":
            if res.exit_code == 0:
                msg = f"wrote {len(base64.b64decode(content))} bytes to {path}"
            else:
                msg = res.output
            payload = {"path": path, "exit_code": res.exit_code, "message": msg,
                       "call_id": row_id, "tier": tier}
        else:
            payload = {
                "exit_code": res.exit_code,
                "duration_ms": res.duration_ms,
                "output": res.output,
                "call_id": row_id,
                "tier": tier,
            }
        # isError is part of the tool result contract: a failed command is a result, not a protocol
        # error, so the model sees the message instead of the call blowing up.
        self._rpc(200, {"content": [{"type": "text",
                                     "text": json.dumps(payload, ensure_ascii=False)}],
                        "isError": res.exit_code != 0}, msg_id)


    def _handle_privilege(self, args, msg_id):
        """request_privilege (issue 67). Identity first, like every other call: an unauthorised
        caller gets nothing parked. The outcome (granted/declined/timeout) is a tool RESULT, so
        the model reacts to it instead of seeing a broken call."""
        ctx = self.server.ctx
        ident = self._identity()
        if ident is None:
            print(f"[mcp] refused a privilege request from {self.client_address[0]}: "
                  f"no valid token")
            self._rpc_error(-32001, "unauthorised: no valid token", msg_id, http=401)
            return
        tier, mode, conn_name, conn_row = ident
        kind = args.get("kind")
        path = args.get("path")
        target = args.get("target")
        reason = args.get("reason")
        reason = reason.strip() if isinstance(reason, str) and reason.strip() else None
        row_id, status, note = privilege.request(ctx, tier, conn_name, conn_row,
                                                 kind, path, target, reason)
        payload = {"status": status, "note": note, "kind": kind}
        if row_id > 0:
            payload["request_id"] = row_id
        if status == "granted":
            payload["message"] = note or "the operator granted the privilege"
        self._rpc(200, {"content": [{"type": "text",
                                     "text": json.dumps(payload, ensure_ascii=False)}],
                        "isError": status != "granted"}, msg_id)


def serve(cfg, con):
    """Start the HTTP server. Returns the server object (call serve_forever on it)."""
    httpd = ThreadingHTTPServer((cfg["http_bind"], cfg["http_port"]), Handler)
    httpd.ctx = {"cfg": cfg, "con": con}
    print(f"[mcp] listening on http://{cfg['http_bind']}:{cfg['http_port']}/mcp")
    return httpd
