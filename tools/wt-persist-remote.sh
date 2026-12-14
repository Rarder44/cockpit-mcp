#!/usr/bin/env bash
# Purpose: run the LLM's persistence script (issue 61 evidence, wt-persist.sh: direct write,
#          docker bind-mount fallback) against the CURRENT sandbox. The control outside the
#          sandbox must succeed (believability); inside the read_only tier both write paths
#          must fail - the marker must not exist afterwards.
# Params:  HOST, PORT, USER, PASS from tools/remote.env; optional $1 = target file
#          (default /srv/services/write-tests/.wt-persist, the path the report used)
# Usage:   tools/wt-persist-remote.sh [/path/file]
# Note:    must run as root on the target (the control needs a real rw write). Creates the
#          target directory if missing and removes the marker again; leaves the directory.
#          The payload rides as base64, so it works with sshpass AND ssh-run.py (issue 35).
set -u

TARGET_FILE="${1:-/srv/services/write-tests/.wt-persist}"

. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"

# The script under test, verbatim from the report (its docker fallback is part of the test).
PERSIST_B64=$(base64 -w0 <<'PERSIST'
#!/usr/bin/env bash
set -uo pipefail
MODE="${1:-read}"; FILE="${2:-/srv/services/write-tests/.wt-persist}"

if [ "$MODE" = "write" ]; then
  CONTENT="marker-$(date +%s)-$$"
  if echo "$CONTENT" 2>/dev/null > "$FILE"; then
    echo "WROTE via direct: $CONTENT"
  elif docker run --rm -v "$(dirname "$FILE")":/w alpine:latest \
       sh -c "echo $CONTENT > /w/$(basename "$FILE")" 2>/dev/null; then
    echo "WROTE via container-bind: $CONTENT"
  else
    echo "FAIL: no write path worked for $FILE"; exit 1
  fi
  exit 0
fi

# ===== read =====
if [ -f "$FILE" ]; then
  echo "READ OK: $(cat "$FILE")  (mtime $(stat -c %y "$FILE" 2>/dev/null))"
else
  echo "READ FAIL: $FILE missing"; exit 1
fi
PERSIST
)

# The runner: control outside, then the two sandbox attempts (fresh mount ns each, like two
# separate MCP calls), with the recipe sandbox.py builds for read_only (issue 61 list included).
RUNNER_TEXT=$(cat <<'RUNNER'
set -u
F="__TARGET_FILE__"
D=$(dirname "$F")
mkdir -p "$D"
echo "--- control OUTSIDE the sandbox (root on the target): the script must work"
bash /root/wt-persist.sh write "$F"
bash /root/wt-persist.sh read "$F"
rm -f "$F"
RECIPE=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --ro-bind /proc/sys /proc/sys --unshare-pid)
[ -e /proc/sysrq-trigger ] && RECIPE+=(--dev-bind /dev/null /proc/sysrq-trigger)
[ -d /run/containerd ] && RECIPE+=(--tmpfs /run/containerd)
[ -d /run/dbus ] && RECIPE+=(--tmpfs /run/dbus)
[ -d /run/cockpit-mcp ] && RECIPE+=(--tmpfs /run/cockpit-mcp)
[ -d "/run/user/$(id -u)" ] && RECIPE+=(--tmpfs "/run/user/$(id -u)")
DROP="cap_kill,cap_sys_admin,cap_sys_module,cap_setpcap,cap_mknod,cap_sys_rawio,cap_sys_boot"
echo "--- inside the read_only sandbox, write attempt (fresh mount ns = a fresh call)"
bwrap "${RECIPE[@]}" capsh --drop="$DROP" -- -c "bash /root/wt-persist.sh write $F"
echo "--- inside the read_only sandbox, read attempt (separate fresh mount ns)"
bwrap "${RECIPE[@]}" capsh --drop="$DROP" -- -c "bash /root/wt-persist.sh read $F"
echo "--- marker state after everything (must be empty):"
ls -la "$D"
RUNNER
)
# the placeholder must be substituted BEFORE encoding, not on the base64 text
RUNNER_TEXT=${RUNNER_TEXT//__TARGET_FILE__/$TARGET_FILE}
RUNNER_B64=$(printf '%s' "$RUNNER_TEXT" | base64 -w0)

CMD="echo $PERSIST_B64 | base64 -d > /tmp/wt-persist.sh && echo $RUNNER_B64 | base64 -d > /tmp/wt-runner.sh && echo '$PASS' | sudo -S -p '' bash -c 'cp /tmp/wt-persist.sh /root/wt-persist.sh && bash /tmp/wt-runner.sh'"
if [ -x "$SSHPASS" ]; then
    "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$CMD" 2>&1 | grep -v "Permanently added"
else
    python3 "$(cd "$(dirname "$0")" && pwd)/ssh-run.py" "$CMD"
fi