"""One feature: the read-only docker proxy relays GETs on allowlisted paths and nothing else.

    python3 tests/test_docker_ro_proxy.py

A fake dockerd is a unix socket that records what it receives. The proxy is exercised against it:
allowed paths relay, writes are refused by the proxy and never reach the fake, streaming responses
pass through raw, and a pipelined smuggled request is dropped (issue 44's anti-smuggling rule:
exactly one request per connection, the client->server direction shut after the first request).
"""
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import docker_ro_proxy  # noqa: E402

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


# ===== fake dockerd =====
received = []          # (method, path) per request the fake actually saw


def fake_dockerd(sock_path):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    srv.listen(4)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=serve_one, args=(conn,), daemon=True).start()

    def serve_one(conn):
        try:
            data = conn.recv(65536)
            line = data.split(b"\r\n")[0].decode()
            parts = line.split()
            received.append((parts[0], parts[1]))
            # a streaming-ish answer: chunked, then close
            body = b"hello-from-fake-dockerd"
            resp = (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                    + f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n")
            conn.sendall(resp)
            time.sleep(0.05)     # give the proxy time to relay before we hang up
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=loop, daemon=True).start()
    return srv


def talk(proxy_path, raw, timeout=3):
    """Send raw bytes to the proxy, return the whole response."""
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(proxy_path)
    c.sendall(raw)
    out = b""
    try:
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            out += chunk
    except socket.timeout:
        pass
    c.close()
    return out


tmp = tempfile.mkdtemp(prefix="docker-ro-test-")
fake = os.path.join(tmp, "docker.sock")
proxyp = os.path.join(tmp, "docker-ro.sock")
fake_dockerd(fake)
proxy = docker_ro_proxy.Proxy(proxyp, target=fake)

REQ = lambda m, p: f"{m} {p} HTTP/1.1\r\nHost: docker\r\n\r\n".encode()

print("=== allowlisted GETs are relayed")
received.clear()
r = talk(proxyp, REQ("GET", "/v1.51/containers/json?all=1"))
check("GET /containers/json relays and answers", b"200" in r and b"hello-from-fake-dockerd" in r, r[:120])
check("the fake saw the allowlisted request", received == [("GET", "/v1.51/containers/json?all=1")], received)

received.clear()
r = talk(proxyp, REQ("GET", "/v1.41/containers/abc123/logs?stdout=1"))
check("GET .../logs relays (streaming endpoint)", b"200" in r and b"hello-from-fake-dockerd" in r, r[:120])
check("the version prefix is not hardcoded to one value",
      received == [("GET", "/v1.41/containers/abc123/logs?stdout=1")], received)

print("=== writes are refused by the proxy and never reach the fake")
received.clear()
r = talk(proxyp, REQ("POST", "/v1.51/containers/abc123/start"))
check("POST .../start gets 403", b"403" in r, r[:120])
check("the fake received nothing", received == [], received)

received.clear()
r = talk(proxyp, REQ("DELETE", "/v1.51/containers/abc123"))
check("DELETE .../containers gets 403", b"403" in r, r[:120])

received.clear()
r = talk(proxyp, REQ("GET", "/v1.51/containers/abc123/exec/x/json"))
check("GET on a non-allowlisted path gets 403", b"403" in r, r[:120])
check("the fake received nothing", received == [], received)

print("=== smuggling: a pipelined second request is dropped, not forwarded")
received.clear()
smuggled = REQ("GET", "/v1.51/containers/json") + REQ("POST", "/v1.51/containers/abc123/start")
r = talk(proxyp, smuggled)
check("the allowed first request still answers", b"200" in r, r[:120])
time.sleep(0.2)
check("only the GET reached the fake; the pipelined POST was dropped",
      received == [("GET", "/v1.51/containers/json")], received)

print("=== malformed input")
r = talk(proxyp, b"garbage-no-http\r\n\r\n")
check("a malformed request line gets 400", b"400" in r, r[:120])

print("=== the CLI negotiation calls pass without a version prefix")
received.clear()
r = talk(proxyp, REQ("GET", "/_ping"))
check("GET /_ping (unversioned) relays", b"200" in r, r[:120])
r = talk(proxyp, REQ("HEAD", "/_ping"))
check("HEAD /_ping relays", b"200" in r, r[:120])
r = talk(proxyp, REQ("GET", "/version"))
check("GET /version (unversioned) relays", b"200" in r, r[:120])
received.clear()
r = talk(proxyp, REQ("GET", "/containers/json"))
check("a data path still requires the version prefix", b"403" in r, r[:120])

proxy.close()

# ===== the podman relay (issue 48): same Proxy class, podman allowlist =====
print("=== podman proxy: same rules, podman paths")
pf = os.path.join(tmp, "podman-fake.sock")
fake_dockerd(pf)          # the fake only records and answers; the protocol does not matter
pproxyp = os.path.join(tmp, "podman-ro.sock")
pproxy = docker_ro_proxy.Proxy(pproxyp, target=pf,
                               allowed=docker_ro_proxy.PODMAN_ALLOWED_PATH, name="podman")

received.clear()
r = talk(pproxyp, REQ("GET", "/v5.0.0/libpod/containers/json"))
check("podman GET containers/json relays", b"200" in r and b"hello-from-fake-dockerd" in r, r[:120])
check("the fake saw it", received == [("GET", "/v5.0.0/libpod/containers/json")], received)

received.clear()
r = talk(pproxyp, REQ("GET", "/v5.0.0/libpod/containers/abc/logs?stdout=1"))
check("podman GET .../logs relays", b"200" in r, r[:120])

received.clear()
r = talk(pproxyp, REQ("POST", "/v5.0.0/libpod/containers/abc/start"))
check("podman POST start gets 403", b"403" in r, r[:120])
check("the fake received nothing", received == [], received)

received.clear()
r = talk(pproxyp, REQ("POST", "/v1.51/containers/abc/start"))
check("a DOCKER write path is refused on the podman proxy too", b"403" in r, r[:120])
check("the fake received nothing", received == [], received)
# NOTE: a docker READ path (GET /v1.51/containers/json) is NOT refused here: the podman allowlist
# makes the version prefix and libpod/ optional, so it matches. Harmless by design - the request
# only ever reaches the podman service, which 404s it. Writes are what the filter exists for.

pproxy.close()
print(f"\nSUMMARY: {passed} passed, 0 failed")
sys.exit(0)