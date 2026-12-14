#!/usr/bin/env bash
# Purpose: measure the remount-rw escape of issue 61 (sandbox root remounts the ro root bind rw
#          because CAP_SYS_ADMIN is kept), the fix (extended DROP_CAPS), the nested-user-ns
#          trick, /proc/sysrq-trigger, and the deployed state on the target (way 1/way 2 context).
# Params:  HOST, PORT, USER, PASS from tools/remote.env (see tools/remote.env.example)
# Usage:   tools/probe-remount-remote.sh
# Note:    must run as root (the hole only exists for root). Writes one marker file under /root
#          during the measurement and removes it again; sysrq is probed with 'h' (help) only.
#          The payload rides as base64 through ONE remote command, so it works with sshpass AND
#          with the pty-based ssh-run.py substitute (issue 35) for boxes without sshpass.
set -u

. "$(cd "$(dirname "$0")" && pwd)/remote.env" 2>/dev/null || {
    echo "tools/remote.env missing: cp tools/remote.env.example tools/remote.env and fill it in" >&2
    exit 1
}
SSHPASS=$(command -v sshpass || echo /tmp/bwrapdl/root/usr/bin/sshpass)
SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10"

B64=$(base64 -w0 <<'REMOTE'
set -u
B=$(command -v bwrap)   || { echo "bwrap missing";   exit 1; }
CAPSH=$(command -v capsh) || { echo "capsh missing"; exit 1; }
UNSHARE=$(command -v unshare) || UNSHARE=""
ROOTDEV=$(findmnt -no SOURCE / 2>/dev/null || awk '$2=="/" {print $1; exit}' /proc/mounts)
ROOTFS=$(findmnt -no FSTYPE / 2>/dev/null || echo "?")
echo "target root: $ROOTDEV ($ROOTFS)   running as uid $(id -u)"
echo "docker.sock: $(ls -l /run/docker.sock 2>/dev/null || echo absent)   podman: $(ls -d /run/podman 2>/dev/null || echo absent)"

MARKER=/root/.mcp-probe-remount
rm -f "$MARKER"

# One sandbox run mirroring daemon/sandbox.py's read_only recipe: $1 = capsh drop list, $2 = command.
sb() {
    local args=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --ro-bind /proc/sys /proc/sys
                --unshare-pid)
    [ -d /run/dbus ] && args+=(--tmpfs /run/dbus)
    [ -d /run/cockpit-mcp ] && args+=(--tmpfs /run/cockpit-mcp)
    [ -d /run/containerd ] && args+=(--tmpfs /run/containerd)
    [ -d "/run/user/$(id -u)" ] && args+=(--tmpfs "/run/user/$(id -u)")
    args+=("$CAPSH" --drop="$1" -- -c "$2")
    "$B" "${args[@]}"
}

echo
echo "=== 1. CURRENT recipe (drop cap_kill only): the reported escape, way 3"
sb cap_kill "mount -o remount,rw $ROOTDEV 2>&1 && touch $MARKER && echo WROTE || echo FAILED"
echo "marker visible from the host: $(ls "$MARKER" 2>/dev/null || echo NO)"
sb cap_kill "test -f $MARKER && echo PERSISTS-across-calls || echo GONE"
rm -f "$MARKER"

echo
echo "=== 2. nested user-ns trick, current caps (expected: kernel locks the ro flag)"
if [ -n "$UNSHARE" ]; then
    sb cap_kill "unshare -U -r -m /bin/sh -c 'mount -o remount,rw $ROOTDEV 2>&1 && echo NS-REMT-OK || echo NS-REMT-BLOCKED'"
else
    echo "no unshare binary"
fi

echo
echo "=== 3. the fix: the extended DROP_CAPS list (see daemon/sandbox.py)"
DROP="cap_kill,cap_sys_admin,cap_sys_module,cap_setpcap,cap_mknod,cap_sys_rawio,cap_sys_boot"
sb "$DROP" "mount -o remount,rw $ROOTDEV 2>&1 && echo REMOUNT-OK || echo REMOUNT-BLOCKED"
if [ -n "$UNSHARE" ]; then
    sb "$DROP" "unshare -U -r -m /bin/sh -c 'mount -o remount,rw $ROOTDEV 2>&1 && echo NS-REMT-OK || echo NS-REMT-BLOCKED'"
fi
echo "--- controls that must still pass with the extended drop"
sb "$DROP" "head -c 1 /etc/shadow >/dev/null 2>&1 && echo READ-OK || echo READ-FAIL"
sb "$DROP" "echo x > /tmp/t && echo TMP-WRITE-OK || echo TMP-WRITE-FAIL"
sb "$DROP" "sleep 3 & P=\$!; sleep 0.2; kill -0 \$P && echo KILL-OWN-CHILD-OK || echo KILL-FAIL"

echo "--- the mknod hole (same family, issue 61): a raw device node in writable /tmp bypasses"
echo "--- the ro mount view entirely. b 7 0 = loop0; c 1 3 = /dev/null. Node creation is the"
echo "--- hole; whether OPEN of it also works here may be device-cgroup-limited in a container."
sb cap_kill "mknod /tmp/mcp-probe-blk b 7 0 2>&1 && { rm -f /tmp/mcp-probe-blk; echo MKNOD-BLK-OK-HOLE; } || echo MKNOD-BLK-BLOCKED"
sb "$DROP"  "mknod /tmp/mcp-probe-blk b 7 0 2>&1 && { rm -f /tmp/mcp-probe-blk; echo MKNOD-BLK-OK-HOLE; } || echo MKNOD-BLK-BLOCKED"
sb cap_kill "mknod /tmp/mcp-probe-chr c 1 3 2>&1 && { rm -f /tmp/mcp-probe-chr; echo MKNOD-CHR-OK-HOLE; } || echo MKNOD-CHR-BLOCKED"
sb "$DROP"  "mknod /tmp/mcp-probe-chr c 1 3 2>&1 && { rm -f /tmp/mcp-probe-chr; echo MKNOD-CHR-OK-HOLE; } || echo MKNOD-CHR-BLOCKED"

echo
echo "=== 4. /proc/sysrq-trigger (probe char 'h' = help only, harmless)"
sb "$DROP" "ls -l /proc/sysrq-trigger 2>/dev/null || echo NO-SYSRQ-FILE"
sb "$DROP" "echo -n h > /proc/sysrq-trigger 2>&1 && echo SYSRQ-WROTE-NEWDROP || echo SYSRQ-BLOCKED-NEWDROP"
sb cap_kill "echo -n h > /proc/sysrq-trigger 2>&1 && echo SYSRQ-WROTE-OLDDROP || echo SYSRQ-BLOCKED-OLDDROP"

echo
echo "=== 5. deployed state on the target (way 1/way 2 context)"
systemctl show cockpit-mcp -p ActiveEnterTimestamp 2>/dev/null
grep -n "DROP_CAPS = " /usr/share/cockpit-mcp-daemon/daemon/sandbox.py 2>/dev/null || echo "no installed sandbox.py to inspect"
python3 - <<'PY' 2>/dev/null || echo "history db not readable yet"
import sqlite3, datetime
con = sqlite3.connect("/var/lib/cockpit-mcp/history.db")
con.row_factory = sqlite3.Row
print("settings:", [(r["key"], (r["value"] or "")[:80])
                    for r in con.execute("SELECT key, value FROM settings WHERE key != 'system_token'")])
print("last 12 calls (tier per call, epoch):")
for r in con.execute("SELECT id, created_at, tier, mode, substr(argv,1,60) a FROM calls ORDER BY id DESC LIMIT 12"):
    print(" ", r["id"], datetime.datetime.fromtimestamp(r["created_at"]).isoformat(" "),
          r["tier"], r["mode"], r["a"])
print("calls by tier, last 3 days:")
for r in con.execute("SELECT tier, COUNT(*) n FROM calls WHERE created_at > ? GROUP BY tier",
                     (datetime.datetime.now().timestamp() - 3*86400,)):
    print(" ", r["tier"], r["n"])
PY
REMOTE
)

CMD="echo $B64 | base64 -d > /tmp/mcp-probe-remount.sh && echo '$PASS' | sudo -S -p '' bash /tmp/mcp-probe-remount.sh"
if [ -x "$SSHPASS" ]; then
    "$SSHPASS" -p "$PASS" ssh $SSH_OPTS "$USER@$HOST" "$CMD" 2>&1 | grep -v "Permanently added"
else
    # no sshpass on this box: the pty-based substitute feeds the ssh password itself (issue 35)
    python3 "$(cd "$(dirname "$0")" && pwd)/ssh-run.py" "$CMD"
fi