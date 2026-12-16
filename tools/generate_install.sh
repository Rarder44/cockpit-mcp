#!/bin/bash
# Genera gli artifact di rilascio in dist/ (meccanismo di cockpit-avahi):
#   install.sh                — installer PURO: scarica lo zip della STESSA
#                               release da cui e' stato scaricato e lo installa.
#                               Per ogni release cambia solo la riga VERSION (e REPO).
#   cockpit-mcp-v<ver>.zip    — tutti i file installabili (plugin/*, daemon/*,
#                               config-DEFAULT.ini) con VERSION/UPDATE_REPO gia'
#                               iniettate in plugin/version.js.
#
# Opzioni:
#   -V <version>     versione (default: dev)
#   -R <owner/repo>  repo GitHub per l'auto-update (default: Rarder44/cockpit-mcp)
#
# Uso:
#   bash tools/generate_install.sh
#   bash tools/generate_install.sh -V 5 -R mio/cockpit-mcp
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)

VERSION_ARG=""
REPO_ARG=""
while [ $# -gt 0 ]; do
    case "$1" in
        -V) VERSION_ARG="$2"; shift 2 ;;
        -R) REPO_ARG="$2"; shift 2 ;;
        *) echo "Opzione sconosciuta: $1" >&2; exit 1 ;;
    esac
done

VERSION="${VERSION_ARG:-dev}"
REPO="${REPO_ARG:-Rarder44/cockpit-mcp}"

files=(
    plugin/manifest.json
    plugin/index.html
    plugin/app.js
    plugin/version.js
    plugin/style.css
    plugin/icon.svg
    plugin/install.sh
    config-DEFAULT.ini
)
# I moduli daemon vengono dal REPO (daemon/*.py), non da una lista congelata: la lista
# esplicita si e' imbalsamata quando l'issue 67 ha aggiunto privilege.py e ogni zip di
# release da li' in poi ha spedito un daemon a cui mancava un modulo che importa (issue
# 73 - la stessa classe dell'issue 44: v30 senza docker_ro_proxy.py). Il test
# (tests/test_generate_install.sh) controlla lo zip contro i daemon/*.py del repo: il
# generatore deve seguire il repo, non una lista.
for f in daemon/*.py; do files+=("$f"); done

for f in "${files[@]}"; do
    [ -f "$f" ] || { echo "Manca $f" >&2; exit 1; }
done

mkdir -p dist
rm -f "dist/install.sh" "dist/cockpit-mcp-v${VERSION}.zip"

# ===== Staging: copia dei file + iniezione versione/repo in version.js =====
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

for f in "${files[@]}"; do
    mkdir -p "$STAGE/$(dirname "$f")"
    cp "$f" "$STAGE/$f"
done
# Versione/repo iniettati nella copia (il sorgente non cambia).
sed -i "s|^var VERSION = .*|var VERSION = \"$VERSION\";|" "$STAGE/plugin/version.js"
sed -i "s|^var UPDATE_REPO = .*|var UPDATE_REPO = \"$REPO\";|" "$STAGE/plugin/version.js"

# ===== Zip dei file installabili (entry: plugin/ daemon/ config-DEFAULT.ini) =====
( cd "$STAGE" && python3 -m zipfile -c "$ROOT/dist/cockpit-mcp-v${VERSION}.zip" plugin daemon config-DEFAULT.ini )

# ===== install.sh (testata stabile) =====
OUT=dist/install.sh
cat > "$OUT" <<'HEADER'
#!/bin/sh
# cockpit-mcp — pure installer.
# Downloads the files zip of THIS release from GitHub, installs the plugin into the
# Cockpit package directory and runs the extracted plugin/install.sh (daemon code,
# dependencies, config, systemd unit).
# Per release only the two lines below change; the script is stable.
# POSIX sh: the page's updater spawns `sh <this file>`, and hosts without bash must work.
#   install:    curl -fsSL <link>/install.sh | sudo sh
set -eu

MODE=${1:-install}
VERSION="__VERSION__"
REPO="__REPO__"
# =========================================================

DEST=/usr/share/cockpit/cockpit-mcp
DAEMON_DIR=/usr/share/cockpit-mcp-daemon

ZIP="cockpit-mcp-v${VERSION}.zip"
ZIP_URL="https://github.com/${REPO}/releases/download/v${VERSION}/${ZIP}"

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: must be run as root." >&2
    echo "  Correct usage:  curl -fsSL <url> | sudo sh" >&2
    exit 1
fi

if [ "$MODE" != install ]; then
    echo "Usage: install.sh [install]" >&2
    exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

echo "Downloading $ZIP_URL ..."
curl -fsSL "$ZIP_URL" -o "$WORK/$ZIP"
if command -v python3 >/dev/null 2>&1; then
    python3 -m zipfile -e "$WORK/$ZIP" "$WORK"
elif command -v unzip >/dev/null 2>&1; then
    unzip -q "$WORK/$ZIP" -d "$WORK"
else
    echo "ERROR: cannot extract $ZIP: install python3 or unzip." >&2
    exit 1
fi

echo "Installing plugin files in $DEST ..."
mkdir -p "$DEST"
# La cache della versione precedente e' roba della release vecchia: via.
for f in manifest.json index.html app.js version.js style.css icon.svg install.sh; do
    install -m 644 "$WORK/plugin/$f" "$DEST/$f"
done

# Tutto il resto (daemon code -> /usr/share/cockpit-mcp-daemon, bubblewrap & co,
# config se assente, unit systemd) lo fa l'installer del plugin stesso, eseguito
# dalla copia estratta dove daemon/ si trova accanto a lui.
sh "$WORK/plugin/install.sh"

echo
echo "=== cockpit-mcp v${VERSION} installed ==="
echo "Page:  https://localhost:9090/cockpit-mcp/   (dashboard menu: MCP)"
echo "Check: systemctl status cockpit-mcp"
HEADER

sed -i "s|__VERSION__|$VERSION|" "$OUT"
sed -i "s|__REPO__|$REPO|" "$OUT"

chmod +x "$OUT"
echo "Generato $OUT ($(wc -l < "$OUT") righe) + dist/cockpit-mcp-v${VERSION}.zip"