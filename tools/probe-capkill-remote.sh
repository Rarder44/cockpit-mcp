#!/usr/bin/env bash
# Payload; runs ON the target as root.
# Purpose: can the read-only tier keep reading everything (CAP_DAC_READ_SEARCH) while being unable
#          to signal processes (CAP_KILL dropped)?
#
# Method notes:
#  - kill() on a process owned by the SAME uid works without CAP_KILL, so a root-owned victim proves
#    nothing. The victim is therefore owned by nobody (uid 65534).
#  - Alpine's capsh wants `-- -c "cmd"`, not `-- /bin/sh -c "cmd"`. Passing a shell after `--`
#    makes it exec /bin/sh as a *script* and fails with "cannot execute binary file".
set -u
B=$(command -v bwrap)
RO=(--ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --unshare-net)

setpriv --reuid=65534 --regid=65534 --clear-groups sleep 300 &
VICTIM=$!
sleep 1
kill -0 "$VICTIM" 2>/dev/null || { echo "could not start a nobody-owned victim"; exit 1; }
echo "victim: pid $VICTIM uid $(stat -c %u /proc/$VICTIM)   (we are uid $(id -u))"
echo

KILL_CMD="kill -0 $VICTIM 2>/dev/null && echo OK || echo BLOCKED"
READ_CMD="head -c 6 /etc/shadow >/dev/null 2>&1 && echo OK || echo BLOCKED"

echo "=== inside the read-only sandbox"
# two probes per variant, because the command run inside differs
probe2() {
    local label="$1"; shift
    local k r
    k=$("$B" "${RO[@]}" "$@" "$KILL_CMD" 2>&1 | tail -1)
    printf '  %-26s signal:%-8s\n' "$label" "$k"
}
probe2 "full caps (baseline)" /bin/sh -c
probe2 "capsh drop=cap_kill"  capsh --drop=cap_kill -- -c

probe3() {
    local label="$1"; shift
    local r
    r=$("$B" "${RO[@]}" "$@" "$READ_CMD" 2>&1 | tail -1)
    printf '  %-26s read-shadow:%s\n' "$label" "$r"
}
probe3 "full caps (baseline)" /bin/sh -c
probe3 "capsh drop=cap_kill"  capsh --drop=cap_kill -- -c

echo
echo "=== capabilities inside each variant"
echo "  baseline:"
"$B" "${RO[@]}" /bin/sh -c "grep Cap /proc/self/status" 2>&1 | sed 's/^/    /'
echo "  with capsh --drop=cap_kill:"
"$B" "${RO[@]}" capsh --drop=cap_kill -- -c "grep Cap /proc/self/status" 2>&1 | sed 's/^/    /'

kill "$VICTIM" 2>/dev/null; wait "$VICTIM" 2>/dev/null
echo "(victim cleaned up)"
