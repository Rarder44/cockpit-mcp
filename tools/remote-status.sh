#!/usr/bin/env bash
# Purpose: run a command on the target host as root, for diagnosing the installed system.
# Params:  HOST/PORT/USER/PASS from tools/remote.env; the command is the script argument.
# Usage:   tools/remote-status.sh "systemctl status cockpit-mcp --no-pager -l"
#          tools/remote-status.sh            # default: service status + last journal lines
set -u

. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
[ -x "$SSHPASS" ] || { echo "sshpass not found"; exit 1; }
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"

CMD="${*:-systemctl status cockpit-mcp.service --no-pager -l; echo ---; journalctl -u cockpit-mcp.service -n 30 --no-pager}"
"$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "echo '$PASS' | sudo -S -p '' bash -c '$CMD'" 2>&1 | grep -v "Permanently added"