#!/usr/bin/env bash
# Payload for tools/probe-proc-write.sh; runs ON the target, as root.
# Purpose: find which bwrap option stops root from writing through /proc, and check the other
#          proc write paths.
set -u
B=$(command -v bwrap)

probe() {
    local name="$1"; shift
    local out
    # a benign but real host-affecting write: a sysctl string we can set and read back
    out=$("$B" "$@" /bin/sh -c 'echo probe > /proc/sys/kernel/domainname 2>&1 && echo WROTE || echo blocked' 2>&1 | tail -1)
    printf '  %-42s %s\n' "$name" "$out"
}

base=(--ro-bind / / --dev /dev --tmpfs /tmp --unshare-net)

echo "=== /proc write variants (running as $(id -un))"
probe "fresh --proc /proc"                "${base[@]}" --proc /proc
probe "--ro-bind /proc /proc"             "${base[@]}" --ro-bind /proc /proc
probe "fresh --proc + tmpfs /proc/sys"    "${base[@]}" --proc /proc --tmpfs /proc/sys
probe "ro-bind /proc + tmpfs /proc/sys"   "${base[@]}" --ro-bind /proc /proc --tmpfs /proc/sys
probe "fresh --proc + tmpfs /proc (all)"  "${base[@]}" --proc /proc --tmpfs /proc

echo
echo "=== other proc write paths, using: ro-bind / + tmpfs /proc/sys"
V=(--ro-bind / / --dev /dev --tmpfs /tmp --proc /proc --tmpfs /proc/sys --unshare-net)
for p in /proc/sysrq-trigger /proc/1/mem /proc/self/mem /proc/1/oom_score_adj; do
    out=$("$B" "${V[@]}" /bin/sh -c "echo x > $p 2>&1 && echo WROTE || echo blocked" 2>&1 | tail -1)
    printf '  %-42s %s\n' "write $p" "$out"
done

echo
echo "=== process visibility for each variant"
hn=$(ls -d /proc/[0-9]* 2>/dev/null | wc -l)
for v in "--proc /proc" "--ro-bind /proc /proc"; do
    n=$("$B" "${base[@]}" $v /bin/sh -c 'ls -d /proc/[0-9]* 2>/dev/null | wc -l' 2>&1 | tail -1)
    printf '  %-42s %s processes (host: %s)\n' "$v" "$n" "$hn"
done

echo
echo "=== reading a root-owned file, to confirm the tier still reads everything"
"$B" --ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --unshare-net \
    /bin/sh -c 'head -1 /etc/shadow 2>&1 | cut -c1-30' | sed 's/^/  \/etc\/shadow: /'
