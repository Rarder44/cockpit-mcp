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
received_raw = []      # the whole first recv() per request: headers + whatever body came with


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
            received_raw.append(data)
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

# ===== the write body (issue 52 follow-up): create-on lets POST through, and the body MUST
# reach the daemon - a headers-only relay made dockerd wait forever (measured: docker run
# hung until the 30s timeout). These run against a FILTERED proxy: can_create on and off.
print("=== a write's declared body is forwarded to the daemon")
import json as _json

fake_w = os.path.join(tmp, "docker-w.sock")
proxyp_w = os.path.join(tmp, "docker-ro-w.sock")
fake_dockerd(fake_w)
filt_on = docker_ro_proxy.ContainerFilter("docker", fake_w, [], [], True,
                                          docker_ro_proxy.ALLOWED_PATH)
proxy_w = docker_ro_proxy.Proxy(proxyp_w, target=fake_w, filt=filt_on)

create_body = _json.dumps({"Image": "alpine", "Cmd": ["sleep", "300"]}).encode()
create_req = (b"POST /v1.51/containers/create?name=probe HTTP/1.1\r\nHost: docker\r\n"
              b"Content-Type: application/json\r\n"
              b"Content-Length: " + str(len(create_body)).encode() + b"\r\n\r\n" + create_body)
received.clear(); received_raw.clear()
r = talk(proxyp_w, create_req)
check("the create request answers", b"200" in r, r[:120])
check("the fake saw the create POST", received == [("POST", "/v1.51/containers/create?name=probe")], received)
check("the JSON body reached the daemon intact", create_body in received_raw[-1], received_raw[-1][-80:])

# smuggling with a body: only the DECLARED bytes go through, the pipelined tail stays unread.
# Issue 64 moved this off /containers/create: a create body is now INSPECTED (unparseable =
# refused, never forwarded), so the smuggling probe uses the other POST path - images/create,
# which authorize passes and the bind filter does not touch.
body2 = b"abcde"
smuggle_req = (b"POST /v1.51/images/create?tag=probe HTTP/1.1\r\nHost: docker\r\n"
               b"Content-Length: 5\r\n\r\n" + body2 + b"GET /v1.51/smuggled HTTP/1.1\r\n\r\n")
received.clear(); received_raw.clear()
r = talk(proxyp_w, smuggle_req)
check("the declared 5-byte body reached the daemon", received_raw[-1].endswith(body2), received_raw[-1][-40:])
check("the pipelined tail beyond Content-Length was NOT forwarded",
      b"smuggled" not in received_raw[-1], received_raw[-1])

# a bodyless write (pull) still relays headers-only - the start path needs the container map,
# which this generic fake cannot answer (it would fail closed, correctly)
received.clear(); received_raw.clear()
r = talk(proxyp_w, REQ("POST", "/v1.51/images/create?tag=latest"))
check("a bodyless POST relays", b"200" in r, r[:120])
check("a bodyless POST forwards headers only", b"\r\n\r\n" == received_raw[-1][-4:], received_raw[-1][-10:])
proxy_w.close()

print("=== create-off: the body never reaches the daemon")
filt_off = docker_ro_proxy.ContainerFilter("docker", fake_w, [], [], False,
                                           docker_ro_proxy.ALLOWED_PATH)
proxyp_off = os.path.join(tmp, "docker-ro-off.sock")
proxy_off = docker_ro_proxy.Proxy(proxyp_off, target=fake_w, filt=filt_off)
received.clear(); received_raw.clear()
r = talk(proxyp_off, create_req)
check("create-off refuses with 403", b"403" in r, r[:120])
check("create-off: the fake received nothing", received == [], received)
proxy_off.close()

# ===== image inspect follows the create/pull checkbox (issue 56): compose asks this FIRST =====
print("=== image inspect (GET /images/<name>/json) follows the create/pull checkbox")
fake_i = os.path.join(tmp, "docker-i.sock")
fake_dockerd(fake_i)

filt_i_on = docker_ro_proxy.ContainerFilter("docker", fake_i, [], [], True,
                                            docker_ro_proxy.ALLOWED_PATH)
proxyp_i_on = os.path.join(tmp, "docker-ro-i-on.sock")
proxy_i_on = docker_ro_proxy.Proxy(proxyp_i_on, target=fake_i, filt=filt_i_on)
received.clear()
r = talk(proxyp_i_on, REQ("GET", "/v1.51/images/alpine/json?manifests=1"))
check("create-on: image inspect passes", b"200" in r and b"hello-from-fake-dockerd" in r, r[:120])
check("create-on: the fake saw the inspect", received == [("GET", "/v1.51/images/alpine/json?manifests=1")], received)
received.clear()
r = talk(proxyp_i_on, REQ("GET", "/v1.51/images/json"))
check("create-on: the image LIST still passes", b"200" in r, r[:120])
# issue 78: the CLI sends image names UNENCODED - the slashes are part of the path. The old
# slash-free name rule 403'd every multi-segment name; compose died at its very first call.
received.clear()
r = talk(proxyp_i_on, REQ("GET", "/v1.57/images/ghcr.io/caozhiyuan/copilot-api:latest/json?manifests=1"))
check("issue 78: unencoded multi-segment name passes (create on)", b"200" in r, r[:120])
check("issue 78: the fake saw the exact CLI path, query string included",
      received == [("GET", "/v1.57/images/ghcr.io/caozhiyuan/copilot-api:latest/json?manifests=1")], received)
received.clear()
r = talk(proxyp_i_on, REQ("GET", "/v1.57/images/ghcr.io%2Fcaozhiyuan%2Fcopilot-api%3Alatest/json"))
check("issue 78: the encoded form still passes", b"200" in r, r[:120])
proxy_i_on.close()

filt_i_off = docker_ro_proxy.ContainerFilter("docker", fake_i, [], [], False,
                                             docker_ro_proxy.ALLOWED_PATH)
proxyp_i_off = os.path.join(tmp, "docker-ro-i-off.sock")
proxy_i_off = docker_ro_proxy.Proxy(proxyp_i_off, target=fake_i, filt=filt_i_off)
received.clear()
r = talk(proxyp_i_off, REQ("GET", "/v1.51/images/alpine/json"))
check("create-off: image inspect is refused 403", b"403" in r, r[:120])
check("create-off: the fake received nothing for the inspect", received == [], received)
received.clear()
r = talk(proxyp_i_off, REQ("GET", "/v1.57/images/ghcr.io/caozhiyuan/copilot-api:latest/json"))
check("issue 78: the unencoded name is refused 403 with create off too", b"403" in r, r[:120])
check("issue 78: create-off fake saw nothing for the unencoded inspect", received == [], received)
received.clear()
r = talk(proxyp_i_off, REQ("GET", "/v1.51/images/json"))
check("create-off: the image LIST stays unconditional (passes)",
      b"200" in r and received == [("GET", "/v1.51/images/json")], (r[:80], received))
proxy_i_off.close()

# issue 78: podman's inspect carries the libpod/ prefix (the sibling regexes already treat it as
# optional); the same slash rule now covers it.
filt_i_p = docker_ro_proxy.ContainerFilter("podman", fake_i, [], [], True,
                                           docker_ro_proxy.PODMAN_ALLOWED_PATH)
proxyp_i_p = os.path.join(tmp, "docker-ro-i-podman.sock")
proxy_i_p = docker_ro_proxy.Proxy(proxyp_i_p, target=fake_i, filt=filt_i_p)
received.clear()
r = talk(proxyp_i_p, REQ("GET", "/v5.0.0/libpod/images/library/nginx:latest/json"))
check("issue 78: podman libpod image inspect passes (create on)",
      b"200" in r and received == [("GET", "/v5.0.0/libpod/images/library/nginx:latest/json")],
      (r[:80], received))
proxy_i_p.close()

# ===== network inspect scrubbing (issue 57): a network answer must not leak hidden containers =====
print("=== network inspect (GET /networks/<id>) is scrubbed of hidden containers")
hid = "a" * 64          # a full fake hidden id
vis = "b" * 64          # a full fake visible id
net_cfg = _json.dumps({"Name": "pc_default", "Containers": {
    hid: {"Name": "/hidden-one", "IPv4Address": "10.0.0.2/16"},
    vis: {"Name": "/web", "IPv4Address": "10.0.0.3/16"}}}).encode()
filt_net = docker_ro_proxy.ContainerFilter("docker", fake_i, [], [], True,
                                           docker_ro_proxy.ALLOWED_PATH, hidden=[hid])
scrubbed = filt_net.scrub_network(net_cfg)
check("the hidden container is stripped from the Containers map",
      scrubbed is not None and hid.encode() not in scrubbed and b"hidden-one" not in scrubbed,
      scrubbed)
check("the visible container stays", scrubbed is not None and vis.encode() in scrubbed
      and b"/web" in scrubbed, scrubbed)
filt_net_plain = docker_ro_proxy.ContainerFilter("docker", fake_i, [], [], True,
                                                 docker_ro_proxy.ALLOWED_PATH)
check("no hidden set = passthrough unchanged", filt_net_plain.scrub_network(net_cfg) == net_cfg)
check("a hidden set + a non-JSON body fails closed (None)",
      filt_net.scrub_network(b"not json") is None)
r404 = filt_net.scrub_network(_json.dumps({"message": "network not found"}).encode())
check("a 404-style body (no Containers) passes through unscrubbed",
      r404 is not None and b"network not found" in r404, r404)

# end-to-end: the path is allowed (reaches the fake), not a 403; and fail-closed with a hidden set
fake_n = os.path.join(tmp, "docker-n.sock")
fake_dockerd(fake_n)
filt_net_e2e = docker_ro_proxy.ContainerFilter("docker", fake_n, [], [], True,
                                               docker_ro_proxy.ALLOWED_PATH)
proxyp_net = os.path.join(tmp, "docker-ro-net.sock")
proxy_net = docker_ro_proxy.Proxy(proxyp_net, target=fake_n, filt=filt_net_e2e)
received.clear()
r = talk(proxyp_net, REQ("GET", "/v1.51/networks/pc_default"))
check("the network inspect path is allowed and reaches the fake",
      received == [("GET", "/v1.51/networks/pc_default")], received)
check("with no hidden set the answer passes through (200)", b"200" in r, r[:120])
proxy_net.close()

filt_net_hid = docker_ro_proxy.ContainerFilter("docker", fake_n, [], [], True,
                                               docker_ro_proxy.ALLOWED_PATH, hidden=["a" * 64])
proxyp_net2 = os.path.join(tmp, "docker-ro-net2.sock")
proxy_net2 = docker_ro_proxy.Proxy(proxyp_net2, target=fake_n, filt=filt_net_hid)
received.clear()
r = talk(proxyp_net2, REQ("GET", "/v1.51/networks/pc_default"))
check("with a hidden set, a non-JSON network answer fails closed (502, no leak)",
      b"502" in r and b"hello-from-fake-dockerd" not in r, r[:120])
proxy_net2.close()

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