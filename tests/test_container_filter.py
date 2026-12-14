"""One feature: the per-connection container filter (issue 52) hides and gates containers.

    python3 tests/test_container_filter.py

Same fake-dockerd idea as test_docker_ro_proxy.py, but the fake answers containers/json with a
real-looking container list (two containers, two compose projects), /exec with an exec id and
/containers/create with a container id, so the rewrite and the bookkeeping can be checked:
read filter hides the rest in the list and 404s it on scoped paths, events passes through,
write list gates lifecycle ops and exec (with exec-id tracking), create flag gates run/pull.
Issue 64 adds the create-time bind filter: a create whose body bind-mounts a host path outside
the writable paths (or asks for privileged/cap-add/devices/host namespaces/...) is refused with
403 and never forwarded; named volumes and bind-free creates pass.
"""
import json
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


# ===== fake dockerd that knows the container API =====
received = []          # (method, path) per request the fake actually saw
LIST_MODE = "json"     # "json" or "garbage": what containers/json answers

WEB_ID = "aaaa1111" + "0" * 56
DB_ID = "bbbb2222" + "0" * 56
CONTAINERS = [
    {"Id": WEB_ID, "Names": ["/web-app"], "Labels": {"com.docker.compose.project": "stack"}},
    {"Id": DB_ID, "Names": ["/db-main"], "Labels": {"com.docker.compose.project": "other"}},
]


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
            parts = data.split(b"\r\n")[0].decode().split()
            method, path = parts[0], parts[1]
            received.append((method, path))
            bare = path.split("?", 1)[0]
            if bare == "/version":
                # the negotiation endpoint: a fixed old API version is refused by newer daemons
                body = b'{"Version":"28.0","min_api_version":"1.40"}'
            elif bare.endswith("/containers/json"):
                body = (json.dumps(CONTAINERS).encode() if LIST_MODE == "json"
                        else b"this-is-not-json")
            elif bare.endswith("/exec"):
                body = b'{"Warnings":null,"Id":"exec777"}'
            elif bare.endswith("/containers/create"):
                body = b'{"Warnings":[],"Id":"newcontainer99"}'
            else:
                body = b"hello-from-fake-dockerd"
            resp = (f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n").encode() + body
            conn.sendall(resp)
            time.sleep(0.05)     # give the proxy time to relay before we hang up
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=loop, daemon=True).start()
    return srv


def talk(proxy_path, raw, timeout=3):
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


def body_of(resp):
    return resp.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in resp else b""


def filtered_proxy(tmp, tag, read="", write="", can_create=0, bind_roots=None):
    """A Proxy whose target is the fake and whose filter is built like sock_for() builds it."""
    filt = docker_ro_proxy.ContainerFilter("docker", fake_sock, read, write, can_create,
                                           docker_ro_proxy.ALLOWED_PATH, bind_roots=bind_roots)
    p = docker_ro_proxy.Proxy(os.path.join(tmp, f"docker-ro-{tag}.sock"), target=fake_sock,
                              name=f"docker-{tag}", filt=filt)
    return p, filt


tmp = tempfile.mkdtemp(prefix="filter-test-")
fake_sock = os.path.join(tmp, "docker.sock")
fake_dockerd(fake_sock)
REQ = lambda m, p: f"{m} {p} HTTP/1.1\r\nHost: docker\r\n\r\n".encode()
REQ_BODY = lambda m, p, obj: (f"{m} {p} HTTP/1.1\r\nHost: docker\r\n"
                              f"Content-Type: application/json\r\n"
                              f"Content-Length: {len(json.dumps(obj))}\r\n\r\n").encode() + json.dumps(obj).encode()

# ===== the read filter =====
print("=== read filter: the list only shows the listed containers")
rp, rfilter = filtered_proxy(tmp, "read", read="web-app")
received.clear()
r = talk(rp.path, REQ("GET", "/v1.51/containers/json?all=1"))
items = json.loads(body_of(r))
check("containers/json keeps only the listed one",
      [i["Id"] for i in items] == [WEB_ID], body_of(r)[:200])

received.clear()
r = talk(rp.path, REQ("GET", f"/v1.41/containers/{DB_ID}/logs?stdout=1"))
check("logs of a non-listed container: 404, looks like it does not exist",
      b"404" in r and b"No such container" in body_of(r), r[:200])

r = talk(rp.path, REQ("GET", "/v1.41/containers/db-main/logs?stdout=1"))
check("same by NAME: 404", b"404" in r and b"No such container" in body_of(r), r[:200])

r = talk(rp.path, REQ("GET", f"/v1.41/containers/{WEB_ID[:12]}/stats?stream=0"))
check("logs/stats/inspect of a listed container relay (short id)", b"200" in r, r[:120])

received.clear()
r = talk(rp.path, REQ("GET", "/v1.51/events?filters="))
check("events passes through unfiltered (operator's choice)", b"200" in r and received, r[:120])

r = talk(rp.path, REQ("GET", "/v1.51/images/json"))
check("images/json is not container-scoped: passes through", b"200" in r, r[:120])
rp.close()

# ===== read by compose group =====
print("=== a compose project entry covers all its containers")
gp, gfilter = filtered_proxy(tmp, "group", read="stack")
r = talk(gp.path, REQ("GET", "/v1.51/containers/json?all=1"))
items = json.loads(body_of(r))
check("the project keeps its member, hides the other project",
      [i["Id"] for i in items] == [WEB_ID], body_of(r)[:200])
r = talk(gp.path, REQ("GET", f"/v1.41/containers/{DB_ID}/json"))
check("a container of another project: 404", b"404" in r, r[:120])
gp.close()

# ===== the write filter =====
print("=== write filter: lifecycle ops only on the listed containers")
wp, wfilter = filtered_proxy(tmp, "write", write="web-app")
received.clear()
r = talk(wp.path, REQ("POST", f"/v1.41/containers/{WEB_ID}/restart"))
# the filter also fetched the container map (a GET) to resolve the id: only writes are compared
check("POST restart on the listed container relays", b"200" in r and
      [x for x in received if x[0] != "GET"] == [("POST", f"/v1.41/containers/{WEB_ID}/restart")],
      received)

received.clear()
r = talk(wp.path, REQ("POST", f"/v1.41/containers/{DB_ID}/stop"))
check("POST stop on a non-listed container: 404, no write reached the fake",
      b"404" in r and not [x for x in received if x[0] != "GET"], (r[:120], received))

received.clear()
r = talk(wp.path, REQ("DELETE", f"/v1.41/containers/{WEB_ID}?force=1"))
check("rm of the listed container relays", b"200" in r, r[:120])

received.clear()
r = talk(wp.path, REQ("PUT", f"/v1.41/containers/{DB_ID}/archive"))
check("docker cp INTO a non-listed container: 404", b"404" in r and
      not [x for x in received if x[0] != "GET"], received)

print("=== exec: creation is gated, the exec id is remembered for start")
received.clear()
r = talk(wp.path, REQ("POST", f"/v1.41/containers/{DB_ID}/exec"))
check("exec create on a non-listed container: 404", b"404" in r, r[:120])

r = talk(wp.path, REQ("POST", f"/v1.41/containers/{WEB_ID}/exec"))
check("exec create on the listed container relays", b"200" in r and b"exec777" in body_of(r), r[:200])
check("the exec id was remembered", "exec777" in wfilter.exec_ids, wfilter.exec_ids)

received.clear()
r = talk(wp.path, REQ("POST", "/v1.41/exec/exec777/start"))
check("start of the remembered exec relays", b"200" in r and
      received == [("POST", "/v1.41/exec/exec777/start")], received)

received.clear()
r = talk(wp.path, REQ("POST", "/v1.41/exec/somebody-elses-exec/start"))
check("start of an unknown exec: 404, fake saw nothing", b"404" in r and received == [], received)

r = talk(wp.path, REQ("GET", "/v1.41/exec/exec777/json"))
check("the CLI's exec inspect passes for a remembered id", b"200" in r, r[:120])
r = talk(wp.path, REQ("GET", "/v1.41/exec/somebody-elses-exec/json"))
check("exec inspect of an unknown id: 404", b"404" in r, r[:120])
wp.close()

# ===== the create flag =====
print("=== create: run/pull-style operations need the flag")
cp, cfilter = filtered_proxy(tmp, "create", write="web-app", can_create=1)
received.clear()
r = talk(cp.path, REQ("POST", "/v1.41/containers/create"))
check("container create relays with the flag on", b"200" in r and b"newcontainer99" in body_of(r),
      r[:200])
check("the created container id is remembered", "newcontainer99" in cfilter.created_ids,
      cfilter.created_ids)

received.clear()
r = talk(cp.path, REQ("POST", "/v1.41/containers/newcontainer99/start"))
check("starting the just-created container works (it is nobody else's)", b"200" in r, r[:120])

r = talk(cp.path, REQ("POST", "/v1.41/images/create?tag=latest"))
check("image pull relays with the flag on", b"200" in r, r[:120])
cp.close()

nc, ncfilter = filtered_proxy(tmp, "nocreate", write="web-app", can_create=0)
received.clear()
r = talk(nc.path, REQ("POST", "/v1.41/containers/create"))
check("container create is 403 with the flag off", b"403" in r and
      not [x for x in received if x[0] != "GET"], (r[:120], received))
r = talk(nc.path, REQ("POST", "/v1.41/images/create?tag=latest"))
check("image pull is 403 with the flag off", b"403" in r, r[:120])
nc.close()

# ===== issue 64: the create-time bind filter =====
print("=== create bind filter: only the writable paths may be bind-mounted")
allowed_dir = os.path.join(tmp, "allowed")
os.mkdir(allowed_dir)
vf = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", "", 1,
                                     docker_ro_proxy.ALLOWED_PATH, bind_roots=[allowed_dir])

# pure checks on the body inspector (binds are string work; no daemon round-trip)
check("bind under the writable path is allowed",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": [allowed_dir + ":/w"]}}).encode()) is None)
check("bind of a not-yet-existing subfolder is allowed (docker creates the tail)",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": [allowed_dir + "/sub/dir:/w"]}}).encode()) is None)
check("bind outside the writable paths is refused",
      "not under the writable paths" in (vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": ["/etc:/x"]}}).encode()) or ""))
check("boundary-safe: /tmp/xy is not under /tmp/x",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": [allowed_dir + "2:/w"]}}).encode()) is not None)
os.symlink("/etc", os.path.join(allowed_dir, "link"))
check("a symlink under the writable path pointing outside is refused",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": [allowed_dir + "/link/passwd:/x"]}}).encode()) is not None)
check("named volume binds are allowed (docker's own storage)",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Binds": ["myvol:/data"]}}).encode()) is None)
check("Mounts type=volume is allowed",
      vf.check_create(json.dumps(
          {"HostConfig": {"Mounts": [{"Type": "volume", "Source": "myvol", "Target": "/d"}]}}).encode())
      is None)
check("Mounts type=tmpfs is allowed",
      vf.check_create(json.dumps(
          {"HostConfig": {"Mounts": [{"Type": "tmpfs", "Target": "/t"}]}}).encode()) is None)
check("Mounts type=bind outside the paths is refused",
      vf.check_create(json.dumps(
          {"HostConfig": {"Mounts": [{"Type": "bind", "Source": "/srv", "Target": "/s"}]}}).encode())
      is not None)
check("Mounts of an unknown type is refused (fail closed)",
      vf.check_create(json.dumps(
          {"HostConfig": {"Mounts": [{"Type": "npipe", "Source": "//./pipe/x"}]}}).encode()) is not None)

# the escape hatches: refuse, with a specific message each
for name, hc in [("privileged", {"Privileged": True}),
                 ("cap-add", {"CapAdd": ["SYS_ADMIN"]}),
                 ("devices", {"Devices": [{"PathOnHost": "/dev/sda"}]}),
                 ("pid=host", {"PidMode": "host"}),
                 ("network=host", {"NetworkMode": "host"}),
                 ("ipc=host", {"IpcMode": "host"}),
                 ("uts=host", {"UtsMode": "host"}),
                 ("security-opt", {"SecurityOpt": ["seccomp=unconfined"]}),
                 ("sysctls", {"Sysctls": {"net.ipv4.ip_forward": "1"}}),
                 ("runtime", {"Runtime": "kata"})]:
    check(f"{name} create is refused",
          vf.check_create(json.dumps({"Image": "alpine", "HostConfig": hc}).encode()) is not None)
check("runtime=runc (the default) is fine",
      vf.check_create(json.dumps(
          {"Image": "alpine", "HostConfig": {"Runtime": "runc"}}).encode()) is None)

# issue 66: a device under the writable paths is allowed (the operator's GPU rule)
check("device under the writable path is allowed",
      vf.check_create(json.dumps(
          {"HostConfig": {"Devices": [{"PathOnHost": allowed_dir + "/dri/renderD128",
                                       "PathInContainer": "/dev/dri/renderD128",
                                       "CgroupPermissions": "rwm"}]}}).encode()) is None)
check("a device DIRECTORY under the path is allowed (whole subtree)",
      vf.check_create(json.dumps(
          {"HostConfig": {"Devices": [{"PathOnHost": allowed_dir + "/dri"}]}}).encode()) is None)
check("device outside the paths is refused with the reason",
      "not under the writable paths" in (vf.check_create(json.dumps(
          {"HostConfig": {"Devices": [{"PathOnHost": "/dev/sda"}]}}).encode()) or ""))
check("device without PathOnHost is refused",
      vf.check_create(json.dumps(
          {"HostConfig": {"Devices": [{"PathInContainer": "/dev/x"}]}}).encode()) is not None)
check("device entry that is not an object is refused",
      vf.check_create(json.dumps(
          {"HostConfig": {"Devices": ["/dev/sda"]}}).encode()) is not None)
check("bind-free create is fine even with an empty list",
      docker_ro_proxy.ContainerFilter("docker", fake_sock, "", "", 1,
                                      docker_ro_proxy.ALLOWED_PATH
                                      ).check_create(json.dumps({"Image": "alpine"}).encode()) is None)
check("garbage body is refused", vf.check_create(b"this-is-not-json") is not None)
check("non-object body is refused", vf.check_create(b"[]") is not None)
check("empty HostConfig is fine", vf.check_create(json.dumps({"Image": "alpine"}).encode()) is None)

# volumes-from: only containers this proxy created
check("volumes-from a foreign container is refused",
      vf.check_create(json.dumps(
          {"HostConfig": {"VolumesFrom": ["web-app"]}}).encode()) is not None)
vf.created_ids.add("newcontainer99")
check("volumes-from a created container is allowed",
      vf.check_create(json.dumps(
          {"HostConfig": {"VolumesFrom": ["newcontainer99:rw"]}}).encode()) is None)

# the same rules through the proxy: 403 + nothing forwarded, allowed bodies relay
bp, bfilter = filtered_proxy(tmp, "bindfilter", write="web-app", can_create=1,
                             bind_roots=[allowed_dir])
received.clear()
r = talk(bp.path, REQ_BODY("POST", "/v1.41/containers/create",
                           {"Image": "alpine", "HostConfig": {"Binds": ["/etc:/x"]}}))
check("a refused create answers 403 with the reason", b"403" in r and b"not under the writable"
      in body_of(r), r[:200])
check("a refused create is never forwarded", not [x for x in received if x[0] == "POST"], received)
received.clear()
r = talk(bp.path, REQ_BODY("POST", "/v1.41/containers/create",
                           {"Image": "alpine", "HostConfig": {"Binds": [allowed_dir + ":/w"]}}))
check("an allowed bind relays the create", b"200" in r and b"newcontainer99" in body_of(r), r[:200])
check("the allowed create reached the daemon", [x for x in received if x[0] == "POST"], received)
bp.close()

# ===== fail-closed: an unparseable list must not leak =====
print("=== fail-closed on an unparseable container list")
LIST_MODE = "garbage"
fp, ffilter = filtered_proxy(tmp, "garbage", read="web-app")
# the map cache may still hold the good list from an earlier proxy; this filter is fresh
r = talk(fp.path, REQ("GET", "/v1.51/containers/json?all=1"))
check("containers/json answers 502 instead of leaking the raw list",
      b"502" in r and b"this-is-not-json" not in r, r[:200])
r = talk(fp.path, REQ("GET", f"/v1.41/containers/{DB_ID}/logs"))
check("scoped reads fail closed too", b"404" in r or b"502" in r, r[:120])
fp.close()
LIST_MODE = "json"

# ===== new containers get full access by default (issue 52 follow-up) =====
print("=== new containers: full access by default until the operator lists them")
np_, nf = filtered_proxy(tmp, "newc", read="web-app", write="web-app")
r = talk(np_.path, REQ("GET", "/v1.41/containers/ghost-container/logs"))
check("a container the daemon never showed is forwarded, not 404'd",
      b"200" in r and b"No such container" not in r, r[:120])
r = talk(np_.path, REQ("POST", "/v1.41/containers/ghost-container/stop"))
check("same for writes: forwarded (the real daemon 404s it if it does not exist)",
      b"200" in r, r[:120])

# a container that appears after the baseline: visible in the list and fully operable
FRESH_ID = "cccc3333" + "0" * 56
CONTAINERS.append({"Id": FRESH_ID, "Names": ["/fresh-job"], "Labels": {}})
nf._map_at = 0            # expire the 5s cache so the new container shows up
r = talk(np_.path, REQ("GET", "/v1.51/containers/json?all=1"))
items = json.loads(body_of(r))
ids = [i["Id"] for i in items]
check("the list shows the listed one AND the new one", WEB_ID in ids and FRESH_ID in ids, ids)
r = talk(np_.path, REQ("GET", "/v1.41/containers/fresh-job/logs"))
check("logs of the new container work", b"200" in r, r[:120])
r = talk(np_.path, REQ("POST", "/v1.41/containers/fresh-job/stop"))
check("and it is operable even though it is in no list", b"200" in r, r[:120])
r = talk(np_.path, REQ("GET", f"/v1.41/containers/{DB_ID}/logs"))
check("the pre-existing unlisted container is still 404", b"404" in r, r[:120])
np_.close()
CONTAINERS.pop()

# ===== the live bug of 2026-12-12: a created container that the baseline already counts =====
print("=== a created container keeps its rights even when the baseline counts it as pre-existing")
# Measured on the host: the operator's create test created its container, then every op on it
# answered 404 - the filter's first map call happened AFTER the creation, so the baseline
# included the new container, and with an empty write list it fell through to "not listed".
# Two fixes: created_ids matches the RESOLVED full id (name and short id resolve to it), and
# the baseline is pinned when the filter is built (see _warm_baseline in the daemon).
sp, sfilter = filtered_proxy(tmp, "latebase", write="web-app", can_create=1)
r = talk(sp.path, REQ("POST", "/v1.41/containers/create"))
check("the create flow remembers the id", "newcontainer99" in sfilter.created_ids,
      sfilter.created_ids)
# simulate the late baseline: the map (and the baseline) now include the created container
CONTAINERS.append({"Id": "newcontainer99", "Names": ["/probe-1"], "Labels": {}})
sfilter._baseline = {WEB_ID, DB_ID, "newcontainer99"}
sfilter._map_at = 0.0    # expire the cache so the map includes the new container
try:
    r = talk(sp.path, REQ("POST", "/v1.41/containers/probe-1/start"))
    check("lifecycle by NAME works although the baseline counts it as pre-existing",
          b"200" in r, r[:120])
    r = talk(sp.path, REQ("POST", "/v1.41/containers/newcontain/start"))
    check("lifecycle by SHORT ID works too", b"200" in r, r[:120])
    r = talk(sp.path, REQ("POST", "/v1.41/containers/newcontainer99/exec"))
    check("exec by FULL ID works too", b"200" in r, r[:120])
    sfilter.hidden.add("newcontainer99")
    r = talk(sp.path, REQ("POST", "/v1.41/containers/probe-1/stop"))
    check("a HIDDEN decision still beats the created-container rights", b"404" in r, r[:120])
finally:
    CONTAINERS.pop()
    sp.close()

print("=== the baseline is pinned when the filter is built, not at the first request")
wf = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", "", 0,
                                     docker_ro_proxy.ALLOWED_PATH)
t = docker_ro_proxy._warm_baseline(wf)
t.join(3)
check("container_map pinned the baseline without any request", wf._baseline == {WEB_ID, DB_ID},
      wf._baseline)

print("=== a policy edit does not revoke the model's created-container rights")
shared_p = docker_ro_proxy.Proxy(os.path.join(tmp, "docker-ro-shared.sock"), target=fake_sock,
                                 name="docker-shared", filt=None)
shared_p.filter = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", "", 0,
                                                  docker_ro_proxy.ALLOWED_PATH)
shared_p.filter.created_ids.add("newcontainer99")
saved_shared = dict(docker_ro_proxy._SHARED)
docker_ro_proxy._SHARED["docker"] = shared_p
try:
    docker_ro_proxy.apply_policy({"create": 1})
    check("the policy edit carries the created ids over",
          "newcontainer99" in shared_p.filter.created_ids, shared_p.filter.created_ids)
    check("and rebuilds the filter from the policy", shared_p.filter.can_create is True,
          shared_p.filter.can_create)
    docker_ro_proxy.apply_policy({"create": 1,
                                  "decisions": {"a1": "hidden", "r1": "read", "w1": "rw"}})
    f54 = shared_p.filter
    check("issue 54: hidden/read land in their sets, rw stays a list, default_rw is on",
          f54.hidden == {"a1"} and f54.ro == ["r1"] and f54.write == ["w1"]
          and f54.default_rw is True, (f54.hidden, f54.ro, f54.write))
finally:
    docker_ro_proxy._SHARED.clear()
    docker_ro_proxy._SHARED.update(saved_shared)
    shared_p.close()

print("=== issue 54: the system policy's default is read-write")
# The operator's rule: a container with no saved decision is fully operable (right after
# creation and forever); an explicit read or hidden decision wins; the GUI is never part of
# enforcement. Per-connection filters keep their restrictive default - the rule is the
# SYSTEM policy's.
NEUTRAL_ID = "dddd4444" + "0" * 56
CONTAINERS.append({"Id": NEUTRAL_ID, "Names": ["/neutral"], "Labels": {}})
try:
    f54u = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", [], 1,
                                           docker_ro_proxy.ALLOWED_PATH,
                                           hidden=[DB_ID], ro=[WEB_ID], default_rw=True)
    check("no decision = writable (the operator's default)", f54u.write_ok(NEUTRAL_ID), NEUTRAL_ID)
    check("reads work on it too", f54u.read_ok(NEUTRAL_ID), NEUTRAL_ID)
    check("an explicit read decision blocks writes", not f54u.write_ok(WEB_ID), WEB_ID)
    check("...but the container stays readable", f54u.read_ok(WEB_ID), WEB_ID)
    check("a hidden decision blocks both",
          not f54u.write_ok(DB_ID) and not f54u.read_ok(DB_ID), DB_ID)
    f54p = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", [], 0,
                                           docker_ro_proxy.ALLOWED_PATH)
    check("per-connection filters keep the restrictive default", not f54p.write_ok(NEUTRAL_ID),
          NEUTRAL_ID)
    # an explicit read decision wins over the new-container / created shortcuts (issue 54 rule;
    # the live finding: a container marked read was still writable because it was "new")
    NEW_ID = "eeee5555" + "0" * 56
    CONTAINERS.append({"Id": NEW_ID, "Names": ["/newly"], "Labels": {}})
    try:
        f54n = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", [], 1,
                                               docker_ro_proxy.ALLOWED_PATH,
                                               ro=[NEW_ID, WEB_ID], default_rw=True)
        f54n._baseline = {WEB_ID, DB_ID, NEUTRAL_ID}   # NEW_ID appeared after the baseline
        f54n._map_at = 0.0
        check("an explicit read decision wins even on a NEW container",
              not f54n.write_ok(NEW_ID), NEW_ID)
        f54n.created_ids.add(WEB_ID)
        check("...and also wins over the created-container shortcut",
              not f54n.write_ok(WEB_ID), WEB_ID)
        check("an undecided container stays writable under default_rw",
              f54n.write_ok(NEUTRAL_ID), NEUTRAL_ID)
    finally:
        CONTAINERS.pop()
finally:
    CONTAINERS.pop()

# ===== the system policy (issue 52 UI): hidden / read-write per container =====
print("=== the system policy: hidden disappears, rw is writable")
hfilter = docker_ro_proxy.ContainerFilter("docker", fake_sock, "", [WEB_ID], False,
                                          docker_ro_proxy.ALLOWED_PATH, hidden=[DB_ID])
hp = docker_ro_proxy.Proxy(os.path.join(tmp, "docker-ro-policy.sock"), target=fake_sock,
                           name="docker-policy", filt=hfilter)
r = talk(hp.path, REQ("GET", f"/v1.41/containers/{DB_ID}/logs"))
check("a hidden container 404s on reads", b"404" in r, r[:120])
r = talk(hp.path, REQ("POST", f"/v1.41/containers/{DB_ID}/stop"))
check("and on writes", b"404" in r, r[:120])
r = talk(hp.path, REQ("GET", "/v1.51/containers/json?all=1"))
items = json.loads(body_of(r))
check("the list rewrite drops the hidden one and keeps the rest",
      [i["Id"] for i in items] == [WEB_ID], body_of(r)[:200])
r = talk(hp.path, REQ("POST", f"/v1.41/containers/{WEB_ID}/restart"))
check("an rw container is operable", b"200" in r, r[:120])
hp.close()

print("=== list_containers reads the daemons straight")
received.clear()
out = docker_ro_proxy.list_containers(docker_sock=fake_sock,
                                      podman_sock=os.path.join(tmp, "nope.sock"))
check("the fake's containers come back with names and projects",
      len(out["docker"]) == len(CONTAINERS) and out["docker"][0]["names"] == ["web-app"]
      and out["docker"][0]["project"] == "stack", out)
check("a missing podman socket is an empty list, not an error", out["podman"] == [], out)
check("the API version is negotiated, not hardcoded old",
      any(p.endswith("/v1.40/containers/json?all=1") for _, p in received), received)
check("the errors dict explains the empty api",
      "no socket" in out["errors"].get("podman", "") and not out["errors"].get("docker"), out)
LIST_MODE = "garbage"
out2 = docker_ro_proxy.list_containers(docker_sock=fake_sock,
                                       podman_sock=os.path.join(tmp, "nope.sock"))
check("an unparseable answer shows what the daemon said",
      "unparseable" in out2["errors"].get("docker", "")
      and "this-is-not-json" in out2["errors"]["docker"], out2["errors"])
LIST_MODE = "json"

# ===== the per-connection factory =====
print("=== sock_for: per-connection sockets, cache and invalidation")
cfg = {"socket_path": os.path.join(tmp, "run", "cockpit-mcp", "control.sock")}
os.makedirs(os.path.dirname(cfg["socket_path"]), exist_ok=True)
conn = {"id": 7, "name": "web", "read_list": "web-app", "write_list": "", "can_create": 0}
p1 = docker_ro_proxy.sock_for(cfg, "docker", conn)
p2 = docker_ro_proxy.sock_for(cfg, "docker", conn)
check("the same proxy is reused for the same connection", p1 == p2 and p1 is not None
      and os.path.exists(p1), p1)
check("the path carries the connection id", p1.endswith("docker-ro.sock-7"), p1)
shared = docker_ro_proxy.sock_for(cfg, "docker", None)
check("a connection without a filter gets the shared path",
      shared.endswith("docker-ro.sock"), shared)
shared2 = docker_ro_proxy.sock_for(cfg, "docker", {"id": 8, "name": "x"})
check("empty lists are no filter", shared2 == shared, shared2)
docker_ro_proxy.close_for_connection(7)
check("close_for_connection drops the cache", 7 not in [k[1] for k in docker_ro_proxy._PER_CONN],
      docker_ro_proxy._PER_CONN)
docker_ro_proxy.close_for_connection(8)

print(f"\nSUMMARY: {passed} passed, 0 failed")
sys.exit(0)