# 16 — Service fails on hosts installed outside the release zip: daemon code never copied

Status: **in progress**

## Symptom (real server, systemd host)
`cockpit-mcp.service` fails: `Error while finding module specification for 'daemon.main'
(ModuleNotFoundError: No module named 'daemon')`. The unit runs `python3 -m daemon.main` with
`WorkingDirectory=/usr/share/cockpit-mcp-daemon`, but nothing ever populated that directory:
only `plugin/install.sh` run **from the extracted release zip** copies the daemon (the step was
added in issue 15). The unit was created by an earlier install (page button / manual), so the
service has been crash-looping since.

## Root cause
The "page installs the daemon" promise (issue 13) only holds if the daemon code can be reached
from the package directory — it cannot: the plugin package contains the page, not the daemon.

## Fix
1. Immediate (server): re-run the release one-liner; it copies the daemon and starts the service.
2. Durable: `plugin/install.sh`, when no local `daemon/` exists, fetches the daemon from the
   latest GitHub release zip (curl + the releases API + python3 zipfile, all already required
   elsewhere). Then the page-button path works on any host, release or not.
3. No third-party deps to install (daemon is stdlib-only, verified).

## Test
- Local run of the fetch path (resolve latest zip URL, download, extract daemon/) — the install
  itself needs root and is verified on the server by the user.
## How it was solved

Diagnosis (via the pasted journal, and `tools/remote-status.sh` written for the purpose — the
test container turned out not to be the affected host): `No module named 'daemon'` because the
unit on the server predates issue 15 and nothing had ever populated `/usr/share/cockpit-mcp-daemon`.

Fix: `plugin/install.sh` now has three paths for the daemon code — (1) `daemon/` sibling of the
package (release zip), (2) nothing local ⇒ download the daemon from the latest GitHub release
(curl → releases API → tag → zip → extract), (3) already installed ⇒ skip. Verified: dry-run from
a plugin-only copy prints the fetch plan, and the real URL chain resolves v1 and extracts all nine
daemon modules. Bug caught while testing: `tag_name` already carries the `v`, so the first
version of the fetch built `cockpit-mcp-vv1.zip` (404); the folder uses the tag, the zip the
number.

The server self-heals through the update mechanism itself: push publishes v2, the page's update
banner offers Install, the new installer fetches the daemon and starts the service. (Or the
one-liner, same result.)
