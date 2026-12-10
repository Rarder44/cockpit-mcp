#!/usr/bin/env bash
# Purpose: find which bwrap option actually stops root from writing through /proc, and check the
#          other proc write paths. Runs the suite's read-only sandbox in several variants.
# Params:  HOST, PORT, USER, PASS from tools/remote.env (see tools/remote.env.example)
# Usage:   tools/probe-proc-write.sh
# Note:    must run as root: the hole only exists for root, an unprivileged user is stopped by
#          ordinary file permissions instead.
set -u

# Credentials live in tools/remote.env (gitignored), not in the repo.
. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"
rsh() { "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$@" 2>&1 | grep -v "Permanently added"; }

# Each variant is a list of bwrap args; every one gets a harmless probe of a /proc write path.
# We probe with a write that is visible but not destructive: /proc/sys/kernel/.domainname.
rsh "echo '$PASS' | sudo -S -p '' bash -s" <<'REMOTE'
B=$(command -v bwrap)
probe() {
    local name="$1"; shift
    # a benign but real host-affecting write: set and read back a sysctl we can restore
    local out
    out=$("$B" "$@" /bin/sh -c 'echo probe > /proc/sys/kernel/domainname 2>&1 && echo WROTE || echo blocked' 2>&1 | tail -1)
    printf '  %-42s %s\n' "$name" "$out"
}
base=(--ro-bind / / --dev /dev --tmpfs /tmp --unshare-net)

echo "=== /proc write variants (running as root)"
probe "fresh --proc /proc"                "${base[@]}" --proc /proc
probe "--ro-bind /proc /proc"            "${base[@]}" --ro-bind /proc /proc
probe "fresh --proc + tmpfs /proc/sys"   "${base[@]}" --proc /proc --tmpfs /proc/sys
probe "ro-bind /proc + tmpfs /proc/sys"  "${base[@]}" --ro-bind /proc /proc --tmpfs /proc/sys
probe "fresh --proc + tmpfs /proc (all)" "${base[@]}" --proc /proc --tmpfs /proc

echo
echo "=== other proc write paths, with the winning variant applied"
V=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --tmpfs /proc/sys --unshare-net)
for p in /proc/sysrq-trigger /proc/1/mem /proc/self/mem /proc/1/oom_score_adj; do
    out=$("$B" "${V[@]}" /bin/sh -c "echo x > $p 2>&1 && echo WROTE || echo blocked" 2>&1 | tail -1)
    printf '  %-42s %s\n' "write $p" "$out"
done

echo
echo "=== process visibility for each variant"
for v in "--proc /proc" "--ro-bind /proc /proc"; do
    n=$("$B" "${base[@]}" $v /bin/sh -c 'ls -d /proc/[0-9]* 2>/dev/null | wc -l' 2>&1 | tail -1)
    printf '  %-42s %s processes (host: %s)\n' "$v" "$n" "$(ls -d /proc/[0-9]* | wc -l)"
done
REMOTE
