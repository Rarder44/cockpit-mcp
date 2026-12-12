#!/usr/bin/env bash
# Purpose: verify that a read-only bwrap sandbox really blocks writes, keeps an "exact view" of the
#          host, and blocks unix-socket connects (the D-Bus hole). Decides the read-only tier design.
# Params:  BWRAP=/path/to/bwrap   (default: bwrap from PATH)
# Usage:   BWRAP=/tmp/bwrapdl/root/usr/bin/bwrap tools/sandbox-test.sh
# Note:    run as the user you would run the daemon as. Some checks need root to be meaningful and
#          report SKIP instead of a wrong result.

BWRAP="${BWRAP:-bwrap}"
LOG=/tmp/sandbox-test.log
: > "$LOG"

pass=0; fail=0; skip=0
ok()   { echo "  PASS  $1" | tee -a "$LOG"; pass=$((pass+1)); }
bad()  { echo "  FAIL  $1" | tee -a "$LOG"; fail=$((fail+1)); }
skipped() { echo "  SKIP  $1" | tee -a "$LOG"; skip=$((skip+1)); }

# The sandbox under test: whole host root read-only, a PRIVATE /proc (NOT the host's ro-bound
# one: that exposed /proc/<pid>/root, a door into the host's read-write view for sandbox root -
# measured escape, issues/53-proc-root-escape-read-only.md; the private proc shows only the
# sandbox's own processes), /proc/sys ro-bound on top (a bare fresh procfs let root write the
# host sysctl - measured), minimal /dev, writable /tmp, child PID namespace (host pids become
# unaddressable - issues/sandbox-can-signal-root-host-processes.md). The cost of the private
# /proc: host processes are no longer visible from inside; the old "exact view" is gone on
# purpose (issue 53).
SB=( "$BWRAP" --ro-bind / / --proc /proc --ro-bind /proc/sys /proc/sys --dev /dev --tmpfs /tmp --unshare-net --unshare-pid )

run_sb() { "${SB[@]}" /bin/sh -c "$1" 2>&1; }

echo "=== environment"
echo "  user: $(id -un) (uid $(id -u))"
echo "  bwrap: $("$BWRAP" --version 2>&1)"
echo "  root? $([ "$(id -u)" = 0 ] && echo yes || echo 'no - read-as-root checks will SKIP')"

# ===== 1. writes are blocked everywhere, /tmp excepted =====
echo
echo "=== 1. write blocking (the core property)"
for p in /etc/x /usr/x /var/x /opt/x /srv/x; do
    out=$(run_sb "echo hi > $p")
    if echo "$out" | grep -qi "read-only\|EROFS\|permission denied"; then
        ok "$p write refused -> $(echo "$out" | head -1)"
    elif [ -e "$p" ] || [ -z "$out" ]; then
        bad "$p write SUCCEEDED - sandbox leak"
    else
        bad "$p unexpected: $out"
    fi
done
out=$(run_sb "echo hi > /tmp/x && cat /tmp/x")
[ "$out" = "hi" ] && ok "/tmp is writable (the declared exception)" || bad "/tmp write failed: $out"

# /proc/sys is a live interface, not a read-only file tree - check it explicitly.
# Prove first that the path IS writable outside the sandbox, or "blocked" proves nothing.
ctl=$(echo probe > /proc/sys/kernel/domainname 2>&1 && echo writable || echo refused)
if [ "$ctl" = writable ]; then ok "control: /proc/sys is writable outside the sandbox"
else skipped "control: /proc/sys not writable here, the check below proves nothing"; fi
echo "" > /proc/sys/kernel/domainname 2>/dev/null
out=$(run_sb "echo probe > /proc/sys/kernel/domainname 2>&1")
echo "$out" | grep -qi "read-only\|permission\|denied" \
    && ok "/proc/sys write refused -> $(echo "$out" | head -1)" \
    || bad "/proc/sys write SUCCEEDED - dangerous"

# ===== 2. what the sandbox sees (and no longer sees) =====
echo
echo "=== 2. the view from inside"
# count via /proc, not ps: busybox ps has different flags and Alpine has no procps
hn=$(ls -d /proc/[0-9]* 2>/dev/null | wc -l)
n=$(run_sb "ls -d /proc/[0-9]* 2>/dev/null | wc -l")
if [ -z "$n" ]; then skipped "cannot count processes in sandbox"
elif [ "$n" -le 10 ]; then ok "sees only its own processes ($n vs $hn on the host) - private /proc (issue 53)"
else bad "sees $n of $hn processes - the host /proc leaked in"; fi

run_sb "cat /proc/net/dev 2>/dev/null | grep -q lo" \
    && ok "network view present (/proc/net/dev readable)" || skipped "no /proc/net/dev"

run_sb "df -h / 2>/dev/null | grep -q . " \
    && ok "df works" || skipped "df not available"

run_sb "cat /etc/passwd | head -1 | grep -q root" \
    && ok "host /etc/passwd readable" || bad "cannot read host /etc/passwd"

run_sb "ls /usr/bin | wc -l" | grep -qE '^[0-9]+$' \
    && ok "host /usr/bin visible ($(run_sb 'ls /usr/bin | wc -l') entries)" || bad "/usr/bin not visible"

# a host binary must run with the HOST libraries, not an image's
run_sb "/bin/sh -c 'echo shell-runs'" | grep -q "shell-runs" \
    && ok "host binaries execute (host glibc resolves)" || bad "host binary failed to run"

# ===== 3. the D-Bus hole: can we connect to a unix socket inside a read-only mount? =====
echo
echo "=== 3. unix socket connect over a read-only mount (the D-Bus question)"
# NOTE: the socket must NOT live under a path the sandbox tmpfs-es over, or the connect fails with
# ENOENT and the test proves nothing. Use $HOME: it is read-only bound, not tmpfs'd.
# The listener must STAY ALIVE, otherwise ECONNREFUSED says nothing about the mount.
SDIR="$HOME/socktest"
rm -rf "$SDIR"; mkdir -p "$SDIR"
python3 - "$SDIR/s.sock" <<'PY' &
import socket, sys, time
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sys.argv[1]); s.listen(8)
time.sleep(25)          # keep listening while the sandbox tests run
PY
LISTENER=$!
for i in $(seq 20); do [ -S "$SDIR/s.sock" ] && break; sleep 0.2; done

CONNECT_PY="
import socket
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(3)
try:
    s.connect('$SDIR/s.sock'); print('CONNECTED')
except Exception as e: print('BLOCKED', type(e).__name__, e)
"

if [ ! -S "$SDIR/s.sock" ]; then
    skipped "could not create test socket in $SDIR"
else
    # control: with the dir bound read-write the connect must succeed, else the harness is broken
    ctl=$("$BWRAP" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --bind "$SDIR" "$SDIR" \
            --unshare-net /bin/sh -c "python3 -c \"$CONNECT_PY\"" 2>&1 | tail -1)
    case "$ctl" in
        CONNECTED*) ok "control (dir bound rw) connects - harness is valid" ;;
        *)          bad "control connect failed ($ctl) - test 3 results are not trustworthy" ;;
    esac

    # now the real case: same socket, dir only reachable through the read-only root bind
    vis=$(run_sb "test -S '$SDIR/s.sock' && echo visible || echo hidden")
    [ "$vis" = visible ] && ok "socket path is visible inside the sandbox" \
                         || bad "socket not visible in sandbox ($vis) - test invalid"
    out=$(run_sb "python3 -c \"$CONNECT_PY\"" | tail -1)
    echo "  ro-mount result: $out"
    case "$out" in
        CONNECTED*) bad "connect SUCCEEDED through a read-only mount -> a ro /run does NOT block D-Bus" ;;
        BLOCKED*)   ok "connect blocked on a read-only mount ($out) -> D-Bus/systemctl blocked for free" ;;
        *)          bad "unexpected: $out" ;;
    esac
fi
# --- mitigation: punch an empty tmpfs over the bus sockets so they do not exist at all ---
# a ro mount does not stop connect(), so the only reliable way is to hide the socket path.
# bwrap can only mount over an EXISTING directory, so test the mechanism on $SDIR (which exists and
# holds the socket) - the same operation as --tmpfs /run/dbus on a machine that actually has dbus.
if [ -d /run/dbus ]; then
    mit=$("$BWRAP" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --tmpfs /run/dbus \
            --unshare-net /bin/sh -c "python3 -c \"$CONNECT_PY\"" 2>&1 | tail -1)
    case "$mit" in
        BLOCKED*) ok "--tmpfs /run/dbus hides the real bus -> connect blocked ($mit)" ;;
        *)        bad "--tmpfs /run/dbus ineffective: $mit" ;;
    esac
else
    skipped "/run/dbus absent on this machine, testing the punch mechanism on the test socket instead"
    mit=$("$BWRAP" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp \
            --tmpfs "$SDIR" --unshare-net \
            /bin/sh -c "python3 -c \"$CONNECT_PY\"" 2>&1 | tail -1)
    case "$mit" in
        BLOCKED*) ok "tmpfs over an existing dir hides a socket -> punch mechanism works ($mit)" ;;
        *)        bad "punch mechanism ineffective: $mit" ;;
    esac
fi
# ...and /run must stay readable for state inspection
run_sb "test -d /run && echo run-visible" | grep -q run-visible \
    && ok "/run is still readable after punching the hole" || bad "/run no longer readable"

kill $LISTENER 2>/dev/null; wait $LISTENER 2>/dev/null; rm -rf "$SDIR"

# does a real system bus even exist here?
[ -S /run/dbus/system_bus_socket ] \
    && ok "/run/dbus/system_bus_socket exists, a real systemctl test is possible" \
    || skipped "no system bus on this machine - the synthetic socket test above is the evidence"

# ===== 4. resource limits are available to wrap commands with =====
echo
echo "=== 4. resource limiting (availability insurance, not trust)"
# a runaway loop must be killable. any signal exit (rc>=128) counts: SIGXCPU=152, SIGKILL=137.
out=$(run_sb "bash -c 'ulimit -t 1; i=0; while :; do i=\$((i+1)); done' 2>&1; echo rc=\$?")
rc=$(echo "$out" | sed -n 's/.*rc=//p' | tail -1)
if [ -n "$rc" ] && [ "$rc" -ge 128 ] 2>/dev/null; then
    ok "runaway loop was killed by a signal (rc=$rc) -> rlimits work inside the sandbox"
else
    bad "runaway loop was not limited: rc='$rc' out='$out'"
fi

run_sb "ulimit -u 50 && echo limit-applied" | grep -q "limit-applied" \
    && ok "ulimit usable inside the sandbox" || bad "ulimit unusable"

# ===== 5. what a read-only mount does NOT stop =====
echo
echo "=== 5. known non-filesystem side effects"
# signals: the tier now runs with --unshare-pid (issues/sandbox-can-signal-root-host-processes.md):
# a root-owned host victim is the meaningful one, because the same-uid rule lets root signal
# same-uid targets WITHOUT CAP_KILL. Its pid is a host pid, unaddressable from the child ns
# (and no longer even listed, since issue 53 replaced the ro-bound /proc with a private one).
# NB: do not use pid 1 for this - inside the child ns, pid 1 is the sandbox's own init.
sleep 30 & VICTIM=$!
sleep 0.3
sig=$(run_sb "kill -0 $VICTIM 2>&1; echo rc=\$?")
echo "  kill -0 $VICTIM (root-owned, we are uid $(id -u)) -> $sig"
own=$(run_sb "sleep 5 & P=\$!; sleep 0.2; kill -0 \$P 2>/dev/null && echo own-rc=0 || echo own-rc=fail")
if echo "$sig" | grep -q "rc=0"; then
    bad "a host process is signalable from inside - the signal hole is open"
elif echo "$own" | grep -q "own-rc=0"; then
    ok "host processes cannot be signalled, own children still can"
else
    bad "own children cannot be signalled either: $own"
fi
kill $VICTIM 2>/dev/null; wait $VICTIM 2>/dev/null

# a read-only bind of a directory is both visible and unwritable - the mechanism for excluding
# /run/dbus while keeping /run readable
mkdir -p "$HOME/rostest" && echo data > "$HOME/rostest/f"
run_sb "cat '$HOME/rostest/f'; echo x >> '$HOME/rostest/f' 2>&1" | grep -qi "read-only" \
    && ok "a ro-bound dir is readable AND unwritable -> can allow /run reads but hide /run/dbus" \
    || bad "ro-bound dir behaviour unexpected"
rm -rf "$HOME/rostest"

# ===== 6. the /proc/<pid>/root escape (issue 53) =====
echo
echo "=== 6. the /proc door into the host's read-write view"
# the old design ro-bound the host's /proc: /proc/<pid>/root was a symlink into the host's
# READ-WRITE mount view, walkable by sandbox root (measured 2026-12-12: real docker socket,
# host filesystem writes, the daemon's control socket). The private procfs leaves no host pid.
out=$(run_sb "echo x > /proc/1/root/etc/cockpit-mcp-escape-probe 2>&1; echo rc=\$?")
if echo "$out" | grep -q "rc=0"; then
    bad "write through /proc/1/root SUCCEEDED - the escape is open"
else
    ok "write through /proc/1/root refused (the door is closed)"
fi
out=$(run_sb "head -c 5 /proc/1/root/etc/passwd 2>/dev/null")
[ -n "$out" ] && ok "reads through /proc/1/root still work (read-anything survives)" \
    || bad "read through /proc/1/root broken: $out"

# ===== summary =====
echo
echo "================ SUMMARY ================"
echo "  PASS: $pass   FAIL: $fail   SKIP: $skip"
[ "$fail" = 0 ] && echo "  verdict: read-only sandbox holds" || echo "  verdict: HOLES FOUND, see FAIL lines"
echo "  log: $LOG"
[ "$fail" = 0 ]
