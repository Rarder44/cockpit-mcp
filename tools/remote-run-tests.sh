#!/usr/bin/env bash
# Purpose: copy the daemon and its tests to a target host and run them there as root, because the
#          tier tests only mean something as root (as a normal user file permissions already block
#          most writes and the checks pass for the wrong reason).
# Params:  HOST, PORT, USER, PASS from tools/remote.env (see tools/remote.env.example);
#          remaining args are test file names (default: all in tests/)
# Usage:   tools/remote-run-tests.sh
#          tools/remote-run-tests.sh tests/test_sandbox.py
set -u

# Credentials live in tools/remote.env (gitignored), not in the repo.
. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
REMOTE=/tmp/cockpit-mcp

HERE="$(cd "$(dirname "$0")/.." && pwd)"
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"
SCP_OPTS="-P $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"

# Transport: sshpass when available, otherwise tools/ssh-run.py (pty password feeder).
# File sync without scp goes as base64 chunks, because a single ssh command argument is capped
# at ~128 KB (MAX_ARG_STRLEN).
if [ -x "$SSHPASS" ]; then
    rsh() { "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$@" 2>&1 | grep -v "Permanently added"; }
else
    rsh() { python3 "$(dirname "$0")/ssh-run.py" "$@" 2>&1; }
    sync_files() {
        local b64 i
        b64=$(tar czf - -C "$HERE" --exclude=tools/remote.env daemon tests plugin tools config-DEFAULT.ini | base64 -w0)
        rsh "rm -rf $REMOTE && mkdir -p $REMOTE && : > /tmp/cockpit-mcp-sync.b64" >/dev/null
        for ((i=0; i<${#b64}; i+=60000)); do
            rsh "printf '%s' '${b64:i:60000}' >> /tmp/cockpit-mcp-sync.b64" >/dev/null || return 1
        done
        rsh "base64 -d /tmp/cockpit-mcp-sync.b64 | tar xzf - -C $REMOTE && rm /tmp/cockpit-mcp-sync.b64"
    }
fi

TESTS=("$@")
[ ${#TESTS[@]} -gt 0 ] || TESTS=($(cd "$HERE" && ls tests/test_* 2>/dev/null))

echo "=== syncing daemon/, tests/, plugin/, tools/ and config-DEFAULT.ini to $HOST"
if [ -x "$SSHPASS" ]; then
    rsh "rm -rf $REMOTE && mkdir -p $REMOTE" >/dev/null
    "$SSHPASS" -p "$PASS" scp -rq $SCP_OPTS "$HERE/daemon" "$HERE/tests" "$HERE/plugin" \
        "$HERE/config-DEFAULT.ini" "$USER@$HOST:$REMOTE/" 2>&1 | grep -v "Permanently added"
    # tools/ too (issue 65: test_generate_install.sh needs generate_install.sh there), minus the
    # credentials file, which must not travel to the target
    tar czf - -C "$HERE" --exclude=tools/remote.env tools | \
        "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "tar xzf - -C $REMOTE" 2>&1 | grep -v "Permanently added"
else
    sync_files
fi
rsh "ls $REMOTE"

echo
echo "=== running as root: ${TESTS[*]}"
rsh "cd $REMOTE && echo '$PASS' | sudo -S -p '' bash -c '
  # the tiers need bubblewrap; capsh for the CAP_KILL drop; setpriv for the user tier
  command -v bwrap   >/dev/null || apk add --no-cache bubblewrap    >/dev/null 2>&1
  command -v capsh   >/dev/null || apk add --no-cache libcap-utils  >/dev/null 2>&1
  command -v setpriv >/dev/null || apk add --no-cache util-linux    >/dev/null 2>&1
  python3 -c \"import sys; print(\\\"  python \\\" + sys.version.split()[0])\"
  fail=0
  for t in ${TESTS[*]}; do
    echo
    echo \"---------------- \$t\"
    case \"\$t\" in
      # the plugin page is JavaScript, the install tests are POSIX sh; everything else is Python
      *.js) if command -v node >/dev/null 2>&1; then node \"\$t\" || fail=1
            else echo \"  SKIP  node is not installed\"; fi ;;
      *.sh) bash \"\$t\" || fail=1 ;;
      *)    python3 \"\$t\" || fail=1 ;;
    esac
  done
  echo
  if [ \$fail = 0 ]; then echo \"OVERALL: all tests passed\"; else echo \"OVERALL: at least one test FAILED\"; fi
  exit \$fail
'"
echo "exit=$?"
