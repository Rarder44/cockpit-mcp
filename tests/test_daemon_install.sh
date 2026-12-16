#!/usr/bin/env bash
#
# One feature: install.sh puts the daemon code where `python3 -m daemon.main` can find it,
# i.e. in a daemon/ SUBDIRECTORY of the work dir — not flat inside it (issue 16/17 bug: the
# unit's WorkingDirectory must contain a package named daemon).
#
#   bash tests/test_daemon_install.sh
set -u
cd "$(dirname "$0")/.."

passed=0
check() {
    if [ "$2" -eq 0 ]; then echo "  PASS  $1"; passed=$((passed+1));
    else echo "  FAIL  $1"; echo; echo "SUMMARY: stopping at the first failure"; exit 1; fi
}

# ===== the layout the unit needs, proven with the real python =====
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/dest/daemon"
cp -a daemon/. "$WORK/dest/daemon/"
( cd "$WORK/dest" && python3 -c "import daemon.main" >/dev/null 2>&1 )
check "a daemon/ subdir makes 'daemon.main' importable" $?
# and the negative control: flat copy does NOT work (this was the bug)
mkdir -p "$WORK/flat"
cp -a daemon/. "$WORK/flat/"
( cd "$WORK/flat" && python3 -c "import daemon.main" >/dev/null 2>&1 )
[ $? -ne 0 ]
check "a flat copy does NOT (the old bug)" $?

# ===== what install.sh actually plans to do =====
OUT=$(DDEST="$WORK/dest" bash plugin/install.sh --dry-run 2>&1)
check "install.sh targets the daemon/ subdirectory" \
    $(echo "$OUT" | grep -q "cp -a .*/daemon/. $WORK/dest/daemon/"; echo $?)
check "install.sh creates the daemon/ subdirectory first" \
    $(echo "$OUT" | grep -q "create $WORK/dest/daemon"; echo $?)

# ===== issue 21: updates must REFRESH the daemon, and RESTART the service =====
# The plugin directory alone (no sibling daemon/, like the page's Install button) used to say
# "already installed, leaving it alone": an update then never touched the daemon code, and
# `systemctl start` never restarted the running one.
# (checked on the script, not the dry-run output: this machine may not have systemctl)
check "the unit step restarts instead of starts" \
    $(grep -q 'systemctl restart cockpit-mcp.service' plugin/install.sh; echo $?)
check "it no longer runs a no-op start" \
    $(grep -q 'systemctl start cockpit-mcp.service' plugin/install.sh; [ $? -eq 1 ]; echo $?)

LONELY=$(mktemp -d)
mkdir -p "$LONELY/plugin" "$WORK/dest2/daemon"
cp plugin/install.sh "$LONELY/plugin/"
touch "$WORK/dest2/daemon/main.py"   # a previous install is sitting there
OUT2=$(DDEST="$WORK/dest2" sh "$LONELY/plugin/install.sh" --dry-run 2>&1)
check "an existing daemon is refreshed, not left alone" \
    $(echo "$OUT2" | grep -q "download the daemon from the latest"; echo $?)
check "the old 'leaving it alone' is gone" \
    $(echo "$OUT2" | grep -q "already has the daemon code"; [ $? -eq 1 ]; echo $?)

# and the script must be runnable by sh alone (hosts without bash): POSIX syntax check
sh -n plugin/install.sh
check "install.sh is valid POSIX sh" $?

# ===== issue 71: a daemon that does not STAY up must fail the install =====
# `systemctl restart` returns 0 the moment the process is forked (Type=simple): the script must
# verify the service is still active AND the control socket exists afterwards, and when it is
# not, dump the journal into the transcript. Functional run with fake bins: pretend root, a
# DEAD systemctl, a journalctl with a marker, a dnf that succeeds. No root, no network (the
# sibling daemon/ path is taken), the real mkdir/chown/groupadd steps fail harmlessly as a
# plain user; ~4s.
FAKE="$WORK/fake71"
mkdir -p "$FAKE"
FAKE_LOG="$FAKE/calls.log"
cat > "$FAKE/id" <<'EOF'
#!/bin/sh
case "$*" in
    "-u cockpit-mcp") echo 12345 ;;
    "-gn cockpit-mcp") echo cockpit-mcp ;;
    *) echo 0 ;;
esac
EOF
cat > "$FAKE/systemctl" <<'EOF'
#!/bin/sh
echo "systemctl $*" >> "$FAKE_LOG"
case "$1" in
    is-active) exit 1 ;;   # the daemon is DEAD: it died right after the fork
    *) exit 0 ;;
esac
EOF
cat > "$FAKE/journalctl" <<'EOF'
#!/bin/sh
echo "fake-journal-marker: the daemon died at startup"
EOF
cat > "$FAKE/dnf" <<'EOF'
#!/bin/sh
exit 0
EOF
chmod +x "$FAKE/id" "$FAKE/systemctl" "$FAKE/journalctl" "$FAKE/dnf"

CONF71="$WORK/conf71.ini"
cat > "$CONF71" <<EOF
[daemon]
socket_path = /run/cockpit-mcp/daemon.sock
[sandbox]
user_name = cockpit-mcp
user_home = /home/cockpit-mcp
EOF

OUT3=$(PATH="$FAKE:$PATH" FAKE_LOG="$FAKE_LOG" DDEST="$WORK/dest3" \
    sh plugin/install.sh --config "$CONF71" 2>&1)
RC3=$?
check "the dead daemon is reported, not passed over" \
    $(echo "$OUT3" | grep -q "cockpit-mcp is NOT running after the restart"; echo $?)
check "the install exits non-zero for it" \
    $( [ "$RC3" != 0 ]; echo $?)
check "the journal is dumped into the transcript" \
    $(echo "$OUT3" | grep -q "fake-journal-marker"; echo $?)
check "the service state was actually queried" \
    $(grep -q "is-active" "$FAKE_LOG"; echo $?)
# and the script still carries the static markers of the check
check "it verifies is-active and the control socket" \
    $(grep -q 'systemctl is-active' plugin/install.sh \
      && grep -q 'daemon.sock' plugin/install.sh; echo $?)

echo
echo "SUMMARY: $passed passed, 0 failed"