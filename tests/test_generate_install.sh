#!/usr/bin/env bash
#
# One feature: tools/generate_install.sh produces the release artifacts correctly.
#
#   bash tests/test_generate_install.sh
#
# Checks, without network and without root: the dist files exist, the zip has the expected
# entries with VERSION/UPDATE_REPO injected into the staged version.js, and dist/install.sh
# is the pure installer carrying the version.
set -u
cd "$(dirname "$0")/.."

passed=0; failed=0
check() {  # check <name> <condition-exit-code>
    if [ "$2" -eq 0 ]; then echo "  PASS  $1"; passed=$((passed+1));
    else echo "  FAIL  $1"; failed=$((failed+1)); echo; echo "SUMMARY: stopping at the first failure"; exit 1; fi
}

V=42
bash tools/generate_install.sh -V "$V" -R Rarder44/cockpit-mcp >/dev/null

check "dist/install.sh exists"            $([ -f dist/install.sh ]; echo $?)
check "dist zip exists"                   $([ -f "dist/cockpit-mcp-v${V}.zip" ]; echo $?)
check "install.sh carries the version"    $(grep -q "VERSION=\"$V\"" dist/install.sh; echo $?)
check "install.sh carries the repo"       $(grep -q 'REPO="Rarder44/cockpit-mcp"' dist/install.sh; echo $?)
check "install.sh downloads the zip"      $(grep -q 'ZIP="cockpit-mcp-v${VERSION}.zip"' dist/install.sh; echo $?)
check "install.sh is a pure installer (no repo files referenced by path)" \
    $(grep -q 'HERE=' dist/install.sh; [ $? -eq 1 ]; echo $?)

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
python3 -m zipfile -e "dist/cockpit-mcp-v${V}.zip" "$WORK"

check "zip has the page files"            $([ -f "$WORK/plugin/index.html" ] && [ -f "$WORK/plugin/app.js" ] && [ -f "$WORK/plugin/version.js" ]; echo $?)
# every daemon module of the repo must be in the zip: v30 shipped without docker_ro_proxy.py and
# the daemon died with an ImportError on the first update after it (issue 44).
miss=0
for f in daemon/*.py; do
    [ -f "$WORK/$f" ] || { miss=1; echo "  missing from zip: $f"; }
done
check "zip has every daemon/*.py module" $miss
check "zip has the config default"        $([ -f "$WORK/config-DEFAULT.ini" ]; echo $?)
check "zip has no __pycache__"            $(find "$WORK" -name __pycache__ | grep -q .; [ $? -eq 1 ]; echo $?)
check "staged version.js has VERSION $V"      $(grep -q "^var VERSION = \"$V\";" "$WORK/plugin/version.js"; echo $?)
check "staged version.js has UPDATE_REPO" $(grep -q '^var UPDATE_REPO = "Rarder44/cockpit-mcp";' "$WORK/plugin/version.js"; echo $?)
check "the installer runs the plugin installer" $(grep -q 'sh "$WORK/plugin/install.sh"' dist/install.sh; echo $?)
check "the installer is POSIX sh (no bash-only flags)" \
    $(grep -q 'pipefail\|#!/bin/bash' dist/install.sh; [ $? -eq 1 ]; echo $?)
# from inside the extracted zip the installer must find daemon/ (sibling of plugin/) and copy it
check "the plugin installer copies the daemon when next to it" \
    $(bash "$WORK/plugin/install.sh" --dry-run 2>&1 | grep -q "install daemon code in /usr/share/cockpit-mcp-daemon"; echo $?)

echo
echo "SUMMARY: $passed passed, $failed failed"