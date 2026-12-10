#!/usr/bin/env bash
# Payload for the final recipe verification; runs ON the target as root.
# Purpose: prove the exact bwrap argument list the read-only tier will use, and prove that the
#          --tmpfs /run/dbus punch must be added conditionally.
set -u
B=$(command -v bwrap)

show() {  # show <label> <command-run-inside-sandbox>
    printf '  %-24s %s\n' "$1:" "$(eval "$2" 2>&1 | head -1)"
}

echo "=== A) recipe WITHOUT the dbus punch (this machine has no dbus)"
"$B" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --unshare-net /bin/sh -s <<'IN'
echo "  write /etc:            $(echo x > /etc/x 2>&1 | head -1)"
echo "  write /usr:            $(echo x > /usr/x 2>&1 | head -1)"
echo "  write /proc/sys:       $(echo x > /proc/sys/kernel/domainname 2>&1 | head -1)"
echo "  write /proc/sysrq:     $(echo x > /proc/sysrq-trigger 2>&1 | head -1)"
echo "  /dev/sda present:      $(ls /dev/sda 2>&1 | head -1)"
echo "  read /etc/shadow:      $(head -c 20 /etc/shadow)"
echo "  read /var/log:         $(ls /var/log 2>/dev/null | wc -l) entries"
echo "  processes visible:     $(ls -d /proc/[0-9]* | wc -l)  (host: $(echo HOSTN))"
echo "  write /tmp (allowed):  $(echo ok > /tmp/t && cat /tmp/t)"
IN

echo
echo "=== B) same recipe WITH the punch, after creating /run/dbus"
mkdir -p /run/dbus
"$B" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --tmpfs /run/dbus --unshare-net \
    /bin/sh -s <<'IN'
echo "  dbus dir inside:       $(ls -A /run/dbus 2>/dev/null | wc -l) entries (want 0)"
echo "  /run still readable:   $(ls /run 2>/dev/null | wc -l) entries"
echo "  write /etc:            $(echo x > /etc/x 2>&1 | head -1)"
IN

echo
echo "=== C) what happens if the punch is requested but the dir is absent"
rmdir /run/dbus 2>/dev/null
"$B" --ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp --tmpfs /run/dbus --unshare-net \
    /bin/true 2>&1 | head -1 | sed 's/^/  /'
echo "  -> the arg list must be built conditionally: only punch paths that exist"

echo
echo "=== D) restore sanity"
echo "  host process count:    $(ls -d /proc/[0-9]* | wc -l)"
echo "  domainname restored:   [$(cat /proc/sys/kernel/domainname)]"
