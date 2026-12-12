"""Read-only relays: the sandbox's container sockets lead here, not to the real daemons.

Issue 44 (Docker) and issue 48 (Podman). The container-socket checkbox used to expose the real
sockets: full control over every container. On a production host the model should be able to
LOOK (ps, images, logs, inspect, events) but not CHANGE anything. These are tiny unix-socket
proxies that forward only allowlisted requests to the real daemon and answer everything else
with 403 themselves. Both APIs are HTTP over a unix socket, so one Proxy class serves both;
what differs is the target, the allowlist and the listener path.

Containment is structural, like the rest of the project: the sandbox never sees the real socket
path, only the proxy's. The filter is small because the API is: method + path, nothing to
classify. Podman's networking backend (netavark) is NOT proxied - its socket speaks a private
protocol, not HTTP - the sandbox masks it per entry instead (issue 48).

The smuggling question (the only way such a filter gets bypassed) is answered by design: exactly
ONE request per connection. The request is read up to the blank line and those exact bytes go to
the real daemon; the proxy never reads from the client again, so pipelined bytes that arrive with
or after the request are never forwarded. Responses stream back raw, so logs/events/stats
work. The CLIs reconnect per operation, so Connection: close costs nothing.
"""
import os
import re
import socket
import sys
import threading

# The real daemons' sockets - same constants the sandbox masks with /dev/null when hidden.
TARGET_SOCK = "/run/docker.sock"
PODMAN_SOCK = "/run/podman/podman.sock"   # podman system service; may not exist at all
SUFFIX = "docker-ro.sock"          # next to the daemon's control socket (socket_path dirname)
PODMAN_SUFFIX = "podman-ro.sock"

# GET/HEAD only, and the path must match. /v1.x is prefixed by every real client. archive is a
# read of the container filesystem: host root can read the overlay dirs anyway, so no gain.
ALLOWED_PATH = re.compile(
    r"^/v1(?:\.\d+)?/(?:_ping|ping|version|info|events|images/json|networks|volumes|system/df"
    r"|containers/json|containers/[^/]+/(?:json|logs|stats|top|archive))(?:\?.*)?$")
# podman's service API (issue 48): version prefix optional, libpod/ optional. Same rule: reads
# only; start/stop/exec/build/pull are POST and never make it through.
PODMAN_ALLOWED_PATH = re.compile(
    r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?(?:_ping|ping|version|info|events|system/diskusage"
    r"|containers/json|containers/[^/]+/(?:json|inspect|logs|stats|top)"
    r"|images/json|pods/json|pods/[^/]+/(?:json|inspect)|networks)(?:\?.*)?$")
ALLOWED_METHODS = ("GET", "HEAD")

MAX_REQUEST_BYTES = 8192           # a request line + headers; GETs carry no body


class Proxy:
    def __init__(self, path, target=TARGET_SOCK, allowed=ALLOWED_PATH, name="docker"):
        self.path = path
        self.target = target
        self.allowed = allowed
        self.name = name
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
        if method not in ALLOWED_METHODS or not self.allowed.match(path.split("?", 1)[0]):
            print(f"[{self.name}-ro] refused {method} {path}", file=sys.stderr)
            conn.sendall(_reply(403, f"read-only proxy: method/path not allowed"))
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
            print(f"[{self.name}-ro] cannot reach {self.target}: {e}", file=sys.stderr)
            conn.sendall(_reply(502, "daemon not reachable"))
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
    """Start the docker proxy next to the control socket. Returns the Proxy, or raises OSError."""
    p = Proxy(sock_path(cfg), TARGET_SOCK)
    print(f"[docker-ro] listening on {p.path} -> {TARGET_SOCK}")
    return p


def serve_podman(cfg):
    """Start the podman proxy (issue 48), or None when there is no service socket to target:
    the sandbox then fail-closes to the mask. Restart the daemon after installing podman, or
    the listener will not appear until then."""
    if not os.path.exists(PODMAN_SOCK):
        print("[podman-ro] no podman service socket; not started (the sandbox will mask)")
        return None
    p = Proxy(podman_sock_path(cfg), PODMAN_SOCK, allowed=PODMAN_ALLOWED_PATH, name="podman")
    print(f"[podman-ro] listening on {p.path} -> {PODMAN_SOCK}")
    return p


def sock_path(cfg):
    """Where the docker proxy socket lives: next to the daemon's control socket. sandbox.py uses
    this too, so the two can never disagree about the name."""
    return os.path.join(os.path.dirname(cfg["socket_path"]), SUFFIX)


def podman_sock_path(cfg):
    return os.path.join(os.path.dirname(cfg["socket_path"]), PODMAN_SUFFIX)