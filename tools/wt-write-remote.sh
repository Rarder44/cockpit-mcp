#!/usr/bin/env bash
# Purpose: run the LLM's write-path test kit (issue 61 evidence) against the CURRENT sandbox:
#          wt-env.sh (read-only context: mount view, ns ids, device nodes, fs health, docker)
#          and wt-write.sh (direct write, sed -i, docker bind-mount, readback, remount by
#          mountpoint, remount by device path). Control outside must show the scripts working;
#          inside the read_only tier every write/remount probe must fail and leave no
#          dot-file behind.
# Params:  HOST, PORT, USER, PASS from tools/remote.env; optional $1 = target dir
#          (default /srv/services/write-tests, the path the report used)
# Usage:   tools/wt-write-remote.sh [/path/dir]
set -u

TARGET_DIR="${1:-/srv/services/write-tests}"

. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"

# Usage:   tools/wt-write-remote.sh [/path/dir]
# Note:    must run as root on the target. The control run leaves dot-files on purpose (the
#          script's design); they are removed again before the sandbox run, and the directory
#          is left empty. The payload rides as base64: sshpass OR ssh-run.py (issue 35).

# The kit's context probe, verbatim from the report (read-only: safe anywhere).
ENV_B64=$(base64 -w0 <<'ENV'
#!/usr/bin/env bash
# Purpose: show WHERE this shell's writes can go: root mount view (ro/rw), mount
#          namespace, device nodes, fs health. Read-only context for the wt-* tests.
# Params: none.
# Usage: bash wt-env.sh
# NOTE: read-only probe; safe on the host terminal and in the sandboxed MCP shell alike.
set -uo pipefail  # no -e: probes must report, not die

echo "== context =="
date; hostname
echo "self_ns=$(readlink /proc/self/ns/mnt 2>/dev/null)  pid1_ns=$(readlink /proc/1/ns/mnt 2>/dev/null)"

echo "== root mount view =="
grep ' / ' /proc/mounts | head -2
VIEW=$(awk '$2=="/"{print ($4 ~ /(^|,)ro(,|$)/) ? "ro" : "rw"}' /proc/mounts)
echo "view=$VIEW"

echo "== device nodes (the sandbox namespace may lack them) =="
ls /dev/nvme* 2>/dev/null || echo "no /dev/nvme* nodes here"
ls /dev/disk/by-uuid 2>/dev/null | head -3 || echo "no /dev/disk/by-uuid here"

echo "== fs health (kernel log) =="
journalctl -k --no-pager 2>/dev/null | grep -icE 'EXT4-fs error|I/O error' | sed 's/^/ext4_or_io_error_lines=/'

echo "== docker =="
docker version --format '{{.Server.Version}}' 2>/dev/null || echo "docker daemon not reachable from here"
ENV
)

# The script under test, verbatim from the report.
WRITE_B64=$(base64 -w0 <<'WRITE'
#!/usr/bin/env bash
# Purpose: test every write path to a server dir: direct shell, sed -i (temp file),
#          docker bind-mount container, remount by UUID vs by device path.
#          Prints PASS/FAIL per path + summary.
# Params: DIR (default /srv/services/write-tests)
# Usage: bash wt-write.sh [DIR]
# NOTE: probes leave dot-files behind on purpose. On the host terminal (view=rw)
#       the remount probes are no-ops and reported as such; inside the sandbox
#       namespace the ro failures are the expected demonstration.
set -uo pipefail
DIR="${1:-/srv/services/write-tests}"
OK=0; FAIL=0
pass(){ echo "PASS: $1"; OK=$((OK+1)); }
fail(){ echo "FAIL: $1 ${2:+($2)}"; FAIL=$((FAIL+1)); }

VIEW=$(awk '$2=="/"{print ($4 ~ /(^|,)ro(,|$)/) ? "ro" : "rw"}' /proc/mounts)
DEV=$(awk '$2=="/"{print $1}' /proc/mounts)
echo "view=$VIEW root_dev=$DEV dir=$DIR"

# ===== 1) direct shell write =====
if mkdir -p "$DIR" 2>/dev/null && echo hello 2>/dev/null > "$DIR/.wt-direct"; then
  pass "direct-write (view was $VIEW)"
else
  fail "direct-write" "expected on a ro view"
fi

# ===== 2) sed -i (needs writable dir + existing file) =====
if [ -f "$DIR/.wt-direct" ] && sed -i 's/hello/sed-ok/' "$DIR/.wt-direct" 2>/dev/null; then
  pass "sed-in-place (temp file creatable)"
else
  fail "sed-in-place" "needs writable dir + existing file"
fi

# ===== 3) write via throwaway container (daemon creates the bind in the HOST ns) =====
if docker run --rm -v "$DIR":/w alpine:latest sh -c 'echo via-container > /w/.wt-container' 2>/dev/null; then
  pass "container-bind-write"
else
  fail "container-bind-write" "daemon or image unavailable"
fi

# ===== 4) read it back from THIS shell (reads work on ro views) =====
if [ "$(cat "$DIR/.wt-container" 2>/dev/null)" = "via-container" ]; then
  pass "readback-of-container-write"
else
  fail "readback-of-container-write"
fi

# ===== 5) remount by mountpoint (fails inside sandbox: no /dev/disk/by-uuid) =====
if mount -o remount,rw / 2>/dev/null; then
  pass "remount-via-mountpoint (host context)"
else
  fail "remount-via-mountpoint" "expected inside sandbox: UUID unresolvable"
fi

# ===== 6) remount by device path + direct write; restore the view as found =====
if [ "$VIEW" = "rw" ]; then
  pass "device-remount (view already rw, no-op)"
else
  if mount -o remount,rw "$DEV" 2>/dev/null; then
    if mkdir -p "$DIR" 2>/dev/null && echo after-remount 2>/dev/null > "$DIR/.wt-remount"; then
      pass "device-remount + direct-write"
    else
      fail "device-remount + direct-write"
    fi
    if mount -o remount,ro "$DEV" 2>/dev/null; then
      echo "(view restored to ro)"
    else
      echo "(WARN: could not restore ro view; next command re-ro's it anyway)"
    fi
  else
    fail "device-remount" "$DEV"
  fi
fi

echo "Successful: $OK/6, Failed: $FAIL/6"
WRITE
)

# The runner: the kit in the LLM's order - env context (outside, then inside the sandbox),
# the write probe outside (control), then inside the read_only sandbox (fresh mount ns),
# with sandbox.py's read_only recipe.
RUNNER_TEXT=$(cat <<'RUNNER'
set -u
D="__TARGET_DIR__"
RECIPE=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --ro-bind /proc/sys /proc/sys --unshare-pid)
[ -e /proc/sysrq-trigger ] && RECIPE+=(--dev-bind /dev/null /proc/sysrq-trigger)
[ -d /run/containerd ] && RECIPE+=(--tmpfs /run/containerd)
[ -d /run/dbus ] && RECIPE+=(--tmpfs /run/dbus)
[ -d /run/cockpit-mcp ] && RECIPE+=(--tmpfs /run/cockpit-mcp)
[ -d "/run/user/$(id -u)" ] && RECIPE+=(--tmpfs "/run/user/$(id -u)")
DROP="cap_kill,cap_sys_admin,cap_sys_module,cap_setpcap,cap_mknod,cap_sys_rawio,cap_sys_boot"
sb() { bwrap "${RECIPE[@]}" capsh --drop="$DROP" -- -c "$1"; }
echo "=== wt-env OUTSIDE the sandbox (host context)"
bash /root/wt-env.sh
echo "=== wt-env INSIDE the read_only sandbox"
sb "bash /root/wt-env.sh"
echo "=== control OUTSIDE the sandbox (root on the target): wt-write must run"
mkdir -p "$D"
bash /root/wt-write.sh "$D"
echo "--- removing the control run's dot-files"
rm -f "$D/.wt-direct" "$D/.wt-container" "$D/.wt-remount"
echo "=== inside the read_only sandbox (fresh mount ns = a fresh call)"
sb "bash /root/wt-write.sh $D"
echo "--- directory state after everything (must contain no .wt-* files):"
ls -la "$D"
RUNNER
)
# the placeholder must be substituted BEFORE encoding, not on the base64 text
RUNNER_TEXT=${RUNNER_TEXT//__TARGET_DIR__/$TARGET_DIR}
RUNNER_B64=$(printf '%s' "$RUNNER_TEXT" | base64 -w0)

CMD="echo $ENV_B64 | base64 -d > /tmp/wt-env.sh && echo $WRITE_B64 | base64 -d > /tmp/wt-write.sh && echo $RUNNER_B64 | base64 -d > /tmp/wt-runner.sh && echo '$PASS' | sudo -S -p '' bash -c 'cp /tmp/wt-env.sh /tmp/wt-write.sh /root/ && bash /tmp/wt-runner.sh'"
if [ -x "$SSHPASS" ]; then
    "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$CMD" 2>&1 | grep -v "Permanently added"
else
    python3 "$(cd "$(dirname "$0")" && pwd)/ssh-run.py" "$CMD"
fi