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

echo
echo "SUMMARY: $passed passed, 0 failed"