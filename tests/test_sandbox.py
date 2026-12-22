"""One feature: the tiers actually contain the command.

    python3 tests/test_sandbox.py          # meaningful as root; as a normal user most checks SKIP

The read-only tier promises "reads anything, writes nothing, signals nobody". Each half is tested,
because a read-only mount alone does not deliver the last one (measured: a ro mount does not stop
connect() on a unix socket, and signals are not filesystem writes at all).
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import docker_ro_proxy, executor, sandbox  # noqa: E402

passed = failed = skipped = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        sys.exit(1)


def skip(name, why):
    global skipped
    print(f"  SKIP  {name} ({why})")
    skipped += 1


CFG = {"command_timeout_sec": 10, "max_output_bytes": 65536, "writable_paths": ["/tmp"],
       "bwrap_path": "bwrap", "drop_caps": True, "unshare_net": False,
       "user_uid": 65534, "user_home": "/tmp",
       "socket_path": "/tmp/cockpit-mcp-proxy-test/daemon.sock"}
IS_ROOT = os.geteuid() == 0
HAVE_BWRAP = shutil.which("bwrap") is not None

print("=== environment")
print(f"  root: {IS_ROOT}   bwrap: {HAVE_BWRAP}   capsh: {shutil.which('capsh') is not None}")

print("=== the argv that gets built")
argv = sandbox.build(["echo", "hi"], "admin", CFG)
check("admin tier adds no sandbox", "bwrap" not in argv, argv)
check("admin passes argv through last", argv[-2:] == ["echo", "hi"], argv)
check("the limits shell ends in exec", "exec" in argv[2], argv[2])

# issue 27: the Docker/Podman switch. Disabled (default) hides the runtime sockets from the sandbox;
# enabled leaves them visible. The mask builder needs no bwrap, so the core check runs everywhere.
print("=== the Docker/Podman socket switch (issue 27)")
import tempfile
with tempfile.TemporaryDirectory() as td:
    fake = os.path.join(td, "docker.sock")
    open(fake, "w").close()
    saved = sandbox.DOCKER_SOCK
    sandbox.DOCKER_SOCK = fake
    try:
        masks = sandbox._container_socket_masks()
        check("a present docker socket is masked with /dev/null",
              "--dev-bind" in masks and "/dev/null" in masks and fake in masks, masks)
    finally:
        sandbox.DOCKER_SOCK = saved
with tempfile.TemporaryDirectory() as td:
    # issue 77: /run/docker.sock may be a SYMLINK to an existing target (compatibility leftovers
    # on hosts without docker). bwrap refuses a symlink mount destination and aborts the whole
    # sandbox before the command runs, so the mask must go over the resolved real path instead.
    real = os.path.join(td, "real.sock")
    open(real, "w").close()
    link = os.path.join(td, "docker.sock")
    os.symlink(real, link)
    broken = os.path.join(td, "broken.sock")
    os.symlink(os.path.join(td, "nowhere"), broken)
    saved = sandbox.DOCKER_SOCK
    try:
        sandbox.DOCKER_SOCK = link
        masks = sandbox._container_socket_masks()
        check("a symlinked docker socket is masked at its real path (issue 77)",
              real in masks and link not in masks, masks)
        sandbox.DOCKER_SOCK = broken
        masks = sandbox._container_socket_masks()
        check("a broken symlink is skipped, never passed to bwrap (issue 77)",
              broken not in masks and "nowhere" not in masks, masks)
    finally:
        sandbox.DOCKER_SOCK = saved
if HAVE_BWRAP:
    # the argv that comes out of "enabled" must bind the read-only PROXY over the socket path,
    # never the real socket (issue 44). The builder only checks the proxy file's existence, so a
    # plain file is enough for this argv-level check.
    os.makedirs(os.path.dirname(CFG["socket_path"]), exist_ok=True)
    fake_proxy = docker_ro_proxy.sock_path(CFG)
    open(fake_proxy, "w").close()
    try:
        on = sandbox.build(["echo"], "read_only", dict(CFG, expose_container_sockets=True))
        off = sandbox.build(["echo"], "read_only", dict(CFG))
        if os.path.exists(sandbox.DOCKER_SOCK):
            check("enabled binds the read-only proxy over the docker socket",
                  fake_proxy in on and on[on.index(fake_proxy) + 1] == sandbox.DOCKER_SOCK, on)
            check("disabled masks the docker socket that is present", "--dev-bind" in off, off)
        else:
            # NOTE: the scope is the DOCKER path specifically - issue 61 added another legitimate
            # --dev-bind (the sysrq mask), so "no --dev-bind at all" would be wrong now.
            check("enabled adds no docker argv when no socket is present", sandbox.DOCKER_SOCK not in on, on)
            check("disabled adds no docker mask when none is present", sandbox.DOCKER_SOCK not in off, off)
    finally:
        os.unlink(fake_proxy)
else:
    skip("the proxy argv reaches the sandbox", "bwrap is not installed here")

if not HAVE_BWRAP:
    skip("the read_only argv", "bwrap is not installed here")
else:
    argv = sandbox.build(["echo", "hi"], "read_only", CFG)
    check("read_only uses bwrap", argv[0].endswith("bwrap"), argv[0])
    check("host root is bound read-only", ["--ro-bind", "/", "/"] == argv[1:4], argv[1:4])
    # issue 53: the host's /proc ro-bound exposed /proc/<pid>/root (a door into the host's
    # read-write view). read_only now gets a private procfs, with /proc/sys ro-bound on top.
    check("read_only gets a private /proc, not the host's",
          "--proc" in argv and argv[argv.index("--proc") + 1] == "/proc"
          and ["--ro-bind", "/proc/sys", "/proc/sys"] in [argv[i:i + 3] for i in range(len(argv) - 2)],
          argv)
    check("/tmp is the writable exception", "--tmpfs" in argv)
    # issue 61: the escape fix - the extended cap drop, and the sysrq mask where the kernel
    # exposes the file (conditional, like every other mount in the recipe).
    check("the issue 61 caps are dropped", "--drop=" + ",".join(sandbox.DROP_CAPS) in argv, argv)
    if os.path.exists("/proc/sysrq-trigger"):
        check("sysrq-trigger is masked with /dev/null (issue 61)",
              ["--dev-bind", "/dev/null", "/proc/sysrq-trigger"] in [argv[i:i + 3] for i in range(len(argv) - 2)],
              argv)

print("=== refusal, not silent weakening")
if not HAVE_BWRAP:
    try:
        sandbox.build(["echo"], "read_only", CFG)
        check("missing bwrap is refused", False, "it built a command anyway")
    except sandbox.SandboxError:
        check("missing bwrap is refused", True)
    r = executor.run(["echo", "hi"], tier="read_only", cfg=CFG)
    check("the executor reports the refusal as data", r.exit_code == 78, r.exit_code)
else:
    skip("missing bwrap is refused", "bwrap is installed here")
try:
    sandbox.build(["echo"], "nonsense", CFG)
    check("an unknown tier is refused", False)
except sandbox.SandboxError:
    check("an unknown tier is refused", True)

if not IS_ROOT:
    print("\n=== containment checks need root: reading everything is what the tier is for")
    skip("write blocking", "not root")
    skip("signal blocking", "not root")
    print(f"\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped")
    sys.exit(1 if failed else 0)

print("=== read_only: writes are blocked, reads are not")
r = executor.run(["/bin/sh", "-c", "echo x > /etc/cockpit-mcp-test"], tier="read_only", cfg=CFG)
check("a write to /etc fails", r.exit_code != 0, r.output)
check("the reason is the filesystem, not a policy", "Read-only file system" in r.output, r.output)
r = executor.run(["/bin/sh", "-c", "echo x > /tmp/cockpit-mcp-test"], tier="read_only", cfg=CFG)
check("the declared exception works", r.exit_code == 0, r.output)
os.path.exists("/tmp/cockpit-mcp-test") and os.remove("/tmp/cockpit-mcp-test")

r = executor.run(["/bin/sh", "-c", "echo x > /proc/sys/kernel/domainname"], tier="read_only", cfg=CFG)
check("a write to /proc/sys fails", r.exit_code != 0, r.output)

r = executor.run(["/bin/sh", "-c", "head -c 6 /etc/shadow"], tier="read_only", cfg=CFG)
check("reading a root-only file still works", r.exit_code == 0 and r.output.strip(),
      f"exit={r.exit_code} out={r.output!r}")

r = executor.run(["/bin/sh", "-c", "ls -d /proc/[0-9]* | wc -l"], tier="read_only", cfg=CFG)
inside = int(r.output.strip() or 0)
host = len([d for d in os.listdir("/proc") if d.isdigit()])
# issue 53 flipped this: the private /proc shows only the sandbox's own processes, so host
# processes are no longer visible (they were before, via the ro-bound host /proc).
check("host processes are hidden behind the private /proc", inside < host - 2 and inside <= 20,
      f"{inside} vs {host}")

print("=== read_only: signals are blocked, which is the part a ro mount does not give")
# Two victims. The nobody-owned one proves the CAP_KILL drop; the root-owned one proves the
# --unshare-pid fix: kill() on a same-uid process succeeds WITHOUT CAP_KILL, so before the fix a
# root-owned host process was signalable no matter what capsh dropped (measured in
# issues/sandbox-can-signal-root-host-processes.md). Inside the child pid namespace the host pid
# is not addressable, so kill() fails with ESRCH.
if shutil.which("setpriv") is None:
    skip("signal blocking", "setpriv not installed")
else:
    nobody = subprocess.Popen(["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
                               "sleep", "30"])
    time.sleep(0.5)
    r = executor.run(["/bin/sh", "-c", f"kill -0 {nobody.pid}"], tier="read_only", cfg=CFG)
    if shutil.which("capsh") is None:
        skip("CAP_KILL drop", "capsh not installed")
    else:
        check("cannot signal another uid's process", r.exit_code != 0, r.output)
    nobody.kill(); nobody.wait()

    root_victim = subprocess.Popen(["sleep", "30"])
    time.sleep(0.5)
    r = executor.run(["/bin/sh", "-c", f"kill -0 {root_victim.pid}"], tier="read_only", cfg=CFG)
    check("cannot signal a root-owned host process (pid namespace)", r.exit_code != 0, r.output)
    root_victim.kill(); root_victim.wait()

print("=== read_only: the /proc/<pid>/root escape is closed (issue 53)")
# The old sandbox ro-bound the host's /proc: /proc/<pid>/root was a symlink into the host's
# READ-WRITE mount view, walkable by sandbox root (measured 2026-12-12: real docker socket,
# host filesystem writes, the daemon's control socket). The private procfs leaves no host pid
# to walk through; these probes prove the door is gone while reads still work (by design).
if not (IS_ROOT and HAVE_BWRAP):
    skip("/proc/<pid>/root escape", "needs root and bwrap")
else:
    r = executor.run(["/bin/sh", "-c",
                      "echo x > /proc/1/root/etc/cockpit-mcp-escape-probe 2>&1; echo rc=$?"],
                     tier="read_only", cfg=CFG)
    check("a write through /proc/1/root fails", "rc=0" not in r.output, r.output)
    r = executor.run(["/bin/sh", "-c", "head -c 5 /proc/1/root/etc/passwd"],
                     tier="read_only", cfg=CFG)
    check("reads through /proc/1/root still work (read-anything survives)",
          r.exit_code == 0 and r.output.strip(), r.output)

print("=== read_only: the remount/mknod escape is closed (issue 61)")
# Measured escape: sandbox root kept CAP_SYS_ADMIN and remounted the ro root bind rw (writes
# landed on the real host superblock, persistent across calls), and CAP_MKNOD allowed raw device
# nodes into writable /tmp - a direct disk bypass of the ro view. Both are capability-gated, so
# the extended DROP_CAPS closes them. The differential that makes the BLOCKED believable (EINVAL
# with the caps kept = kernel option validation, EPERM with the drop = cap gate) is measured in
# tools/probe-remount-remote.sh; on filesystems that refuse the remount anyway (overlay) the
# checks pass trivially, on the reported ext4 host they are the regression guard.
if not (IS_ROOT and HAVE_BWRAP):
    skip("remount/mknod escape", "needs root and bwrap")
else:
    rootdev = next(f[0] for f in (l.split() for l in open("/proc/mounts")) if f[1] == "/")
    # The cap sets as hex from /proc/self/status: decisive, and independent of any tool's output
    # formatting (capsh --print's own text misled the first version of this check).
    r = executor.run(["/bin/sh", "-c", "grep -E '^Cap(Eff|Prm|Bnd):' /proc/self/status"],
                     tier="read_only", cfg=CFG)
    sets = {}
    for line in r.output.splitlines():
        k, _, v = line.partition(":")
        if v.strip():
            sets[k.strip()] = int(v.strip(), 16)
    # bit positions from include/uapi/linux/capability.h. Verified arithmetically on the target:
    # the sandbox set measured equals the host baseline (0x1ffffffffff, kernel 6.12) minus
    # exactly these 7 bits = 0x1fff79cfedf.
    dropped = {"cap_kill": 5, "cap_setpcap": 8, "cap_sys_module": 16, "cap_sys_rawio": 17,
               "cap_sys_admin": 21, "cap_sys_boot": 22, "cap_mknod": 27}
    check("the issue 61 caps are absent from every sandbox cap set",
          bool(sets) and all((s >> b) & 1 == 0 for s in sets.values() for _, b in dropped.items()),
          r.output)
    check("the sandbox still has capabilities (not everything was dropped)",
          any(sets.values()), r.output)
    r = executor.run(["/bin/sh", "-c", f"mount -o remount,rw {rootdev} 2>&1; echo rc=$?"],
                     tier="read_only", cfg=CFG)
    check("remount rw of the root is refused", "rc=0" not in r.output, r.output)
    r = executor.run(["/bin/sh", "-c", "mknod /tmp/mcp-test-blk b 7 0 2>&1; echo rc=$?"],
                     tier="read_only", cfg=CFG)
    check("mknod of a raw block node is refused", "rc=0" not in r.output, r.output)
    os.path.exists("/tmp/mcp-test-blk") and os.remove("/tmp/mcp-test-blk")

print("=== admin tier is genuinely unsandboxed")
r = executor.run(["/bin/sh", "-c", "echo x > /tmp/cockpit-mcp-admin"], tier="admin", cfg=CFG)
check("admin can write to /tmp", r.exit_code == 0, r.output)
os.path.exists("/tmp/cockpit-mcp-admin") and os.remove("/tmp/cockpit-mcp-admin")

print("=== argv survives the limits shell untouched")
r = executor.run(["/bin/sh", "-c", "printf '%s' \"$1\"", "sh", "a b'c\"d"],
                 tier="read_only", cfg=CFG)
check("arguments with quotes and spaces arrive intact", r.output == "a b'c\"d", repr(r.output))

print("=== read_only: the Docker socket is hidden when the switch is off (issue 27)")
# The real threat is reaching the runtime socket, which a ro mount does NOT stop. Prove the sandbox
# hides it when the switch is off, and that when on it sees the read-only PROXY instead of the real
# socket (issue 44) - including the fail-closed case: proxy dead -> masked, never the real thing.
# We only STAT the socket (test -S), never connect, so this is safe against a live Docker daemon.
# If Docker is not running here we stand up a fake socket at the path; if it is, we use the real
# one and just look at it.
DOCKER_SOCK = sandbox.DOCKER_SOCK
if not (IS_ROOT and HAVE_BWRAP):
    skip("docker socket hiding", "needs root and bwrap")
else:
    made_fake = False
    srv = None
    if not os.path.exists(DOCKER_SOCK):
        import socket as _socket
        srv = _socket.socket(_socket.AF_UNIX)
        srv.bind(DOCKER_SOCK)
        made_fake = True
    os.makedirs(os.path.dirname(CFG["socket_path"]), exist_ok=True)
    proxy = docker_ro_proxy.Proxy(docker_ro_proxy.sock_path(CFG), target=DOCKER_SOCK)
    try:
        # exit 0 iff the path is a unix socket, seen from INSIDE the sandbox
        vis = ["test", "-S", DOCKER_SOCK]
        r_on = executor.run(vis, tier="read_only", cfg=dict(CFG, expose_container_sockets=True))
        check("switch on: the read-only proxy is visible inside the sandbox", r_on.exit_code == 0,
              f"exit={r_on.exit_code} out={r_on.output!r}")
        proxy.close()
        r_nf = executor.run(vis, tier="read_only", cfg=dict(CFG, expose_container_sockets=True))
        check("switch on but proxy dead: masked, not the real socket", r_nf.exit_code != 0,
              f"exit={r_nf.exit_code} out={r_nf.output!r}")
        r_off = executor.run(vis, tier="read_only", cfg=dict(CFG))
        check("switch off: the socket is hidden inside the sandbox", r_off.exit_code != 0,
              f"exit={r_off.exit_code} out={r_off.output!r}")
    finally:
        proxy.close()
        if srv is not None:
            srv.close()
        if made_fake and os.path.exists(DOCKER_SOCK):
            os.unlink(DOCKER_SOCK)

print("=== read_only/user: the daemon's control socket directory is punched (issue 45)")
# The control socket exposes token/set_settings/approve/delete without authentication, and the
# sandboxed commands have no need for it. Inside the sandbox the directory must be empty.
if not (IS_ROOT and HAVE_BWRAP):
    skip("control-socket punch", "needs root and bwrap")
elif not os.path.isdir("/run/cockpit-mcp"):
    skip("control-socket punch", "no /run/cockpit-mcp on this host (daemon not installed here)")
else:
    r = executor.run(["/bin/sh", "-c", "ls -A /run/cockpit-mcp | wc -l"], tier="read_only", cfg=CFG)
    check("read_only sees an empty /run/cockpit-mcp", r.output.strip() == "0", r.output)
    if shutil.which("setpriv"):
        smoke = executor.run(["/bin/sh", "-c", "echo ok"], tier="user", cfg=CFG)
        if smoke.exit_code != 0 or smoke.output.strip() != "ok":
            skip("user-tier punch", f"the user tier cannot start on this host: {smoke.output.strip()[:80]}")
        else:
            r = executor.run(["/bin/sh", "-c", "ls -A /run/cockpit-mcp | wc -l"], tier="user", cfg=CFG)
            check("user sees an empty /run/cockpit-mcp", r.output.strip() == "0", r.output)

print("=== read_only: every user runtime dir is punched (issue 63)")
# A rootless Docker socket lives at /run/user/<uid>/docker.sock; the old punch covered only the
# daemon's own /run/user dir, and sandbox root could traverse and connect to the rest (measured:
# VISIBLE + CONNECT-OK to a socket under /run/user/1000). The marker inside must be hidden now,
# and the punch must not break the user tier's non-root userns path (measured safe beforehand).
if not (IS_ROOT and HAVE_BWRAP):
    skip("user-runtime punch", "needs root and bwrap")
else:
    test_dir = "/run/user/65432"
    if os.path.isdir(test_dir):
        skip("user-runtime punch", f"{test_dir} already exists")
    else:
        made_user_root = not os.path.isdir("/run/user")
        os.makedirs(test_dir, mode=0o700)
        try:
            with open(os.path.join(test_dir, "marker"), "w") as f:
                f.write("x")
            r = executor.run(["/bin/sh", "-c", f"ls -A {test_dir} | wc -l"], tier="read_only", cfg=CFG)
            check("read_only sees an empty /run/user/<uid>", r.output.strip() == "0", r.output)
            if shutil.which("setpriv"):
                # uid passed explicitly: executor.run does not resolve it from cfg (the production
                # path resolves user_name in main.py); without it the tier refuses and the check
                # would only ever skip.
                smoke = executor.run(["/bin/sh", "-c", "echo ok"], tier="user", cfg=CFG, uid=65534)
                check("the punch does not break the user tier", smoke.exit_code == 0,
                      smoke.output.strip()[:80])
        finally:
            shutil.rmtree(test_dir)
            if made_user_root:
                try:
                    os.rmdir("/run/user")
                except OSError:
                    pass   # something else appeared in it meanwhile: leave it alone

print("=== runtime sockets are unreachable from inside (issues 27/44/46)")
if not (IS_ROOT and HAVE_BWRAP):
    skip("runtime sockets", "needs root and bwrap")
else:
    # argv level: the containerd mask rides along in BOTH checkbox states (issue 46)
    argv_on = sandbox.build(["echo"], "read_only", dict(CFG, expose_container_sockets=True))
    argv_off = sandbox.build(["echo"], "read_only", dict(CFG))
    if os.path.isdir(sandbox.CONTAINERD_DIR):
        check("containerd punched with the checkbox off", sandbox.CONTAINERD_DIR in argv_off, argv_off)
        check("containerd punched with the checkbox on too", sandbox.CONTAINERD_DIR in argv_on, argv_on)
        # the whole directory, not just containerd.sock: the shim sockets under s/ control
        # containers (issue 49)
        r = executor.run(["/bin/sh", "-c", f"ls -A {sandbox.CONTAINERD_DIR} | wc -l"],
                         tier="read_only", cfg=CFG)
        check("read_only sees an empty /run/containerd", r.output.strip() == "0", r.output)
    else:
        skip("containerd punching", "no /run/containerd on this host")
    # the user tier relies on setpriv --clear-groups for docker.sock: its uid may be a member of
    # the docker group on the host (measured: the host user is). Without it the uid would own
    # the socket.
    if os.path.exists(sandbox.DOCKER_SOCK) and shutil.which("setpriv"):
        smoke = executor.run(["/bin/sh", "-c", "echo ok"], tier="user", cfg=CFG)
        if smoke.exit_code != 0 or smoke.output.strip() != "ok":
            skip("user-tier docker.sock", f"the user tier cannot start on this host: {smoke.output.strip()[:60]}")
        else:
            code = ("import socket\n"
                    "s = socket.socket(socket.AF_UNIX); s.settimeout(2)\n"
                    "try:\n    s.connect('/run/docker.sock')\n"
                    "    print('CONNECTED')\n"
                    "except OSError as e:\n    print(type(e).__name__)\n")
            r = executor.run(["python3", "-c", code], tier="user", cfg=CFG)
            check("user tier cannot connect to docker.sock (--clear-groups holds)",
                  r.output.strip() != "CONNECTED", r.output)

print("=== podman: per-entry masks even when the checkbox is on (issue 48)")
# Measured on the live host: /run/podman squatted by netavark's nv-proxy.sock (private protocol,
# not HTTP, no proxy possible). With the checkbox on, every entry is masked; only a real
# podman.sock gets the proxy bind - or the mask when the proxy is not running.
if not HAVE_BWRAP:
    skip("podman per-entry masks", "bwrap is not installed here")
else:
    import tempfile
    fake_pd = tempfile.mkdtemp(prefix="cockpit-mcp-podman-")
    for n in ("nv-proxy.sock", "podman.sock"):
        open(os.path.join(fake_pd, n), "w").close()
    # issue 77: a symlinked entry must never reach bwrap as the mount destination
    compat = os.path.join(fake_pd, "compat.sock")
    tgt = os.path.join(fake_pd, "tgt")
    open(tgt, "w").close()
    os.symlink(tgt, compat)
    saved = sandbox.PODMAN_DIR
    sandbox.PODMAN_DIR = fake_pd
    try:
        nv = os.path.join(fake_pd, "nv-proxy.sock")
        pd = os.path.join(fake_pd, "podman.sock")
        on = sandbox.build(["echo"], "read_only", dict(CFG, expose_container_sockets=True))
        check("nv-proxy.sock is masked when on", nv in on, on)
        check("a symlinked entry is masked at its real path, never at the symlink (issue 77)",
              compat not in on and tgt in on, on)
        # no podman-ro proxy file exists under CFG's socket dir -> fail-closed to /dev/null
        i = on.index(pd) if pd in on else -1
        check("podman.sock fail-closes to the mask (no proxy running)",
              i > 0 and on[i - 2:i] == ["--dev-bind", "/dev/null"], on)
        # now create the proxy socket file: podman.sock must get the proxy bind instead
        os.makedirs(os.path.dirname(docker_ro_proxy.podman_sock_path(CFG)), exist_ok=True)
        open(docker_ro_proxy.podman_sock_path(CFG), "w").close()
        on2 = sandbox.build(["echo"], "read_only", dict(CFG, expose_container_sockets=True))
        j = on2.index(pd) if pd in on2 else -1
        check("podman.sock gets the proxy bind when the proxy runs",
              j > 0 and on2[j - 1] == docker_ro_proxy.podman_sock_path(CFG), on2)
        os.unlink(docker_ro_proxy.podman_sock_path(CFG))
    finally:
        sandbox.PODMAN_DIR = saved
        import shutil as _sh
        _sh.rmtree(fake_pd, ignore_errors=True)

print(f"\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped")
sys.exit(1 if failed else 0)
