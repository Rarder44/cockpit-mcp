"""Read-only relay: the sandbox's /run/docker.sock leads here, not to the real daemon.

Issue 44. The container-socket checkbox used to expose the real socket: full control over every
container. On a production host the model should be able to LOOK (ps, images, logs, inspect,
events) but not CHANGE anything. This is a tiny unix-socket proxy that forwards only allowlisted
requests to the real /run/docker.sock and answers everything else with 403 itself.

Containment is structural, like the rest of the project: the sandbox never sees the real socket
path, only this one. The filter is small because the API is: method + path, nothing to classify.

The smuggling question (the only way such a filter gets bypassed) is answered by design: exactly
ONE request per connection. The request is read up to the blank line and those exact bytes go to
the real daemon; the proxy never reads from the client again, so pipelined bytes that arrive with
or after the request are never forwarded. Responses stream back raw, so logs/events/stats
work. The docker CLI reconnects per operation, so Connection: close costs nothing.
"""
import os
import re
import socket
import sys
import threading

# The real daemon's socket - same constant the sandbox masks with /dev/null when the checkbox is off.
TARGET_SOCK = "/run/docker.sock"
SUFFIX = "docker-ro.sock"          # next to the daemon's control socket (socket_path dirname)

# GET/HEAD only, and the path must match. /v1.x is prefixed by every real client. archive is a
# read of the container filesystem: host root can read the overlay dirs anyway, so no gain.
ALLOWED_PATH = re.compile(
    r"^/v1(?:\.\d+)?/(?:_ping|ping|version|info|events|images/json|networks|volumes|system/df"
    r"|containers/json|containers/[^/]+/(?:json|logs|stats|top|archive))(?:\?.*)?$")
ALLOWED_METHODS = ("GET", "HEAD")

MAX_REQUEST_BYTES = 8192           # a request line + headers; GETs carry no body


class Proxy:
    def __init__(self, path, target=TARGET_SOCK):
        self.path = path
        self.target = target
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            os.unlink(path)        # a stale socket from a crashed daemon would block the bind
        except OSError:
            pass
        self._srv.bind(path)
        os.chmod(path, 0o666)      # the user tier (uid 1000) must reach it too
        self._srv.listen(16)
        self._stop = False
        self._t = threading.Thread(target=self._accept_loop, daemon=True)
        self._t.start()

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass  # already gone

    def _accept_loop(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return             # closed
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            self._handle_inner(conn)
        except OSError:
            pass                   # client vanished mid-request: expected, nothing to do
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _handle_inner(self, conn):
        # ===== read exactly one request =====
        buf = b""
        while b"\r\n\r\n" not in buf:
            if len(buf) > MAX_REQUEST_BYTES:
                conn.sendall(_reply(400, "request too large"))
                return
            chunk = conn.recv(4096)
            if not chunk:
                return             # client hung up before sending anything
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        lines = head.decode("utf-8", "replace").split("\r\n")
        parts = lines[0].split()
        if len(parts) != 3:
            conn.sendall(_reply(400, "malformed request line"))
            return
        method, path = parts[0].upper(), parts[1]

        # ===== the filter =====
        if method not in ALLOWED_METHODS or not ALLOWED_PATH.match(path.split("?", 1)[0]):
            print(f"[docker-ro] refused {method} {path}", file=sys.stderr)
            conn.sendall(_reply(403, "read-only proxy: method/path not allowed"))
            return

        # ===== forward, then never read from the client again =====
        # Connection: close is rewritten in, so the real daemon does not keep the connection.
        # Only the bytes parsed up to the blank line are forwarded; anything pipelined after it
        # (the smuggling attempt) stays unread in the socket buffer and is never relayed.
        out = _rewrite_connection_close(lines) + b"\r\n\r\n"
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            up.connect(self.target)
        except OSError as e:
            print(f"[docker-ro] cannot reach {self.target}: {e}", file=sys.stderr)
            conn.sendall(_reply(502, "docker daemon not reachable"))
            return
        up.sendall(out)

        # ===== stream the response back raw =====
        while True:
            chunk = up.recv(65536)
            if not chunk:
                break
            conn.sendall(chunk)
        up.close()


def _reply(code, text):
    body = text.encode()
    return (f"HTTP/1.1 {code} {'OK' if code == 200 else 'Error'}\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body


def _rewrite_connection_close(lines):
    kept = [ln for ln in lines if not ln.lower().startswith("connection:")]
    return "\r\n".join(kept + ["Connection: close"]).encode()


def serve(cfg):
    """Start the proxy next to the control socket. Returns the Proxy, or raises OSError."""
    p = Proxy(sock_path(cfg))
    print(f"[docker-ro] listening on {p.path} -> {TARGET_SOCK}")
    return p


def sock_path(cfg):
    """Where the proxy socket lives: next to the daemon's control socket. sandbox.py uses this too,
    so the two can never disagree about the name."""
    return os.path.join(os.path.dirname(cfg["socket_path"]), SUFFIX)