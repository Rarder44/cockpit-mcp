# 68 — The Install button probes with cockpit.file().read(), which RESOLVES on a missing file

## Request (operator report, 2026-12-16)

The page shows "Daemon unreachable ... press Install"; pressing Install answers:

    could not run /usr/local/share/cockpit/cockpit-mcp/install.sh:
    sh: 0: cannot open /usr/local/share/cockpit/cockpit-mcp/install.sh: No such file

## Root cause (measured, not guessed)

`findInstaller()` in plugin/app.js probes each candidate with `cockpit.file(path).read()` and
sets `data-path` when the read RESOLVES. But `cockpit.file().read()` is the `fsread1` channel,
and the cockpit PYTHON bridge answers a missing file with success:

    # cockpit src/cockpit/channels/filesystem.py, FsReadChannel.do_yield_data
    except FileNotFoundError:
        return {'tag': '-'}

(only PermissionError/OSError become ChannelError). So on a recent Cockpit — every host the
manifest supports (>= 265) — the probe resolves for EVERY candidate, in issuance order, and the
LAST candidate (/usr/local/share/cockpit/cockpit-mcp/install.sh) always overwrites data-path.
A host whose plugin lives in /usr/share/cockpit/cockpit-mcp (where the release installer puts
it) therefore always clicks a /usr/local/share path that does not exist: exactly the reported
error. The probe's rejection path has never worked on the Python bridge; the comment
"Reading is harmless" was the whole idea, and reading is indeed harmless — it just proves
nothing.

Secondary bug in the same function: the user-local candidate (~/.local/share/...) is pushed
inside `cockpit.user().then(...)`, which resolves AFTER the synchronous `candidates.forEach`
already iterated — so it was never probed at all.

## Fix

- Probe with `cockpit.spawn(["test", "-f", path])`: a non-zero exit REJECTS the spawn promise
  (the contract doInstall already relies on), so resolve/reject means exists/missing for real.
  `test` is coreutils/busybox, present on every host this project targets.
- First hit wins (the candidate order IS the preference: /usr/share, /usr/local/share,
  user-local), instead of last-write-wins.
- The user-local candidate is probed when cockpit.user() answers (the race above disappears:
  each probe stands alone, none depends on the list being complete up front).
- The "installer not found" message now carries the release one-liner
  (curl ... | sudo sh) when UPDATE_REPO is known, so a host with no local install.sh at all
  still has a way out instead of a dead end.

## Tests

tests/test_install_probe.js (new): a spawn stub that resolves/rejects by hand — the probe uses
`test -f`, the first existing candidate wins even when a later one also exists, the user-local
candidate is probed once cockpit.user() answers, and doInstall runs the path the probe found.

## Resolution

Done. `findInstaller()` now probes with `cockpit.spawn(["test", "-f", path])` (a spawn really
rejects on a non-zero exit), FIRST hit wins (the candidate order is the preference), and the
user-local candidate is probed when `cockpit.user()` answers instead of being pushed onto an
already-iterated list. The "installer not found" message now carries the release curl
one-liner when `UPDATE_REPO` is known, so a host with no local `install.sh` has a way out.

Test note: `tests/test_install_probe.js` needed a spawn stub whose promises settle BY HAND
(the old harness's spawn never settled, which is exactly why this bug survived: the probe's
resolve/reject paths were never observable). Hand-fired settles must be followed by a
microtask tick (`setImmediate`) before the assertions.

The operator's own host still needs its daemon installed: the fixed button finds the real
`install.sh` next to the page, and the release one-liner
(`curl -fsSL https://github.com/Rarder44/cockpit-mcp/releases/latest/download/install.sh | sudo sh`)
works from a terminal regardless. The fix ships in the next release (v68).