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

echo
echo "SUMMARY: $passed passed, 0 failed"