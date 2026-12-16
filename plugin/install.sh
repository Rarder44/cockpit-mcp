#!/bin/sh
#
# Installs the cockpit-mcp daemon on this host. The Cockpit page runs this as root after the
# operator presses "Install"; it is never run silently on page load.
#
# POSIX sh on purpose (issue 21): the page spawns it directly and the updater spawns
# `sh <script>`, so a host without bash must still work. Keep it POSIX: no [[, no arrays,
# no pipefail.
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

run() {  # run <description> <command...> — on failure the command's output is shown, not hidden
    local desc="$1"; shift
    if [ "$DRY" = 1 ]; then echo "  [dry]   $desc: $*"; ok=$((ok+1)); return 0; fi
    local out
    if out=$("$@" 2>&1); then say "$desc"; else
        fail "$desc"
        [ -n "$out" ] && echo "$out" | sed 's/^/           | /'
    fi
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
    # Il nome del pacchetto per capsh cambia per distro; e' gia' presente sulla
    # maggior parte dei sistemi, quindi si installa solo se manca.
    case "$pick" in
        apk)     cap_pkg=libcap-utils ;;
        dnf)     cap_pkg=libcap ;;
        apt-get) cap_pkg=libcap2-bin ;;
    esac
    deps="bubblewrap util-linux"
    command -v capsh >/dev/null 2>&1 || deps="$deps $cap_pkg"
    case "$pick" in
        apk)
            for p in $deps; do run "install $p" "$pick" add --no-cache "$p"; done ;;
        dnf)
            for p in $deps; do run "install $p" "$pick" install -y "$p"; done ;;
        apt-get)
            run "update index" "$pick" update -qq
            for p in $deps; do run "install $p" "$pick" install -y "$p"; done ;;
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
# Il systemd unit avvia il daemon da qui. Tre vie per popolarlo, in ordine:
#   1. daemon/ sibling del pacchetto: si corre dallo zip di rilascio estratto (issue 15).
#   2. nessun daemon/ locale (pulsante Install della pagina, installazione manuale):
#      si scarica il daemon dall'ultimo release su GitHub (curl + API + zipfile).
#   3. --dry-run: si stampa solo cosa farebbe.
DDEST=${DDEST:-/usr/share/cockpit-mcp-daemon}
UPDATE_REPO=Rarder44/cockpit-mcp

fetch_daemon() {  # scarica e installa il daemon dall'ultimo release GitHub
    local api zip_name version work
    api="https://api.github.com/repos/$UPDATE_REPO/releases/latest"
    if [ "$DRY" = 1 ]; then
        echo "  [dry]   download the daemon from the latest $UPDATE_REPO release ($api)"
        ok=$((ok+1)); return 0
    fi
    # Il tag e' "vN": la cartella del download usa il tag, lo zip il numero nudo.
    zip_name=$(curl -fsSL "$api" \
        | python3 -c 'import json,sys; r=json.load(sys.stdin); print(r["tag_name"])' 2>/dev/null) \
        || { fail "cannot read the latest release from GitHub (is there at least one?)"; return 1; }
    version=${zip_name#v}
    work=$(mktemp -d)
    curl -fsSL "https://github.com/$UPDATE_REPO/releases/download/$zip_name/cockpit-mcp-v$version.zip" -o "$work/d.zip" \
        && python3 -m zipfile -e "$work/d.zip" "$work" \
        && mkdir -p "$DDEST/daemon" \
        && cp -a "$work/daemon/." "$DDEST/daemon/" \
        && rm -rf "$DDEST/daemon/__pycache__" \
        && say "daemon code from release $zip_name installed in $DDEST/daemon" \
        || fail "cannot download/install the daemon from release $zip_name"
    rm -rf "$work"
}

if [ -d "$HERE/../daemon" ]; then
    # Il unit fa `python3 -m daemon.main` da DDEST: serve la sottocartella daemon/, non i file
    # copati nudi dentro DDEST (issue 16: cosi' finiva con "No module named 'daemon'").
    run "create $DDEST/daemon" mkdir -p "$DDEST/daemon"
    run "install daemon code in $DDEST/daemon" cp -a "$HERE/../daemon/." "$DDEST/daemon/"
    # La cache di byte compiled di un'altra macchina non serve a questa.
    run "drop stale __pycache__" rm -rf "$DDEST/daemon/__pycache__"
else
    # Plugin-only install (pulsante Install della pagina, updater, installazione manuale dalla
    # sola cartella del plugin): ogni release contiene anche daemon code nuovo, quindi si
    # scarica e si reinstalla SEMPRE. Il vecchio "gia' installato, lascio stare" faceva si' che
    # un aggiornamento non toccava mai il daemon (issue 21: la EACCES della socket restava).
    fetch_daemon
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

echo "--- sandbox user (issue 47)"
# The user tier runs as a dedicated system account: it is in no supplementary groups (the host's
# standard user might be - measured: neo is in the docker group) and its own home is the only
# writable place, so the model cannot touch the operator's personal files.
SANDBOX_USER=cockpit-mcp
SANDBOX_HOME=/home/cockpit-mcp
# The account needs its OWN group first: measured on the live host, useradd -r without an
# explicit group gave it the crontab gid (GID collision), and /var/spool/cron/crontabs is
# group-writable for crontab. The tier's ro / stops writes anyway, but the gid must not be there.
if ! getent group "$SANDBOX_USER" >/dev/null 2>&1; then
    if command -v groupadd >/dev/null 2>&1; then
        run "create group $SANDBOX_USER" groupadd -r "$SANDBOX_USER"
    elif command -v addgroup >/dev/null 2>&1; then
        run "create group $SANDBOX_USER" addgroup -S "$SANDBOX_USER"
    else
        note "no groupadd/addgroup on this host: create the $SANDBOX_USER group by hand"
    fi
fi
if id -u "$SANDBOX_USER" >/dev/null 2>&1; then
    note "$SANDBOX_USER already exists"
    # repair a wrong primary group (the live host's account got crontab by collision)
    if [ "$(id -gn "$SANDBOX_USER" 2>/dev/null)" != "$SANDBOX_USER" ] \
       && command -v usermod >/dev/null 2>&1 \
       && getent group "$SANDBOX_USER" >/dev/null 2>&1; then
        run "fix $SANDBOX_USER primary group" usermod -g "$SANDBOX_USER" "$SANDBOX_USER"
    fi
elif command -v useradd >/dev/null 2>&1; then
    run "create $SANDBOX_USER" useradd -r -m -d "$SANDBOX_HOME" -s /usr/sbin/nologin \
        -g "$SANDBOX_USER" "$SANDBOX_USER"
elif command -v adduser >/dev/null 2>&1; then
    # busybox adduser: -S system, -D no password, -H no home; the home is created below anyway
    run "create $SANDBOX_USER" adduser -S -D -H -s /usr/sbin/nologin \
        -G "$SANDBOX_USER" "$SANDBOX_USER"
else
    note "no useradd/adduser on this host: create $SANDBOX_USER by hand"
fi
if [ ! -d "$SANDBOX_HOME" ]; then
    run "create $SANDBOX_HOME" mkdir -p "$SANDBOX_HOME"
fi
if id -u "$SANDBOX_USER" >/dev/null 2>&1 && [ -d "$SANDBOX_HOME" ]; then
    if [ "$DRY" = 1 ]; then
        echo "  [dry]   chown $SANDBOX_HOME"; ok=$((ok+1))
    else
        chown -R "$SANDBOX_USER" "$SANDBOX_HOME" 2>/dev/null \
            && say "chown $SANDBOX_HOME" || note "chown $SANDBOX_HOME failed; fix by hand"
    fi
fi

# Targeted migration of an existing config (issue 47): add user_name if absent, repoint user_home
# only when it is still the old default. An operator who changed it gets a note, never an edit.
if [ -f "$CONF" ]; then
    if grep -q '^\[sandbox\]' "$CONF"; then
        if ! grep -q '^user_name' "$CONF"; then
            run "add user_name to [sandbox]" sed -i "/^\[sandbox\]/a user_name = $SANDBOX_USER" "$CONF"
        fi
        if grep -q '^user_home = /home$' "$CONF"; then
            run "repoint user_home" sed -i "s|^user_home = /home$|user_home = $SANDBOX_HOME|" "$CONF"
        elif grep -q '^user_home' "$CONF"; then
            note "user_home was set deliberately; leaving it alone (issue 47)"
        fi
    else
        note "no [sandbox] section in $CONF; add user_name/user_home by hand (issue 47)"
    fi
fi

echo "--- systemd unit"
if command -v systemctl >/dev/null 2>&1; then
    if [ "$DRY" = 1 ]; then
        echo "  [dry]   write $UNIT and enable+restart cockpit-mcp.service"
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
# NOTE: no ProtectHome here on purpose. ProtectHome=read-only ro-binds /home and /root in the
# daemon's mount namespace; bwrap copies that tree into every sandbox, and the user tier's
# --bind /home /home then copies the ro flag (issues/43-user-tier-home-blocked-by-protecthome.md).
# The sandbox recipe is the security boundary, not ProtectHome.

[Install]
WantedBy=multi-user.target
UNIT
        say "wrote $UNIT"
        run "daemon-reload" systemctl daemon-reload
        run "enable cockpit-mcp" systemctl enable cockpit-mcp.service
        # restart, not start: su un servizio gia' attivo "start" e' un no-op e il processo
        # vecchio (col codice vecchio) continuerebbe a girare per sempre (issue 21).
        run "restart cockpit-mcp" systemctl restart cockpit-mcp.service
        # issue 71: restart returns as soon as the process is FORKED (Type=simple): a daemon
        # that dies right after - bad config, crash loop - must not be reported as installed.
        # Give it ~1s to prove itself, then poll tightly with a short cap (AGENTS.md: check
        # that the action actually started, fail fast, no fixed sleeps). Success = the unit is
        # active AND the control socket the page dials exists. When it did not: [FAIL] plus the
        # journal - the place a startup failure is written (issue 70 puts the reason in the log
        # file too, but the journal is what the operator can read right here).
        sleep 1
        alive=0
        i=0
        while [ "$i" -lt 8 ]; do
            if systemctl is-active --quiet cockpit-mcp.service \
               && [ -S "$RUNDIR/daemon.sock" ]; then
                alive=1
                break
            fi
            sleep 0.25 2>/dev/null || sleep 1
            i=$((i+1))
        done
        if [ "$alive" = 1 ]; then
            say "cockpit-mcp is running and the control socket is there"
        else
            fail "cockpit-mcp is NOT running after the restart"
            if command -v journalctl >/dev/null 2>&1; then
                echo "           journalctl -u cockpit-mcp says why:"
                journalctl -u cockpit-mcp -n 20 --no-pager 2>/dev/null | sed 's/^/           | /'
            else
                note "journalctl is not available; try: systemctl status cockpit-mcp"
            fi
        fi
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
