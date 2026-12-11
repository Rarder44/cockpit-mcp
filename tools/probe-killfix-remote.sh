#!/usr/bin/env bash
# Payload; runs ON the target as root (ship it, then: remote-status.sh "bash /tmp/probe-killfix.sh").
# Purpose: close the signal hole found in issues/sandbox-can-signal-root-host-processes.md.
#          Today the read_only tier runs as root, so same-uid signaling reaches root-owned host
#          processes (kill -0 1 succeeds) even with CAP_KILL dropped. Proposed fix: run the
#          sandbox as unprivileged uid 65534 carrying CAP_DAC_READ_SEARCH as an ambient capability,
#          with bwrap --unshare-user. This probe measures both recipes side by side.
#
# Method notes (same rules as probe-capkill-remote.sh):
#  - two victims: pid 1 (root-owned, the hole) and a nobody-owned sleep (the already-fixed case)
#  - a control: the sandbox's own child must stay killable, or the fix is useless
#  - every BLOCKED must be believable: the same action is run outside the sandbox first
set -u
B=$(command -v bwrap) || { echo "bwrap missing"; exit 1; }
SP=$(command -v setpriv) || { echo "setpriv missing"; exit 1; }

BASE=(--ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp)

# ===== victims =====
setpriv --reuid=65534 --regid=65534 --clear-groups sleep 300 &
VICTIM=$!
sleep 0.5
kill -0 "$VICTIM" 2>/dev/null || { echo "could not start a nobody-owned victim"; exit 1; }
echo "victim-nobody: pid $VICTIM   victim-root: pid 1   we are uid $(id -u)"
echo

KILL_ROOT="kill -0 1 2>/dev/null && echo OK || echo BLOCKED"
KILL_NOBODY="kill -0 $VICTIM 2>/dev/null && echo OK || echo BLOCKED"
OWN_CHILD='sleep 5 & P=$!; sleep 0.2; kill -0 $P 2>/dev/null && echo OK || echo BLOCKED'
READ_SHADOW="head -c 6 /etc/shadow >/dev/null 2>&1 && echo OK || echo BLOCKED"
WRITE_ETC="touch /etc/killfix-probe 2>/dev/null && echo WROTE || echo EROFS"
PS_COUNT="ls /proc | grep -c '^[0-9]'"
# a real host pid to target: the victim's number is used for the pid-namespace variant
HOST_PID="$VICTIM"

echo "=== controls outside the sandbox"
printf '  %-34s ' "kill -0 1 (host root):";        eval "$KILL_ROOT"
printf '  %-34s ' "kill -0 $VICTIM (host root):";  eval "$KILL_NOBODY"
printf '  %-34s ' "read /etc/shadow (host root):"; eval "$READ_SHADOW"
HOST_PS=$($PS_COUNT)
echo "  host processes: $HOST_PS"
echo

run_variant() {
    local label="$1"; shift
    echo "=== $label"
    local out
    out=$("$@" 2>&1); local rc=$?
    if [ $rc -ne 0 ] && [ -z "$out" ]; then
        printf '  %-34s SANDBOX FAILED TO START\n' "all probes"; return
    fi
    local last
    for probe in "signal-root(pid1):$KILL_ROOT" "signal-nobody:$KILL_NOBODY" \
                 "signal-own-child:$OWN_CHILD" "read-shadow:$READ_SHADOW" \
                 "write-etc:$WRITE_ETC" "ps-count:$PS_COUNT"; do
        local name="${probe%%:*}" cmd="${probe#*:}" r
        r=$("$@" -- /bin/sh -c "$cmd" 2>&1 | tail -1); r=${r:-<no output>}
        printf '  %-34s %s\n' "$name" "$r"
    done
}

# the helper above needs the argv as a list; simpler: two explicit variant blocks

echo "=== variant 1: current recipe (root + capsh --drop=cap_kill)"
v1() { "$B" "${BASE[@]}" capsh --drop=cap_kill -- -c "$1" 2>&1 | tail -1; }
printf '  %-34s %s\n' "signal-root(pid1)"     "$(v1 "$KILL_ROOT")"
printf '  %-34s %s\n' "signal-nobody"         "$(v1 "$KILL_NOBODY")"
printf '  %-34s %s\n' "signal-own-child"      "$(v1 "$OWN_CHILD")"
printf '  %-34s %s\n' "read-shadow"           "$(v1 "$READ_SHADOW")"
printf '  %-34s %s\n' "write-etc"             "$(v1 "$WRITE_ETC")"
printf '  %-34s %s\n' "ps-count (host: $HOST_PS)" "$(v1 "$PS_COUNT")"
echo "  caps: $(v1 'grep CapEff /proc/self/status')"
echo

echo "=== environment"
printf '  %-34s %s\n' "bwrap binary" "$(ls -l "$B" | awk '{print $1}')"
printf '  %-34s %s\n' "setcap present" "$(command -v setcap || echo NO)"
printf '  %-34s %s\n' "bwrap version" "$($B --version 2>&1 | head -1)"
echo

# variant 2 (ambient caps directly on bwrap) FAILED in the first run of this probe:
#   bwrap: Unexpected capabilities but not setuid, old file caps config?
# so the non-root idea continues as variant 3: the capability rides on the binary as a FILE cap,
# which is the "file caps config" bwrap explicitly allows.
echo "=== variant 3: setcap on a bwrap copy + setpriv 65534 + bwrap --unshare-user"
if command -v setcap >/dev/null; then
    cp "$B" /tmp/bwrap-killfix && chmod +x /tmp/bwrap-killfix
    setcap cap_dac_read_search+ep /tmp/bwrap-killfix && echo "  setcap ok: $(getcap /tmp/bwrap-killfix)"
    v3base=(setpriv --reuid=65534 --regid=65534 --clear-groups /tmp/bwrap-killfix --unshare-user "${BASE[@]}")
    smoke=$("${v3base[@]}" -- /bin/sh -c "echo started" 2>&1 | tail -1)
    printf '  %-34s %s\n' "smoke test" "$smoke"
    if [ "$smoke" = "started" ]; then
        v3() { "${v3base[@]}" -- /bin/sh -c "$1" 2>&1 | tail -1; }
        printf '  %-34s %s\n' "signal-root(host pid $HOST_PID)" "$(v3 "kill -0 $HOST_PID 2>/dev/null && echo OK || echo BLOCKED")"
        printf '  %-34s %s\n' "signal-nobody"         "$(v3 "$KILL_NOBODY")"
        printf '  %-34s %s\n' "signal-own-child"      "$(v3 "$OWN_CHILD")"
        printf '  %-34s %s\n' "read-shadow"           "$(v3 "$READ_SHADOW")"
        printf '  %-34s %s\n' "write-etc"             "$(v3 "$WRITE_ETC")"
        printf '  %-34s %s\n' "ps-count (host: $HOST_PS)" "$(v3 "$PS_COUNT")"
        echo "  caps: $(v3 'grep CapEff /proc/self/status')"
        echo "  uid:  $(v3 'id')"
    fi
    rm -f /tmp/bwrap-killfix
else
    echo "  skipped: setcap missing"
fi
echo

# variant 4: keep the current root recipe, add --unshare-pid. Host processes stay VISIBLE (the
# ro-bound /proc still lists them: the exact view survives) but their pids are not addressable
# from the child pid namespace, so kill() cannot reach them. Own children stay killable.
echo "=== variant 4: current recipe + --unshare-pid (victim host pid $HOST_PID)"
v4() { "$B" "${BASE[@]}" --unshare-pid capsh --drop=cap_kill -- -c "$1" 2>&1 | tail -1; }
smoke=$(v4 "echo started")
printf '  %-34s %s\n' "smoke test" "$smoke"
if [ "$smoke" = "started" ]; then
    printf '  %-34s %s\n' "signal-host-pid($HOST_PID)" "$(v4 "kill -0 $HOST_PID 2>/dev/null && echo OK || echo BLOCKED")"
    printf '  %-34s %s\n' "signal-own-child"      "$(v4 "$OWN_CHILD")"
    printf '  %-34s %s\n' "read-shadow"           "$(v4 "$READ_SHADOW")"
    printf '  %-34s %s\n' "write-etc"             "$(v4 "$WRITE_ETC")"
    printf '  %-34s %s\n' "ps-count (host: $HOST_PS)" "$(v4 "$PS_COUNT")"
    echo "  note: inside, pid 1 is the sandbox's own init; the host victim is $HOST_PID"
fi

kill "$VICTIM" 2>/dev/null; wait "$VICTIM" 2>/dev/null
echo "(victim cleaned up)"