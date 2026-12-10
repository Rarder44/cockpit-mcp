# 15 — Automatic update from GitHub releases (port of cockpit-avahi's mechanism)

Status: **in progress**

## Goal
Port to this repo the auto-update mechanism already working in `Rarder44/cockpit-avahi`, so that
after a push to `main` a pipeline publishes the release zip + installer, and the Cockpit page offers
an "Install update" button that downloads and runs it.

## What cockpit-avahi does (the pattern to copy)
- `.github/workflows/release.yml`: on push to main, reads the last GitHub release (`gh api` with
  `CI_PAT`), version = last + 1, skips if `package/`+`units/` did not change, then calls
  `tools/generate_install.sh -V N -R owner/repo` and publishes a GitHub Release `vN` with two
  assets: `install.sh` and `<name>-vN.zip`.
- `tools/generate_install.sh`: stages the installable files, injects `VERSION`/`UPDATE_REPO`
  (sed on the constants, the source never changes), zips them, and writes a *pure* installer:
  the script itself is stable, only its VERSION/REPO lines change per release; it downloads the
  zip of its own release and installs it.
- Page side (`backend.py` + `main.js` in avahi): `update-check` compares the installed VERSION
  with the latest release tag (int compare; "dev" ⇒ any release is an update), `update` downloads
  the `install.sh` asset and runs it. UI: banner "New version N available" with Install/Later
  buttons and a status line. Network errors are silent-ish (status text), not page failures.

## What it becomes here
This repo has no page-spawned python backend, so the page itself does the check with
`cockpit.spawn(["curl", ...])` (no root needed for the check; root only for the install).

- `plugin/version.js` (NEW): `var VERSION = "dev"; var UPDATE_REPO = "";` — the two injected
  constants. Loaded by index.html before app.js. Injected by generate_install.sh (-V/-R).
- `plugin/app.js`: update section — `checkUpdate()` on startup (skipped when UPDATE_REPO is empty,
  i.e. dev copies), banner with Install/Later, install = spawn curl to download the release
  `install.sh` asset to `/tmp/cockpit-mcp-update-latest.sh`, then spawn `bash` on it with
  `superuser: "try"` (same pattern as the existing doInstall).
- `plugin/install.sh`: NEW step — when a `daemon/` directory sits next to the script (that is the
  case when the release installer extracts the zip and runs it from there), copy the daemon code
  to `/usr/share/cockpit-mcp-daemon` (minus `__pycache__`). This is what makes an *update*
  complete, and it also fixes the existing gap: nothing ever populated the unit's
  WorkingDirectory.
- `tools/generate_install.sh` (NEW, port): files = plugin/* + daemon/*.py + config-DEFAULT.ini;
  zip entries `plugin/ daemon/ config-DEFAULT.ini`; dist/install.sh = download zip of own release,
  extract, copy `plugin/` into the Cockpit package dir, then run the extracted `plugin/install.sh`
  (which does daemon copy, deps, config, unit).
- `.github/workflows/release.yml` (NEW, port): same as avahi's, skip-diff over
  `plugin/ daemon/ config-DEFAULT.ini`, generate with `-R $GITHUB_REPOSITORY`.

## Tests (one feature each)
- `tests/test_update.js` — the page's update logic against stubbed cockpit/spawn: banner when a
  newer release exists, no banner when up to date, Install runs download+installer, Later hides.
- `tests/test_generate_install.sh` — generate with -V 42: dist files exist, zip has the right
  entries, VERSION/REPO injected into the staged version.js, dist/install.sh carries v42.

## Security note
The downloaded installer is a user-writable file in /tmp executed as root — same trust model as
the existing "run install.sh as root" button (the package dir is equally root-writable only), so
no new hole; documented in a comment.
## How it was solved

Ported the cockpit-avahi mechanism (the repo is `Rarder44/cockpit-mcp`, not "Harder44"):

- `plugin/version.js` carries `VERSION`/`UPDATE_REPO` (dev/empty in the repo), injected by
  `tools/generate_install.sh` (port of avahi's tool) which builds `dist/install.sh` +
  `dist/cockpit-mcp-vN.zip`.
- `.github/workflows/release.yml` (port of avahi's): push to main → last release + 1 via
  `gh api` (needs the `CI_PAT` secret, same as avahi), skip when plugin/daemon/config unchanged,
  publish the release with both assets.
- Page side: no backend.py here, so `app.js` does it — `checkUpdate()` spawns
  `curl` against the releases API (no root), banner with Install/Later, install downloads the
  release `install.sh` to `/tmp/cockpit-mcp-update-latest.sh` and runs `bash` on it with
  `superuser: "try"`; network errors are a status line, not a page failure.
- The release `install.sh` extracts the zip, copies the plugin into the Cockpit package dir and
  runs the extracted `plugin/install.sh`, which gained a step: when `daemon/` sits next to the
  package (only true inside the extracted zip) it copies the daemon to
  `/usr/share/cockpit-mcp-daemon` — this also fixed the pre-existing gap that nothing ever
  populated the unit's WorkingDirectory.

Bug caught while testing: the zip has `daemon/` as a *sibling* of `plugin/`, so the check in
install.sh is `$HERE/../daemon`, not `$HERE/daemon`.

Tests: `tests/test_update.js` (17 PASS, stubbed spawn, no network), `tests/test_generate_install.sh`
(14 PASS), existing `test_plugin.js` extended to load version.js first (27 PASS).

NOTE: the workflow needs the `CI_PAT` repo secret (same token as used on cockpit-avahi) before
the first push to main will publish anything.
