#!/usr/bin/env bash
#
# Installs the cockpit-mcp daemon on this host. The Cockpit page runs this as root after the
# operator presses "Install"; it is never run silently on page load.
#
# Usage:   sudo install.sh [--dry-run] [--config PATH]
#          --dry-run  print what would happen and touch nothing (this is what the tests use)
#
# Every step reports its own result and the script ends with a summary, so a partial failure says
# what is missing instead of leaving a half-installed system.
set -u

DRY=0
CONFIG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY=1 ;;
        --config)  CONFIG="$2"; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

# Where things live. /run holds the socket because the page connects to it there.
LIBDIR=/var/lib/cockpit-mcp
RUNDIR=/run/cockpit-mcp
UNIT=/etc/systemd/system/cockpit-mcp.service
CONF=${CONFIG:-/etc/cockpit-mcp/config.ini}
HERE=$(cd "$(dirname "$0")" && pwd)

ok=0; bad=0; skipped=0
say()  { echo "  [ok]    $1"; ok=$((ok+1)); }
fail() { echo "  [FAIL]  $1"; bad=$((bad+1)); }
note() { echo "  [skip]  $1"; skipped=$((skipped+1)); }

run() {  # run <description> <command...>
    local desc="$1"; shift
    if [ "$DRY" = 1 ]; then echo "  [dry]   $desc: $*"; ok=$((ok+1)); return 0; fi
    if "$@" >/dev/null 2>&1; then say "$desc"; else fail "$desc"; fi
}

if [ "$(id -u)" != 0 ] && [ "$DRY" != 1 ]; then
    echo "This must run as root. Try: sudo $0" >&2
    exit 1
fi

echo "=== cockpit-mcp installer$([ "$DRY" = 1 ] && echo ' (dry run, nothing will change)')"

echo "--- containment dependencies"
# bubblewrap is the whole containment mechanism, capsh drops CAP_KILL, setpriv switches to the user
# tier. Without bubblewrap the read_only tier REFUSES to run rather than weakening itself.
pick=""
for pm in apk dnf apt-get; do command -v "$pm" >/dev/null 2>&1 && { pick="$pm"; break; }; done
if [ -z "$pick" ]; then
    fail "no package manager found (apk/dnf/apt-get); install bubblewrap manually"
else
    case "$pick" in
        apk)
            for p in bubblewrap libcap-utils util-linux; do
                run "install $p" "$pick" add --no-cache "$p"
            done ;;
        dnf)
            for p in bubblewrap libcap-utils util-linux; do
                run "install $p" "$pick" install -y "$p"
            done ;;
        apt-get)
            run "update index" "$pick" update -qq
            for p in bubblewrap libcap-utils util-linux; do
                run "install $p" "$pick" install -y "$p"
            done ;;
    esac
fi

for b in bwrap capsh setpriv; do
    command -v "$b" >/dev/null 2>&1 && say "$b is available" \
        || note "$b missing (the read_only tier needs bwrap; capsh and setpriv degrade with a warning)"
done

echo "--- directories"
run "create $LIBDIR" mkdir -p "$LIBDIR"
run "create $RUNDIR" mkdir -p "$RUNDIR"

echo "--- daemon code"
# Il systemd unit avvia il daemon da qui. La directory esiste accanto AL PACCHETTO solo quando
# questo viene eseguito da uno zip di rilascio estratto (daemon/ e' sibling di plugin/ dentro
# lo zip, vedi tools/generate_install.sh): e' il passo che rende un aggiornamento completo.
# Dal pacchetto cockpit installato non c'e', e si salta.
DDEST=/usr/share/cockpit-mcp-daemon
if [ -d "$HERE/../daemon" ]; then
    run "create $DDEST" mkdir -p "$DDEST"
    run "install daemon code in $DDEST" cp -a "$HERE/../daemon/." "$DDEST/"
    # La cache di byte compiled di un'altra macchina non serve a questa.
    run "drop stale __pycache__" rm -rf "$DDEST/__pycache__"
else
    note "no daemon/ next to the package, assuming it is already in $DDEST"
fi

echo "--- configuration"
if [ -f "$CONF" ]; then
    note "$CONF already exists, leaving it alone"
else
    # the defaults ship inside the plugin directory
    src=""
    for c in "$HERE/../config-DEFAULT.ini" "$HERE/config-DEFAULT.ini" "$CONF"; do
        [ -f "$c" ] && { src="$c"; break; }
    done
    if [ -n "$src" ]; then
        run "create $(dirname "$CONF")" mkdir -p "$(dirname "$CONF")"
        run "copy defaults from $src" cp "$src" "$CONF"
    else
        fail "cannot find config-DEFAULT.ini next to the plugin; write $CONF by hand"
    fi
fi

echo "--- systemd unit"
if command -v systemctl >/dev/null 2>&1; then
    if [ "$DRY" = 1 ]; then
        echo "  [dry]   write $UNIT and enable+start cockpit-mcp.service"
        ok=$((ok+1))
    else
        cat > "$UNIT" <<UNIT
[Unit]
Description=cockpit-mcp daemon (MCP server for an external LLM)
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -m daemon.main $CONF
WorkingDirectory=/usr/share/cockpit-mcp-daemon
Restart=on-failure
# The daemon binds a loopback port and a unix socket; it does not need more than this.
NoNewPrivileges=no
ProtectHome=read-only

[Install]
WantedBy=multi-user.target
UNIT
        say "wrote $UNIT"
        run "daemon-reload" systemctl daemon-reload
        run "enable cockpit-mcp" systemctl enable cockpit-mcp.service
        run "start cockpit-mcp" systemctl start cockpit-mcp.service
    fi
else
    note "systemd is not present; start the daemon yourself with: python3 -m daemon.main $CONF"
fi

echo
echo "SUMMARY: $ok ok, $bad failed, $skipped skipped"
if [ "$bad" != 0 ]; then
    echo "The installation is incomplete. Fix the [FAIL] lines above and run this again."
    exit 1
fi
echo "Done. The Cockpit page should connect within a few seconds."
