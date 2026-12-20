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

Issue 52: a connection may carry a container filter (read/write lists + create flag). The shared
proxies have no filter - they cannot know who is calling - so filtered connections get their OWN
proxy, created on demand by sock_for() and cached. The filter (ContainerFilter) hides the
non-listed containers: containers/json is rewritten, container-scoped paths answer 404 "no such
container", and writes/exec/create are gated per the lists. events passes through unfiltered on
purpose (the operator does not care what names it leaks).
"""
import json
import os
import re
import socket
import sys
import threading
import time

from . import db

# The real daemons' sockets - same constants the sandbox masks with /dev/null when hidden.
TARGET_SOCK = "/run/docker.sock"
PODMAN_SOCK = "/run/podman/podman.sock"   # podman system service; may not exist at all
SUFFIX = "docker-ro.sock"          # next to the daemon's control socket (socket_path dirname)
PODMAN_SUFFIX = "podman-ro.sock"

# GET/HEAD only, and the path must match. /v1.x is prefixed by every real client - EXCEPT the
# negotiation calls: the docker CLI pings /_ping (and asks /version) WITHOUT a version prefix
# first, and refusing those broke every CLI command (live finding, 2026-12-12). archive is a
# read of the container filesystem: host root can read the overlay dirs anyway, so no gain.
ALLOWED_PATH = re.compile(
    r"^(?:/v1(?:\.\d+)?)?/(?:_ping|ping|version)(?:\?.*)?$"
    r"|^/v1(?:\.\d+)?/(?:info|events|images/json|networks|volumes|system/df"
    r"|containers/json|containers/[^/]+/(?:json|logs|stats|top|archive))(?:\?.*)?$")
# podman's service API (issue 48): version prefix optional, libpod/ optional. Same rule: reads
# only; start/stop/exec/build/pull are POST and never make it through.
PODMAN_ALLOWED_PATH = re.compile(
    r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?(?:_ping|ping|version|info|events|system/diskusage"
    r"|containers/json|containers/[^/]+/(?:json|inspect|logs|stats|top)"
    r"|images/json|pods/json|pods/[^/]+/(?:json|inspect)|networks)(?:\?.*)?$")
ALLOWED_METHODS = ("GET", "HEAD")

MAX_REQUEST_BYTES = 8192           # a request line + headers; GETs carry no body

# ===== issue 52: the per-connection filter =====

# The label docker/podman compose stamps on every container it creates.
COMPOSE_LABEL = {"docker": "com.docker.compose.project", "podman": "io.podman.compose.project"}

# What a request is about, parsed out of the path. The version prefix and libpod/ are optional,
# as in the podman allowlist; docker always sends them but accepting both costs nothing.
_CIDS = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?containers/([^/]+?)(?:/|$)")
_CIDS_LIST = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?containers/json$")
_EXEC_CREATE = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?containers/([^/]+?)/exec$")
_EXEC_START = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?exec/([^/]+?)(?:/|$)")
# image inspect (GET /images/<name>/json): compose/pull ask this first to check an image exists.
# Distinct from the plain image list (images/json), which has no middle segment and stays allowed.
# The name group must allow slashes: the CLI sends image names UNENCODED (ghcr.io/foo/bar:tag is
# one path segment to the daemon's router, several to a literal matcher), and a slash-free rule
# 403'd every multi-segment name - compose died at its first call (issue 78). The $ anchor keeps
# images/json (the list) from matching: no /json tail is left after the name. libpod/ as in the
# sibling regexes: podman's inspect is /v4.0/libpod/images/<name>/json.
_IMG_INSPECT = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?(?:libpod/)?images/(.+)/json$")
# network inspect (GET /networks/<id>): compose inspects its project network before creating it.
# The answer lists every connected container by id/name, so it is relayed through scrub_network()
# (issue 57) - hidden containers are stripped, the rest passes. The network LIST (networks) is a
# separate, unconditional path and carries no container info.
_NET_INSPECT = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?networks/([^/]+?)$")

MAP_TTL = 5             # seconds the container map (id -> names + compose projects) is cached
MAX_BUFFERED_BYTES = 4 * 1024 * 1024   # the buffered answers (containers/json, create, exec)


def _entries(text):
    """A list entry by entry, cleaned. Accepts a comma-separated string (the page's text inputs)
    or an actual list (apply_policy builds one). "/name" and "name" are the same thing."""
    if isinstance(text, (list, tuple)):
        parts = [str(e) for e in text]
    else:
        parts = (text or "").split(",")
    return [e.strip().lstrip("/") for e in parts if e.strip()]


class ContainerFilter:
    """Which containers this connection may see and touch (issue 52).

    Entries are container names, container ids (a prefix counts, docker-style) or compose
    project names - a compose project is just a group of containers, matched by label. The map
    of containers comes from the real daemon's containers/json?all=1, cached MAP_TTL seconds.
    """

    def __init__(self, api, target, read_list, write_list, can_create, allowed, hidden=None,
                 ro=None, default_rw=False, bind_roots=None):
        self.api = api
        self.target = target
        self.allowed = allowed     # the API's read allowlist: reads stay inside it, even filtered
        self.label = COMPOSE_LABEL[api]
        self.read = _entries(read_list)
        self.write = _entries(write_list)
        self.can_create = bool(can_create)
        # issue 52 UI: full container ids the operator marked HIDDEN on the page. They win over
        # everything: not visible, not writable, gone from the containers/json rewrite.
        self.hidden = set(hidden or ())
        # issue 54 (the operator's rule): the SYSTEM policy's default is read-write - a container
        # with no saved decision is fully operable, right after creation and forever. "ro" holds
        # the explicit read decisions (visible, not writable); they win over the default, and
        # hidden wins over everything. Per-connection filters keep the restrictive default
        # (default_rw=False): their lists are opt-in by design.
        self.ro = _entries(ro or ())
        self.default_rw = bool(default_rw)
        self._map = None
        self._map_at = 0.0
        self._api_ver = None      # the daemon's min API version, negotiated once (see _list_path)
        # issue 52 follow-up: the containers that already existed the first time the filter looked.
        # Anything that appears LATER (the model created it with compose/run, the page has not
        # been refreshed) gets full read-write by default - the operator's rule: a container the
        # model just created must be usable right away. The baseline is per proxy, so a daemon
        # restart re-captures it (a container created before the restart counts as existing).
        self._baseline = None
        # exec instances created through an allowed container: /exec/<id>/start is not scoped to
        # a container, so the ids we saw being created under an allowed one are remembered here.
        self.exec_ids = set()
        # containers created through the create privilege: lifecycle ops on THEM must work, and
        # they are readable (a just-created container is nobody else's). Matched by the RESOLVED
        # full id, so name and short id work too (live bug: exec by name 404'd on the model's own
        # container because only the exact full id was checked).
        self.created_ids = set()
        # issue 64: the host paths a NEW container may bind-mount - the same writable-paths list
        # the gear window edits (issue 60). Subfolders count (boundary-safe match, see _bind_ok);
        # an empty list means no host-path binds at all, but bind-free containers stay creatable.
        self.bind_roots = list(bind_roots or ())

    # ===== the container map =====
    def _list_path(self):
        if self.api == "podman":
            return "/v4.0/libpod/containers/json?all=1"
        # Some builds refuse old clients ("minimum supported API version is 1.40"): ask the
        # daemon what it speaks - /version is the one endpoint served unversioned - once.
        if self._api_ver is None:
            self._api_ver = _docker_ver(self.target) or "1.41"
        return f"/v{self._api_ver}/containers/json?all=1"

    def container_map(self):
        """id -> {"names": [...], "projects": [...]}. None when the daemon cannot be reached or
        the answer is unparseable: the caller fail-closes rather than guessing."""
        now = time.time()
        if self._map is not None and now - self._map_at < MAP_TTL:
            return self._map
        body = _raw_get(self.target, self._list_path())
        if body is None:
            return None
        try:
            items = json.loads(body)
        except Exception:
            return None
        m = {}
        for it in items if isinstance(items, list) else []:
            names = [n.lstrip("/") for n in it.get("Names") or []]
            projects = [v for k, v in (it.get("Labels") or {}).items() if k == self.label]
            m[it.get("Id", "")] = {"names": names, "projects": projects}
        if self._baseline is None:
            self._baseline = set(m.keys())   # see the note on _baseline in __init__
        self._map, self._map_at = m, now
        return m

    # ===== matching =====
    def _match(self, entries, cid, names, projects):
        for e in entries:
            if e and (cid == e or (len(e) >= 4 and cid.startswith(e)) or e in names or e in projects):
                return True
        return False

    def _resolve(self, m, cid):
        """(full_id, names, projects) of the container the path refers to, or None when the map
        has never shown it. cid may be a full or short id, or a name: the CLI resolves names
        itself, but the API accepts them too."""
        for full_id, info in m.items():
            if cid == full_id or (len(cid) >= 4 and full_id.startswith(cid)) or cid in info["names"]:
                return (full_id, info["names"], info["projects"])
        return None

    def _status(self, cid):
        """How the filter sees one container id: ("listed"|"new"|"hidden"|"unknown", resolution).

        "new" is the issue-52 follow-up: a container the map has never shown, or one that
        appeared after the baseline (the model created it) gets full access by default - the real
        daemon stays the authority on what exists. "hidden" is the page's decision and wins over
        everything. "unknown" means the map is unreachable and the caller must fail closed.
        """
        m = self.container_map()
        if m is None:
            return "unknown", None
        r = self._resolve(m, cid)
        if r is None:
            return "new", None
        full_id = r[0]
        if full_id in self.hidden:
            return "hidden", r
        if self._baseline is not None and full_id not in self._baseline:
            return "new", r
        return "listed", r

    def read_ok(self, cid):
        state, r = self._status(cid)
        if state == "hidden":
            return False
        if state == "new":
            return True   # appeared after the baseline: full access by default
        if not self.read:
            return True   # no read filter: everything is visible (write-only connections)
        if state == "unknown":
            return False  # the map is unreachable: fail closed, as before
        full_id, names, projects = r
        if full_id in self.created_ids:
            return True   # created through this proxy: any form resolves to the full id
        # write implies read: the operator may list a container as writable only
        return (self._match(self.read, full_id, names, projects)
                or self._match(self.write, full_id, names, projects))

    def write_ok(self, cid):
        state, r = self._status(cid)
        if state == "hidden":
            return False
        # An explicit read decision wins over everything but hidden, new container or created
        # through this proxy (operator's rule, issue 54: "if I change it, then from that moment
        # on it will be read-only"). The map may already know a NEW container even though the
        # baseline does not - r is not None then - so the ro check must come before "new".
        # Live finding that forced this: test-b was marked read but stayed writable because
        # it was new and the "new = full access" shortcut came first.
        if r is not None:
            full_id, names, projects = r
            if self._match(self.ro, full_id, names, projects):
                return False
            if full_id in self.created_ids:
                return True   # created through this proxy: name/short/full id all resolve to it
        if state == "new":
            return True   # appeared after the baseline: full access by default
        if state == "unknown":
            return False  # the map is unreachable: fail closed
        full_id, names, projects = r
        if self.default_rw:
            return True   # the operator's rule: no decision = read-write
        if not self.write:
            return False
        return self._match(self.write, full_id, names, projects)

    # ===== issue 64: the create-time bind filter =====
    def check_create(self, body):
        """Inspect a create request's JSON body before it is forwarded. Returns None when the
        container may be created, else the refusal reason (the caller logs it and answers 403).
        The operator's rule: REFUSE, never strip - a stripped container runs differently from
        what was asked and the model gets a clear error it can react to. The rule itself: a new
        container may bind-mount only the writable paths (the gear list) plus docker's own named
        volumes; anything that reaches the host outside that list (privileged, cap-add, devices,
        host namespaces, ...) is refused outright."""
        try:
            doc = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            return "create body is not parseable JSON"
        if not isinstance(doc, dict):
            return "create body is not a JSON object"
        hc = doc.get("HostConfig")
        if not isinstance(hc, dict):
            hc = {}
        if hc.get("Privileged"):
            return "privileged containers are not allowed (they reach host devices and mounts)"
        if hc.get("CapAdd"):
            return "cap-add is not allowed on created containers"
        if hc.get("Devices"):
            # issue 66: a device under the writable paths is allowed (the operator's GPU rule):
            # same check as a bind source. A device node bind-mounted WITHOUT --device is useless
            # anyway - docker's default device cgroup EPERMs the open - so this is the real door.
            for d in hc["Devices"]:
                if not isinstance(d, dict):
                    return "a device entry is not a JSON object"
                src = str(d.get("PathOnHost") or "")
                if not src.startswith("/") or not self._bind_ok(src):
                    return (f"device {src or '(missing PathOnHost)'} is not under the writable "
                            f"paths ({self._roots_text()})")
        for field in ("PidMode", "NetworkMode", "IpcMode", "UtsMode"):
            if hc.get(field) == "host":
                return f"{field}=host is not allowed on created containers"
        if hc.get("SecurityOpt"):
            return "security-opt is not allowed on created containers"
        if hc.get("Sysctls"):
            return "sysctls are not allowed on created containers"
        rt = hc.get("Runtime")
        if rt and rt != "runc":
            return "a non-default container runtime is not allowed"
        for ref in hc.get("VolumesFrom") or ():
            if not self._volumes_from_ok(ref):
                return (f"volumes-from {ref!r}: only containers created through this proxy may "
                        "be inherited (their mounts were vetted at create time)")
        for b in hc.get("Binds") or ():
            src = str(b).split(":", 1)[0]
            if src.startswith("/") and not self._bind_ok(src):
                return f"bind source {src} is not under the writable paths ({self._roots_text()})"
        for m in hc.get("Mounts") or ():
            if not isinstance(m, dict):
                return "a mount entry is not a JSON object"
            mtype = m.get("Type")
            if mtype == "bind":
                src = str(m.get("Source") or "")
                if src.startswith("/") and not self._bind_ok(src):
                    return f"bind source {src} is not under the writable paths ({self._roots_text()})"
            elif mtype not in ("volume", "tmpfs"):
                return f"mount type {mtype!r} is not allowed on created containers"
        return None

    def _roots_text(self):
        return ", ".join(self.bind_roots) if self.bind_roots else "none allowed"

    def _bind_ok(self, src):
        """True when the absolute host path src is under one of the writable paths. Both sides go
        through realpath: a symlink under an allowed path must not point outside (docker's bind
        follows the source's symlinks), and a subfolder that does not exist yet resolves through
        its existing ancestors (docker creates the missing tail - the operator wants subfolders
        of an allowed path mountable). Boundary-safe: equal, or under root + '/'."""
        rp = os.path.realpath(src)
        for root in self.bind_roots:
            rr = os.path.realpath(root)
            if rp == rr or rp.startswith(rr.rstrip("/") + "/"):
                return True
        return False

    def _volumes_from_ok(self, ref):
        """A volumes-from reference is allowed only when it names a container THIS proxy created
        (created_ids): its mounts were vetted at create time, so inheriting them adds nothing
        new. An operator container's mounts are unknown to the filter - refused."""
        ref = str(ref).split(":", 1)[0]          # "name" or "name:rw" form
        if ref in self.created_ids:
            return True
        state, r = self._status(ref)             # name / short id resolve through the map
        return r is not None and r[0] in self.created_ids

    def filter_list(self, body):
        """The containers/json answer, keeping the listed containers PLUS the ones that appeared
        after the baseline (created by the model: full access, so they must be visible). None
        when the body is not the expected JSON array: the caller answers 502 rather than leaking
        the raw list."""
        if not self.read and not self.hidden:
            return body
        self.container_map()   # establish/refresh the baseline before deciding what is "new"
        try:
            items = json.loads(body)
        except Exception:
            return None
        if not isinstance(items, list):
            return None
        kept = []
        for it in items:
            fid = it.get("Id", "")
            if fid in self.hidden:
                continue
            names = [n.lstrip("/") for n in it.get("Names") or []]
            projects = [v for k, v in (it.get("Labels") or {}).items() if k == self.label]
            is_new = self._baseline is not None and fid not in self._baseline
            # no read list = the policy only hides: everything that is not hidden stays visible
            if is_new or not self.read or self._match(self.read, fid, names, projects):
                kept.append(it)
        return json.dumps(kept).encode()

    def scrub_network(self, body):
        """The network-inspect answer with HIDDEN containers stripped from its Containers map.
        A network inspect lists every connected container by id and name, which would otherwise
        leak the hidden ones (issue 57). None when a hidden set exists and the body is not the
        expected JSON object - fail closed rather than relay an unscrubbed answer."""
        if not self.hidden:
            return body
        try:
            cfg = json.loads(body)
        except Exception:
            return None
        if not isinstance(cfg, dict):
            return None
        conts = cfg.get("Containers")
        if isinstance(conts, dict):
            cfg["Containers"] = {k: v for k, v in conts.items() if not self._hidden_cid(k)}
        return json.dumps(cfg).encode()

    def _hidden_cid(self, cid):
        # network inspect keys are full container ids; match exactly, or by prefix for a short id
        if cid in self.hidden:
            return True
        return any(h.startswith(cid) for h in self.hidden if len(cid) >= 12)

    # ===== one request =====
    def authorize(self, method, bare):
        """Decide one request (bare = path without query). Returns:
            ("pass", buffer)     forward it; buffer is None, "list", "exec", "created" or
                                 "netinspect" - the small JSON answer of exec/created is parsed
                                 for its Id, "list" is the containers/json rewrite, "netinspect"
                                 strips hidden containers from a network's Containers map
            ("deny", code, message)
        """
        if method in ALLOWED_METHODS:
            # the CLI inspects the exec instance it just created (GET /exec/<id>/json): gate it on
            # the same exec_ids memory as start - an id this connection never saw 404s (live noise:
            # every exec logged a 403 for this inspect until now)
            m = _EXEC_START.match(bare)
            if m:
                if m.group(1) in self.exec_ids:
                    return ("pass", None)
                return ("deny", 404, "no such exec instance")
            # image inspect (GET /images/<name>/json): compose and pull ask this FIRST to check
            # whether an image exists - without it compose died at its very first step even with
            # create on (issue 56). Operator's rule: it follows the create/pull checkbox. The plain
            # image LIST (images/json) stays unconditional, as it always was.
            m = _IMG_INSPECT.match(bare)
            if m:
                if self.can_create:
                    return ("pass", None)
                return ("deny", 403, "image inspect is not allowed for this connection")
            # network inspect (GET /networks/<id>): compose checks its project network here. Not
            # gated on the checkbox (networks are not containers, and the network LIST already
            # passes), but the answer is scrubbed so hidden containers never leak through it.
            m = _NET_INSPECT.match(bare)
            if m:
                return ("pass", "netinspect")
            if not self.allowed.match(bare):
                return ("deny", 403, "method/path not allowed")
            if _CIDS_LIST.match(bare):
                return ("pass", "list")
            m = _CIDS.match(bare)
            if m:
                if self.read_ok(m.group(1)):
                    return ("pass", None)
                return ("deny", 404, f"No such container: {m.group(1)}")
            # info, version, images, networks, volumes, events, pods...: nothing container-specific
            return ("pass", None)

        # ===== writes =====
        # checked before _CIDS, which would read "create" as a container id
        if _EXEC_START.match(bare):
            eid = _EXEC_START.match(bare).group(1)
            if eid in self.exec_ids:
                return ("pass", None)
            return ("deny", 404, "no such exec instance")
        if bare.endswith("/containers/create"):
            if self.can_create:
                return ("pass", "created")
            return ("deny", 403, "container creation is not allowed for this connection")
        for suffix in ("images/create", "networks/create", "volumes/create"):
            if bare.endswith("/" + suffix):
                if self.can_create:
                    return ("pass", None)
                return ("deny", 403, "creation is not allowed for this connection")
        m = _CIDS.match(bare)
        if m:
            if self.write_ok(m.group(1)):
                # POST /containers/<id>/exec answers with the exec id: buffer it to remember it
                return ("pass", "exec" if _EXEC_CREATE.match(bare) else None)
            return ("deny", 404, f"No such container: {m.group(1)}")
        return ("deny", 403, "not allowed on this connection")


class Proxy:
    def __init__(self, path, target=TARGET_SOCK, allowed=ALLOWED_PATH, name="docker", filt=None):
        self.path = path
        self.target = target
        self.allowed = allowed
        self.name = name
        self.filter = filt          # issue 52: None for the shared, unfiltered proxies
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
        bare = path.split("?", 1)[0]

        # ===== the filter =====
        # Unfiltered: today's rule, strict GET/HEAD allowlist. Filtered: the filter decides -
        # reads still have to satisfy the API allowlist (authorize checks it), writes are scoped
        # to the listed containers, which by definition the plain allowlist never allowed.
        buf_kind = None
        if self.filter is None:
            if method not in ALLOWED_METHODS or not self.allowed.match(bare):
                print(f"[{self.name}-ro] refused {method} {path}", file=sys.stderr)
                conn.sendall(_reply(403, "read-only proxy: method/path not allowed"))
                return
        else:
            decision = self.filter.authorize(method, bare)
            if decision[0] == "deny":
                _, code, message = decision
                print(f"[{self.name}-ro] refused {method} {path}: {message}", file=sys.stderr)
                conn.sendall(_json_reply(code, message))
                return
            _, buf_kind = decision

        # ===== the request body (writes carry one; a GET never does) =====
        # This relay was built read-only and forwarded headers ONLY - correct until create-on let
        # POST /containers/create through: dockerd then waits for the JSON body that never
        # arrives and both sides hang (measured: docker run timed out at the 30s command limit).
        # Now the DECLARED body is read and forwarded - exactly Content-Length bytes. Anything
        # pipelined beyond that length stays unread, so the anti-smuggling rule below is
        # unchanged. Only Content-Length is handled: that is what the docker CLI sends.
        cl = 0
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            if k.strip().lower() == "content-length":
                try:
                    cl = int(v.strip())
                except ValueError:
                    cl = 0
                break
        if cl > MAX_REQUEST_BYTES:
            conn.sendall(_reply(400, "request too large"))
            return
        body = b""
        if cl > 0:
            body = rest[:cl]
            while len(body) < cl:
                chunk = conn.recv(65536)
                if not chunk:
                    break           # the client hung up mid-body: forward what arrived
                body += chunk
            body = body[:cl]

        # ===== issue 64: the create-time bind filter =====
        # A create that passed authorize may still ask for host access outside the writable
        # paths (binds, privileged, ...): now that the body is fully read, check it, and on
        # refusal log + answer 403 without forwarding anything. An EMPTY body skips the check:
        # there is nothing to inspect (dockerd itself rejects it), and the CLI-less clients of
        # the filter tests send exactly that.
        if buf_kind == "created" and body:
            reason = self.filter.check_create(body)
            if reason:
                print(f"[{self.name}-ro] refused create: {reason}", file=sys.stderr)
                conn.sendall(_json_reply(403, reason))
                return

        # ===== forward, then never read from the client again =====
        # Connection: close is rewritten in, so the real daemon does not keep the connection.
        # A bodyless request forwards headers only: anything pipelined after the blank line (the
        # smuggling attempt) stays unread in the socket buffer and is never relayed. A request
        # WITH a declared body forwards exactly that body - nothing more.
        out = _rewrite_connection_close(lines) + b"\r\n\r\n" + body
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            up.connect(self.target)
        except OSError as e:
            print(f"[{self.name}-ro] cannot reach {self.target}: {e}", file=sys.stderr)
            conn.sendall(_reply(502, "daemon not reachable"))
            return
        up.sendall(out)

        # ===== the answer =====
        if buf_kind:
            # the few paths whose answer must be parsed (issue 52): read it whole, transform, resend
            resp = _read_response(up)
            up.close()
            if resp is None:
                conn.sendall(_reply(502, "daemon answer unreadable"))
                return
            _send_transformed(conn, resp, self.filter, buf_kind)
            return
        # stream the response back raw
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


def _json_reply(code, message):
    """A docker-style error body: the CLI shows {"message": ...} and nothing else matters."""
    body = json.dumps({"message": message}).encode()
    return (f"HTTP/1.1 {code} Error\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body


def _rewrite_connection_close(lines):
    kept = [ln for ln in lines if not ln.lower().startswith("connection:")]
    return "\r\n".join(kept + ["Connection: close"]).encode()


def _dechunk(data):
    """A chunked body that is already fully in memory. Garbage stops the loop: what was decoded
    so far is returned, and the JSON parse of the caller decides."""
    out = b""
    while True:
        i = data.find(b"\r\n")
        if i < 0:
            break
        try:
            n = int(data[:i], 16)
        except ValueError:
            break
        if n == 0:
            break
        out += data[i + 2:i + 2 + n]
        data = data[i + 2 + n + 2:]
    return out


def _read_response(up):
    """Read a whole small HTTP response from the daemon. (status_line, body) or None on failure.
    Only the buffered paths of issue 52 use it; everything else still streams raw."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = up.recv(65536)
        if not chunk:
            return None
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    chunked = b"transfer-encoding" in head.lower() and b"chunked" in head.lower()
    total = len(data)
    while total < MAX_BUFFERED_BYTES:
        chunk = up.recv(65536)
        if not chunk:
            break
        body += chunk
        total += len(chunk)
    else:
        return None             # bigger than the buffer cap: refuse rather than half-parse
    if chunked:
        body = _dechunk(body)
    lines = head.decode("utf-8", "replace").split("\r\n")
    return (lines[0] if lines else "HTTP/1.1 200 OK"), body


def _send_transformed(conn, resp, filt, kind):
    """Resend a buffered answer, after the per-kind transformation (issue 52)."""
    status, body = resp
    if kind == "list":
        body = filt.filter_list(body)
        if body is None:
            conn.sendall(_reply(502, "cannot filter the container list"))
            return
    elif kind == "netinspect":
        body = filt.scrub_network(body)
        if body is None:
            conn.sendall(_reply(502, "cannot filter the network answer"))
            return
    elif kind in ("exec", "created"):
        # the operation went through whatever we parse here; a parse miss costs bookkeeping only
        try:
            eid = json.loads(body).get("Id", "")
            if eid:
                (filt.exec_ids if kind == "exec" else filt.created_ids).add(eid)
        except Exception:
            pass
    parts = status.split()
    code = parts[1] if len(parts) > 1 else "200"
    head = (f"HTTP/1.1 {code} OK\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode()
    conn.sendall(head + body)


def _raw_get(target, path):
    """One GET straight to the real daemon (never through a filter), body only. None on failure."""
    return _raw_get_full(target, path)[1]


def _raw_get_full(target, path):
    """The same GET, but keeping the status line: (status, body). The container list needs the
    status to tell "the daemon said no" from "the answer is not JSON", and to show the snippet
    that explains a refusal."""
    try:
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        up.settimeout(5)
        up.connect(target)
        up.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while True:
            chunk = up.recv(65536)
            if not chunk:
                break
            data += chunk
        up.close()
    except OSError:
        return None, None
    head, _, body = data.partition(b"\r\n\r\n")
    if b"transfer-encoding" in head.lower() and b"chunked" in head.lower():
        body = _dechunk(body)
    status = head.split(b"\r\n")[0].decode("utf-8", "replace") if head else ""
    return status, body


def _snippet(body):
    """A printable slice of a raw answer, for error messages: what the daemon actually said."""
    return (body or b"")[:120].decode("utf-8", "replace").replace("\r", " ").replace("\n", " ")


def _docker_ver(sock):
    """Docker's minimum API version, via /version - the one endpoint every daemon serves
    unversioned, whatever the client asks for. None when the daemon will not say."""
    status, body = _raw_get_full(sock, "/version")
    if status and status.startswith("HTTP/1.1 2") and body:
        try:
            return json.loads(body).get("min_api_version") or ""
        except Exception:
            pass
    return ""


def serve(cfg):
    """Start the docker proxy next to the control socket. Returns the Proxy, or raises OSError."""
    p = Proxy(sock_path(cfg), TARGET_SOCK)
    _SHARED["docker"] = p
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
    _SHARED["podman"] = p
    print(f"[podman-ro] listening on {p.path} -> {PODMAN_SOCK}")
    return p


def sock_path(cfg):
    """Where the docker proxy socket lives: next to the daemon's control socket. sandbox.py uses
    this too, so the two can never disagree about the name."""
    return os.path.join(os.path.dirname(cfg["socket_path"]), SUFFIX)


def podman_sock_path(cfg):
    return os.path.join(os.path.dirname(cfg["socket_path"]), PODMAN_SUFFIX)


# ===== issue 52: the per-connection proxies =====

_PER_CONN = {}           # (api, conn_id) -> Proxy, created on demand
_PER_LOCK = threading.Lock()


def _filtered(conn):
    """True when the connection carries a container filter worth a proxy of its own."""
    if not conn:
        return False
    return bool((conn.get("read_list") or "").strip()
                or (conn.get("write_list") or "").strip()
                or conn.get("can_create"))


def sock_conn_path(cfg, conn_id):
    return os.path.join(os.path.dirname(cfg["socket_path"]), f"{SUFFIX}-{conn_id}")


def podman_conn_path(cfg, conn_id):
    return os.path.join(os.path.dirname(cfg["socket_path"]), f"{PODMAN_SUFFIX}-{conn_id}")


def sock_for(cfg, api, conn=None):
    """Which proxy socket the sandbox should bind for this run.

    No filter -> the shared proxy path (the caller fail-closes to the mask when it does not
    exist). Filter -> a per-connection proxy, created on demand and cached; None when it cannot
    start (same fail-closed rule). control.py drops the cache when the page edits the lists."""
    shared = sock_path(cfg) if api == "docker" else podman_sock_path(cfg)
    if not _filtered(conn):
        return shared
    key = (api, conn.get("id"))
    # issue 67: the create-time bind allowlist is the writable-paths list PLUS what a granted
    # privilege request added for this connection - a created container may bind-mount exactly
    # the folders its caller may write to.
    roots = list(cfg.get("writable_paths") or ()) + db.conn_extra_writable(conn)
    with _PER_LOCK:
        if key in _PER_CONN:
            return _PER_CONN[key].path
        try:
            if api == "podman":
                if not os.path.exists(PODMAN_SOCK):
                    return None
                p = Proxy(podman_conn_path(cfg, conn["id"]), PODMAN_SOCK,
                          allowed=PODMAN_ALLOWED_PATH, name=f"podman-{conn.get('name', key[1])}",
                          filt=ContainerFilter("podman", PODMAN_SOCK, conn.get("read_list"),
                                               conn.get("write_list"), conn.get("can_create"),
                                               PODMAN_ALLOWED_PATH,
                                               bind_roots=roots))
            else:
                p = Proxy(sock_conn_path(cfg, conn["id"]), TARGET_SOCK,
                          name=f"docker-{conn.get('name', key[1])}",
                          filt=ContainerFilter("docker", TARGET_SOCK, conn.get("read_list"),
                                               conn.get("write_list"), conn.get("can_create"),
                                               ALLOWED_PATH,
                                               bind_roots=roots))
        except OSError as e:
            print(f"[{api}-ro] cannot start the per-connection proxy for {conn.get('name')}: {e}",
                  file=sys.stderr)
            return None
        _PER_CONN[key] = p
        # pin the baseline now, not at the first request (see _warm_baseline)
        _warm_baseline(p.filter)
        print(f"[{api}-ro] per-connection proxy for '{conn.get('name')}' on {p.path}")
        return p.path


def close_for_connection(conn_id):
    """Drop the cached per-connection proxies of one registration: the page just changed its
    lists, and the next command must get proxies built from the new ones."""
    with _PER_LOCK:
        for key in [k for k in _PER_CONN if k[1] == conn_id]:
            _PER_CONN.pop(key).close()


def close_all_connections():
    """Issue 64: drop EVERY cached per-connection proxy - the writable paths changed on the
    settings page, and the per-connection filters carry their own copy of the bind allowlist."""
    with _PER_LOCK:
        for key in list(_PER_CONN):
            _PER_CONN.pop(key).close()


# ===== issue 52 UI: the system-wide container policy =====

_SHARED = {}          # api -> the shared Proxy, set by serve()/serve_podman()


def _warm_baseline(filt):
    """Pin the "existed already" baseline NOW (live bug, 2026-12-12): the baseline is captured on
    the first map call, and when that happens late - after the model already created its container
    - the new one counts as pre-existing and loses its full access (measured: the operator's
    create test 404'd on its own container). Warming at filter build time (daemon start, policy
    change, per-connection creation) makes "new" mean what the operator meant. Best effort in a
    thread: a dead daemon simply leaves the baseline to the lazy path. Returns the thread so a
    test can join it."""
    t = threading.Thread(target=filt.container_map, daemon=True)
    t.start()
    return t


def apply_policy(policy, bind_roots=None):
    """(Re)build the filter of the SHARED proxies from the system container policy: the page's
    Docker section, per-container hidden/read/read-write decisions + the create flag. The
    decisions are keyed by full container id; "rw" entries go to the write list as ids, which
    _match() accepts. Issue 54: the default is read-write (default_rw=True) - a container with no
    decision is fully operable; explicit read/hidden decisions win. Connections with their own
    lists (issue 52) are unaffected: their proxies carry their own filter. Issue 64: bind_roots
    is the writable-paths list the create filter allows bind-mounts from."""
    decisions = (policy or {}).get("decisions") or {}
    hidden = [cid for cid, d in decisions.items() if d == "hidden"]
    ro = [cid for cid, d in decisions.items() if d == "read"]
    write = [cid for cid, d in decisions.items() if d == "rw"]
    create = bool((policy or {}).get("create"))
    for api, p in list(_SHARED.items()):
        target = PODMAN_SOCK if api == "podman" else TARGET_SOCK
        allowed = PODMAN_ALLOWED_PATH if api == "podman" else ALLOWED_PATH
        old = p.filter
        # issue 54: the system policy's default is read-write; explicit read/hidden decisions win,
        # the rw list is kept for compatibility (it matches the default anyway)
        p.filter = ContainerFilter(api, target, "", write, create, allowed, hidden=hidden,
                                   ro=ro, default_rw=True, bind_roots=bind_roots)
        if old is not None:
            # a policy edit must not revoke the rights of containers the model already created
            # this session - the operator's rule is that they are usable right away
            p.filter.created_ids = set(old.created_ids)
        _warm_baseline(p.filter)


def list_containers(docker_sock=TARGET_SOCK, podman_sock=PODMAN_SOCK):
    """What the daemons run right now, for the page's container list: {api: [{id, names,
    project}]} plus an "errors" dict: WHY an api came back empty (no socket, unreachable,
    unparseable answer). The page shows that reason instead of a generic "nothing found", and
    the daemon log carries it too."""
    out = {}
    errors = {}
    for api, sock in (("docker", docker_sock), ("podman", podman_sock)):
        if api == "podman":
            list_path = "/v4.0/libpod/containers/json?all=1"
        else:
            # negotiate like the filter does: a fixed old version is refused by newer daemons
            ver = _docker_ver(sock)
            list_path = f"/v{ver or '1.41'}/containers/json?all=1"
        items = []
        if not os.path.exists(sock):
            errors[api] = f"no socket at {sock}"
        else:
            status, body = _raw_get_full(sock, list_path)
            if body is None:
                errors[api] = f"cannot query {sock}"
            elif not status.startswith("HTTP/1.1 2"):
                # the daemon answered, but not with a list: show what it said
                errors[api] = f"{sock} answered {status or 'nothing'}: {_snippet(body)}"
            else:
                try:
                    for it in json.loads(body) or []:
                        items.append({
                            "id": it.get("Id", ""),
                            "names": [n.lstrip("/") for n in it.get("Names") or []],
                            "project": (it.get("Labels") or {}).get(COMPOSE_LABEL[api], ""),
                        })
                except Exception:
                    errors[api] = f"unparseable answer from {sock}: {_snippet(body)}"
        out[api] = items
    if errors:
        print(f"[docker-ro] container_list: {errors}", file=sys.stderr)
    out["errors"] = errors
    return out