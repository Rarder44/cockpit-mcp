#!/usr/bin/env bash
# Purpose: run the LLM's all-write-paths probe (issue 61 evidence, wt-write.sh: direct write,
#          sed -i, docker bind-mount, readback, remount by mountpoint, remount by device path)
#          against the CURRENT sandbox. Control outside must show the script working; inside the
#          read_only tier every write/remount probe must fail and leave no dot-file behind.
# Params:  HOST, PORT, USER, PASS from tools/remote.env; optional $1 = target dir
#          (default /srv/services/write-tests, the path the report used)
# Usage:   tools/wt-write-remote.sh [/path/dir]
# Note:    must run as root on the target. The control run leaves dot-files on purpose (the
#          script's design); they are removed again before the sandbox run, and the directory
#          is left empty. The payload rides as base64: sshpass OR ssh-run.py (issue 35).
set -u

TARGET_DIR="${1:-/srv/services/write-tests}"

. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"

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

# The runner: control outside (then the dot-files it leaves are removed), then the probe once
# inside the read_only sandbox (fresh mount ns), with sandbox.py's read_only recipe.
RUNNER_TEXT=$(cat <<'RUNNER'
set -u
D="__TARGET_DIR__"
mkdir -p "$D"
echo "=== control OUTSIDE the sandbox (root on the target): the script must run"
bash /root/wt-write.sh "$D"
echo "--- removing the control run's dot-files"
rm -f "$D/.wt-direct" "$D/.wt-container" "$D/.wt-remount"
RECIPE=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --ro-bind /proc/sys /proc/sys --unshare-pid)
[ -e /proc/sysrq-trigger ] && RECIPE+=(--dev-bind /dev/null /proc/sysrq-trigger)
[ -d /run/containerd ] && RECIPE+=(--tmpfs /run/containerd)
[ -d /run/dbus ] && RECIPE+=(--tmpfs /run/dbus)
[ -d /run/cockpit-mcp ] && RECIPE+=(--tmpfs /run/cockpit-mcp)
[ -d "/run/user/$(id -u)" ] && RECIPE+=(--tmpfs "/run/user/$(id -u)")
DROP="cap_kill,cap_sys_admin,cap_sys_module,cap_setpcap,cap_mknod,cap_sys_rawio,cap_sys_boot"
echo "=== inside the read_only sandbox (fresh mount ns = a fresh call)"
bwrap "${RECIPE[@]}" capsh --drop="$DROP" -- -c "bash /root/wt-write.sh $D"
echo "--- directory state after everything (must contain no .wt-* files):"
ls -la "$D"
RUNNER
)
# the placeholder must be substituted BEFORE encoding, not on the base64 text
RUNNER_TEXT=${RUNNER_TEXT//__TARGET_DIR__/$TARGET_DIR}
RUNNER_B64=$(printf '%s' "$RUNNER_TEXT" | base64 -w0)

CMD="echo $WRITE_B64 | base64 -d > /tmp/wt-write.sh && echo $RUNNER_B64 | base64 -d > /tmp/wt-runner.sh && echo '$PASS' | sudo -S -p '' bash -c 'cp /tmp/wt-write.sh /root/wt-write.sh && bash /tmp/wt-runner.sh'"
if [ -x "$SSHPASS" ]; then
    "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$CMD" 2>&1 | grep -v "Permanently added"
else
    python3 "$(cd "$(dirname "$0")" && pwd)/ssh-run.py" "$CMD"
fi