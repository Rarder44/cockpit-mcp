#!/usr/bin/env bash
# Purpose: run tools/sandbox-test.sh on a remote host (installs bubblewrap/python3 there first, then
#          runs the suite as root, because the read-only tier is meant to run as root).
# Params:  HOST, PORT, USER, PASS from tools/remote.env (see tools/remote.env.example),
#          and optionally REMOTE_DIR (default below)
# Usage:   tools/remote-sandbox-test.sh
# Note:    needs sshpass; if it is not in PATH the script looks for the locally extracted copy
#          under /tmp/bwrapdl/root/usr/bin.
set -u

# Credentials live in tools/remote.env (gitignored), not in the repo.
. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
REMOTE_DIR=/tmp/sandbox-test

HERE="$(cd "$(dirname "$0")" && pwd)"
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"
# scp uses -P for the port; -p there means --preserve and would swallow the number as a filename
SCP_OPTS="-P $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"

[ -x "$SSHPASS" ] || { echo "sshpass not found"; exit 1; }
rsh() { "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$@" 2>&1 | grep -v "Permanently added"; }

echo "=== 0. connectivity"
rsh 'echo "connected as $(id -un) on $(hostname)"; cat /etc/os-release | head -2' || exit 1
rsh "echo '$PASS' | sudo -S -p '' id" >/dev/null 2>&1 \
    && echo "  root via sudo: yes" || { echo "  root via sudo: NO - results would be misleading"; }

echo
echo "=== 1. installing what is missing (bubblewrap, python3)"
rsh "echo '$PASS' | sudo -S -p '' sh -c '
  command -v bwrap >/dev/null || apk add --no-cache bubblewrap >/dev/null 2>&1
  command -v python3 >/dev/null || apk add --no-cache python3 >/dev/null 2>&1
  # the suite uses bash arrays; Alpine /bin/sh is busybox ash and cannot parse them
  command -v bash >/dev/null || apk add --no-cache bash >/dev/null 2>&1
  echo \"  bwrap:   \$(command -v bwrap || echo MISSING)\"
  echo \"  python3: \$(command -v python3 || echo MISSING)\"
  echo \"  bash:    \$(command -v bash || echo MISSING)\"
'"

echo
echo "=== 2. uploading the test suite"
"$SSHPASS" -p "$PASS" scp $SCP_OPTS "$HERE/sandbox-test.sh" "$USER@$HOST:$REMOTE_DIR.sh" \
    2>&1 | grep -v "Permanently added"
rsh "test -f $REMOTE_DIR.sh && echo '  uploaded'"

echo
echo "=== 3. running the suite as root"
rsh "echo '$PASS' | sudo -S -p '' env BWRAP=\$(command -v bwrap) bash $REMOTE_DIR.sh"
