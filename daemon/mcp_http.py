"""MCP over Streamable HTTP, implemented by hand.

Only the four methods a tools-only server needs: initialize, notifications/initialized, tools/list,
tools/call. The spec allows a POST response to be plain application/json instead of an SSE stream,
which is what this does - that is the fiddliest part of the transport and we simply do not use it.

PROTOCOL_VERSION is echoed back from the client when it sends one, so an older or newer client keeps
working. If it sends nothing we answer with our own.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import approval, control, db, executor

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
}]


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

        Returns (tier, mode, connection_name) or None when a token is required but missing/unknown.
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
            return cfg["default_tier"], cfg["default_mode"], "system"

        conn = db.lookup_token(self.server.ctx["con"], token)
        if conn is not None:
            return conn["tier"], conn["mode"], conn["name"]

        if not cfg.get("require_token"):
            return cfg["default_tier"], cfg["default_mode"], "default"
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
        if name != "run_command":
            self._rpc_error(-32602, f"unknown tool: {name}", msg_id)
            return

        argv = args.get("argv")
        cwd = args.get("cwd")
        ctx = self.server.ctx

        # Identify first: an unauthorised call must not be recorded as if it were authorised, and
        # the row has to carry the caller's real tier and mode, not the default.
        ident = self._identity()
        if ident is None:
            print(f"[mcp] refused a call from {self.client_address[0]}: no valid token")
            self._rpc_error(-32001, "unauthorised: no valid token", msg_id, http=401)
            return
        tier, mode, conn_name = ident

        row_id = db.record(ctx["con"], argv, cwd, tier, mode, connection=conn_name)
        if row_id < 0:
            self._rpc_error(-32603, "cannot record the call in the history", msg_id)
            return

        # In approval mode nothing runs until the page answers. A rejection is a tool RESULT, not a
        # protocol error, so the model sees the operator's reason instead of a broken call.
        decision, reason = approval.decide(ctx, row_id, argv, cwd, tier, mode)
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

        res = executor.run(argv, cwd=cwd, timeout=ctx["cfg"]["command_timeout_sec"],
                           tier=tier, cfg=ctx["cfg"], uid=ctx["cfg"].get("user_uid"))
        db.finish(ctx["con"], row_id, res.exit_code, res.output, res.duration_ms,
                  ctx["cfg"]["max_output_bytes"], approval=decision)
        # issue 39: the command has run; push the finished row to the page instead of waiting for
        # a manual reload. "resolved" fired at decision time, BEFORE this ran.
        control.broadcast({"event": "done", "id": row_id})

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


def serve(cfg, con):
    """Start the HTTP server. Returns the server object (call serve_forever on it)."""
    httpd = ThreadingHTTPServer((cfg["http_bind"], cfg["http_port"]), Handler)
    httpd.ctx = {"cfg": cfg, "con": con}
    print(f"[mcp] listening on http://{cfg['http_bind']}:{cfg['http_port']}/mcp")
    return httpd
