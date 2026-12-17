"""Turn a tier into the argv that actually contains the command.

The argument list here is not guesswork: every option was measured on a real host, and two of them
exist because a plausible alternative was proven unsafe. See ANALYSIS-sandbox-and-transport.md
§2.4. In short:

  --ro-bind / /          the host's own root, read-only. Writes fail with EROFS from the kernel.
  --proc /proc           a PRIVATE procfs (read_only only): shows just the sandbox's own processes.
                         The host's /proc ro-bound used to live here, for an "exact view" of the
                         host - but it exposed /proc/<pid>/root, a door into the host's READ-WRITE
                         view that sandbox root could walk through (measured escape, issue 53: real
                         docker socket, host filesystem writes, the daemon's control socket).
  --ro-bind /proc/sys /proc/sys
                         on top of the private proc: a fresh procfs ALONE lets root write the host's
                         sysctl (measured, ANALYSIS §2.4); the ro bind closes that hole again.
  --dev /dev             minimal /dev, so there is no block device to write raw to.
  --tmpfs /tmp           the writable exception.
  --unshare-pid          the tier runs as real root, and kill() on a same-uid process needs no
                         CAP_KILL: without this, sandbox root could signal any root-owned host
                         process (measured, see issues/sandbox-can-signal-root-host-processes.md).
                         A child pid namespace makes every host pid unaddressable; together with
                         the private /proc above, host processes are neither signalable nor visible
                         from inside. The old "exact view" is the price of closing issue 53 - the
                         sandbox's own processes are still visible from the HOST side either way.
  --tmpfs /run/dbus      hides the system bus. Required because a read-only mount does NOT stop
                         connect() on a unix socket - measured. Must be conditional: bwrap aborts
                         the whole sandbox if the mountpoint does not exist.

Nothing here classifies commands. Containment comes from the mount view, not from judging what the
model asked for, because a shell is Turing-complete and no allowlist survives `less !sh`.
"""
import glob
import os
import shlex
import shutil
import sys

from . import db, docker_ro_proxy

# Live interfaces rather than files. A read-only mount has been shown not to stop unix socket
# connect(), so the system bus has to be hidden, not merely made read-only.
# /run/cockpit-mcp (issue 45): the daemon's control socket exposes the Bearer token, set_settings,
# approve/reject and delete WITHOUT authentication, and docker-ro.sock sits in the same directory.
# The sandboxed commands have no legitimate need for it; the page connects from the host side.
HIDE_SOCKETS = ("/run/dbus", "/run/cockpit-mcp")

# The capability that lets root signal any process. Dropping it costs nothing: reads need
# CAP_DAC_READ_SEARCH, which stays. Measured in issue 07.
# Issue 61 extended the list after a reported escape: sandbox root could REMOUNT the ro root
# bind rw (the per-mount ro flag is not a lock without a user ns, and CAP_SYS_ADMIN was kept),
# and could mknod raw device nodes into writable /tmp - a direct disk bypass of the ro view.
# Measured on the target (tools/probe-remount-remote.sh): with the extended drop every mount
# and mknod attempt dies EPERM while reads, /tmp writes and kills still pass. cap_sys_module
# (insmod = kernel code execution), cap_setpcap (re-adding dropped caps), cap_sys_rawio (port
# I/O) and cap_sys_boot (reboot) go with them - same family, no legitimate need. The user tier
# needs none of this: setpriv drops to a non-root uid, which loses all capabilities anyway.
DROP_CAPS = ("cap_kill", "cap_sys_admin", "cap_sys_module", "cap_setpcap",
             "cap_mknod", "cap_sys_rawio", "cap_sys_boot")

# Container runtime sockets (issue 27). A read-only mount does not stop connect() on a unix socket,
# so unless the operator enabled them on the page they are REMOVED from the sandbox: otherwise a
# read-only command could talk to the runtime API and escape via a container running as root.
# Docker is a socket FILE (masked with /dev/null, flatpak's trick); Podman is a directory (empty
# tmpfs punch, the proven /run/dbus trick); rootless podman lives under each user's /run/user/<uid>.
DOCKER_SOCK = "/run/docker.sock"
PODMAN_DIR = "/run/podman"
PODMAN_USER_GLOB = "/run/user/*/podman"
# issue 46/49: dockerd runs on containerd, and the WHOLE directory is dangerous: beside
# containerd.sock it holds per-container SHIM task sockets under s/ (ttrpc - a shim socket
# controls its container), measured connectable from the sandbox as root. So the entire directory
# is punched, not just the main socket. No proxy exists for containerd and none is planned: its
# API cannot be filtered like Docker's HTTP API, and full containerd control would be worse.
CONTAINERD_DIR = "/run/containerd"


def _mask_dest(path):
    """The mount destination for a mask, symlink-safe. Returns None when there is nothing to mask.

    Issue 77: bwrap lstat()s the mount destination and REFUSES a symlink there ("Can't mount on
    symlink destination"), aborting the whole sandbox before the command runs. Measured on a host
    whose /run/docker.sock was a compatibility symlink (no docker installed): every sandboxed
    command died on that one argv entry. So when the destination is a symlink, mount over its REAL
    path instead - the sandbox ro-binds / in full, so the target is visible inside too, and
    connect() through the original symlink still lands on the mask. None for a broken symlink:
    there is nothing to hide, connect() through it fails with ENOENT anyway.
    """
    if not os.path.islink(path):
        return path
    real = os.path.realpath(path)
    return real if os.path.exists(real) else None


def _container_socket_masks():
    """bwrap argv that hides the Docker/Podman sockets, for the paths that exist. Returns [].

    Conditional on existence because bwrap aborts the whole sandbox if a mountpoint is missing.
    """
    out = []
    if os.path.exists(DOCKER_SOCK):
        # a file, not a directory: tmpfs cannot cover it, so bind the null device over it.
        # The destination may be a symlink (issue 77): mask the real path it resolves to.
        dest = _mask_dest(DOCKER_SOCK)
        if dest:
            out += ["--dev-bind", "/dev/null", dest]
    if os.path.isdir(PODMAN_DIR):
        dest = _mask_dest(PODMAN_DIR)
        if dest:
            out += ["--tmpfs", dest]
    for d in glob.glob(PODMAN_USER_GLOB):
        if os.path.isdir(d):
            dest = _mask_dest(d)
            if dest:
                out += ["--tmpfs", dest]
    return out


def _podman_masks(cfg, conn=None):
    """bwrap argv for /run/podman when the checkbox is ON (issue 48).

    Exposing the directory raw was measured to hand over whatever squats in it: on the live host
    that was netavark's nv-proxy.sock, a systemd socket with a private (non-HTTP) protocol that
    no proxy can filter. So every entry is masked - tmpfs for dirs, /dev/null for files and
    sockets, the proven tricks - with ONE exception: a real podman service socket gets the
    read-only proxy, or the mask when the proxy is not running (fail-closed, like Docker).
    Rootless podman dirs stay punched whole: per-user services are out of scope for the proxy.
    issue 52: conn may carry a container filter, in which case sock_for() hands a per-connection
    proxy (created on demand) instead of the shared one.
    """
    out = []
    ro = docker_ro_proxy.sock_for(cfg, "podman", conn)
    svc_name = os.path.basename(docker_ro_proxy.PODMAN_SOCK)
    for d in [PODMAN_DIR] + sorted(glob.glob(PODMAN_USER_GLOB)):
        if not os.path.isdir(d):
            continue
        if d != PODMAN_DIR:
            out += ["--tmpfs", d]
            continue
        for name in sorted(os.listdir(d)):
            p = os.path.join(d, name)
            # issue 77: an entry may be a symlink (to a file or a dir); bwrap refuses a symlink
            # destination, so every mask goes over the resolved real path. A broken symlink is
            # skipped: nothing to hide, connect() through it fails with ENOENT anyway.
            dest = _mask_dest(p)
            if dest is None:
                continue
            if name == svc_name:
                if os.path.exists(ro):
                    out += ["--dev-bind", ro, dest]
                else:
                    out += ["--dev-bind", "/dev/null", dest]
            elif os.path.isdir(p):
                out += ["--tmpfs", dest]
            else:
                out += ["--dev-bind", "/dev/null", dest]
    return out


class SandboxError(Exception):
    """The tier cannot be honoured. The caller turns this into a failed Result, not a crash."""


def _punches():
    """--tmpfs arguments for the socket paths that exist.

    bwrap can only mount over an existing directory: asking for a punch on a path that is not there
    aborts the whole sandbox with "Can't create file ...: Read-only file system".

    Issue 63: EVERY user runtime directory, not just the daemon's own. A rootless Docker socket
    lives at /run/user/<uid>/docker.sock; sandbox root keeps CAP_DAC_OVERRIDE (reads need it),
    can traverse other users' dirs, and connect() is not a file write (the issue 45 lesson) -
    measured: VISIBLE + CONNECT-OK to a socket under /run/user/1000. Mounting over a 700 dir
    from the user tier's non-root userns path is fine too (measured), so both tiers punch all.
    """
    out = []
    for p in list(HIDE_SOCKETS) + sorted(glob.glob("/run/user/*")):
        if os.path.isdir(p):
            out += ["--tmpfs", p]
    return out


def _limits_prefix(cfg):
    """Shell prefix applying rlimits, ending in `exec "$@"` so argv is never interpreted.

    There is no systemd-run on Alpine, so limits go through a shell that only sets rlimits and then
    execs. The model's argv arrives as positional parameters and is passed through verbatim.
    """
    parts = []
    t = int(cfg.get("command_timeout_sec", 30))
    if t > 0:
        parts.append(f"ulimit -t {t} 2>/dev/null")
    if cfg.get("max_processes"):
        parts.append(f"ulimit -u {int(cfg['max_processes'])} 2>/dev/null")
    return ("; ".join(parts) + "; " if parts else "") + 'exec "$@"'


def build(argv, tier, cfg, uid=None, conn=None):
    """Return the argv to execute for this tier.

    conn (issue 52) is the connection row of the caller, or None: when it carries a container
    filter the sandbox binds that connection's proxy instead of the shared one.

    Raises SandboxError if the tier is unknown or the containment it needs is missing. It never
    returns something weaker than asked for: without bubblewrap the read-only tier fails instead of
    quietly running the command bare.
    """
    if not argv:
        raise SandboxError("empty argv")

    limits = ["/bin/sh", "-c", _limits_prefix(cfg), "sh"]

    if tier == "admin":
        # no containment by definition; the operator has decided to trust it
        return limits + list(argv)

    bwrap = shutil.which("bwrap") or shutil.which(cfg.get("bwrap_path", "bwrap"))
    if bwrap is None:
        raise SandboxError(
            "bubblewrap is not installed, so the read_only and user tiers cannot be enforced. "
            "Install bubblewrap, or choose the admin tier knowingly.")

    base = [bwrap,
            "--ro-bind", "/", "/",
            "--dev", "/dev",
            "--tmpfs", "/tmp"]
    # extra writable paths the operator declared, plus what a granted privilege request added
    # for THIS caller (issue 67: the connection's extra_writable column); /tmp is already covered
    # above. Same isdir guard: a path that does not exist is skipped silently, as asked.
    for p in list(cfg.get("writable_paths", [])) + db.conn_extra_writable(conn):
        p = p.strip()
        if p and p != "/tmp" and os.path.isdir(p):
            base += ["--bind", p, p]
    if cfg.get("unshare_net"):
        base.append("--unshare-net")

    # issue 27: unless the operator enabled container sockets on the page, hide the Docker/Podman
    # runtime sockets so read_only/user cannot reach them and escape through a container.
    # issue 44: when enabled, the sandbox's docker.sock is the READ-ONLY PROXY, never the real
    # socket. Fail-closed: if the proxy is not running, mask instead of exposing the real thing.
    # issue 48: podman is masked PER ENTRY even when enabled; only a real service socket gets
    # the proxy, everything else in the directory stays hidden.
    # issue 67: a granted docker_sockets privilege exposes the sockets to THAT connection alone,
    # even with the global switch off - through the shared proxy, so it carries the system policy.
    expose = bool(cfg.get("expose_container_sockets")) or bool(conn and conn.get("docker_access"))
    if not expose:
        base += _container_socket_masks()
    else:
        if os.path.exists(DOCKER_SOCK):
            # issue 52: sock_for returns the shared proxy path, or a per-connection one when the
            # caller's token carries a container filter (None when it cannot start -> mask).
            # issue 77: the destination may be a symlink; the bind goes over the real path.
            dest = _mask_dest(DOCKER_SOCK)
            if dest:
                ro = docker_ro_proxy.sock_for(cfg, "docker", conn)
                if ro and os.path.exists(ro):
                    base += ["--dev-bind", ro, dest]
                else:
                    base += ["--dev-bind", "/dev/null", dest]
        base += _podman_masks(cfg, conn)

    if tier == "read_only":
        # issue 53: a PRIVATE procfs instead of the host's ro-bound /proc. The ro bind exposed
        # /proc/<pid>/root - a symlink into the host's read-write mount view, walkable by sandbox
        # root (measured 2026-12-12: real docker socket, host writes, control socket). The private
        # proc in the child pid ns lists only the sandbox's own processes: no host pid, no door.
        # The ro-bind on top keeps /proc/sys unwritable (the measured hole of a bare fresh proc).
        base += ["--proc", "/proc", "--ro-bind", "/proc/sys", "/proc/sys"]
        # issue 61: sysrq-trigger is root-writable on some kernels with NO capability check -
        # a 'b' there reboots the host instantly. Measured EROFS on the test target, but the
        # kernel of the reported host was never probed, so mask it where it exists: the
        # /dev/null trick (a file - tmpfs cannot cover it, same pattern as DOCKER_SOCK).
        # Conditional on existence: bwrap aborts on a missing mountpoint.
        if os.path.exists("/proc/sysrq-trigger"):
            base += ["--dev-bind", "/dev/null", "/proc/sysrq-trigger"]
        # issue 46/49: the whole containerd directory is punched in BOTH checkbox states (see the
        # constant's comment): the shim sockets under s/ control containers, and the bind-style
        # single-file mask failed under the user tier anyway (issue 48 follow-up 1). The user tier
        # needs no punch: its uid cannot traverse drwx------ root dirs or connect to root:root
        # sockets - permissions alone close it.
        if os.path.isdir(CONTAINERD_DIR):
            base += ["--tmpfs", CONTAINERD_DIR]
        # host pids must not be signalable: see the --unshare-pid note in the module docstring
        base.append("--unshare-pid")
        base += _punches()
        capsh = shutil.which("capsh") if cfg.get("drop_caps", True) else None
        if capsh is None:
            if cfg.get("drop_caps", True):
                # contain on the filesystem alone and say so, rather than pretending
                print("[sandbox] capsh not installed, CAP_KILL is NOT dropped", file=sys.stderr)
            return base + limits + list(argv)
        # capsh goes INSIDE the sandbox. It wants `-- -c "cmd"`: putting a shell after `--` makes it
        # exec that shell as a script and fail with "cannot execute binary file".
        inner = shlex.join(limits + list(argv))
        return base + [capsh, "--drop=" + ",".join(DROP_CAPS), "--", "-c", inner]

    if tier == "user":
        # the host's /proc stays ro-bound HERE (unlike read_only): this tier's uid cannot walk
        # through root-owned /proc/<pid>/root entries (the ptrace access check denies it) and no
        # host process runs as the dedicated sandbox account, so the issue 53 door does not exist
        # at this tier - and the host-process view survives for it.
        base += ["--ro-bind", "/proc", "/proc"]
        # the same punches as read_only (issue 45): connect() on a unix socket is not a file
        # write, so uid restriction alone does not hide /run/dbus or the control socket.
        base += _punches()
        home = cfg.get("user_home")
        if home and os.path.isdir(home):
            base += ["--bind", home, home]
        if uid is None:
            raise SandboxError("the user tier needs a uid to run as")
        # the account's real primary group when resolved from a name (issue 47); legacy configs
        # have no user_gid and the uid number doubles as the group, as before.
        gid = cfg.get("user_gid") or uid
        setpriv = shutil.which("setpriv")
        if setpriv is None:
            raise SandboxError("setpriv is not installed, cannot switch to the user tier")
        return [setpriv, f"--reuid={uid}", f"--regid={gid}", "--clear-groups",
                *base, *limits, *argv]

    raise SandboxError(f"unknown tier: {tier}")
