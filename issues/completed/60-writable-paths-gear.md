# 60 — Gear next to the filesystem dropdown: writable paths exceptions

## Request

When the filesystem dropdown is at a sandboxed tier, a gear icon appears to the left of the
combobox (between the label and the combo). Opening it shows a window where paths can be added,
one per line: those paths get mounted read-write inside the sandbox as well, so write permission
is granted to exactly those paths and nothing else.

## Decisions taken by the operator (2026)

1. No denylist: if `/` is entered, everything becomes writable. It "doesn't make sense but leave
   it like that" — the daemon must NOT refuse it.
2. The paths apply to BOTH sandboxed tiers: read_only and user (the rw binds in sandbox.py live
   in the shared `base`, so no gating is needed there). The gear shows at both tiers; it hides at
   admin, where the sandbox does not run at all.
3. Paths that do not exist are silently skipped (sandbox.py's existing `os.path.isdir` guard
   already does this — no UI marking needed).

## What already exists

- `daemon/sandbox.py` `build()`: after `--ro-bind / /`, loops over `cfg["writable_paths"]` and
  appends `--bind <p> <p>` for each existing directory (bwrap applies mounts in order, so the rw
  bind wins at that mountpoint). No daemon sandbox change needed.
- `daemon/config.py`: `[tiers] writable_paths` (comma-separated) feeds the same cfg key.
- `daemon/control.py`: the `status` reply already carries `writable_paths`; `set_settings` is the
  natural place to accept the new field; the `settings` table (`db.set_setting`) is the
  established persistence pattern (tier/mode/socket/policy all ride it, re-applied in main.py).

## Plan

### daemon

- `control.py` `set_settings`: accept optional `writable_paths` — must be a list of strings
  (else `{"ok": false, "error": ...}`); strip each entry, drop empties; update
  `ctx["cfg"]["writable_paths"]`; persist as JSON via `db.set_setting`; echo it in the reply.
  Missing key leaves the current value (same optional-field pattern as expose_container_sockets).
- `control.py` `settings` reply: add `writable_paths` so the page fills the textarea on load.
- `main.py` startup: load the `writable_paths` setting from the settings table and let it win
  over config.ini, mirroring default_tier/default_mode (corrupt JSON must not stop the daemon:
  the container_policy pattern, try/except + pass).

### plugin

- `index.html`: a small gear button (`&#9881;`) inside the filesystem label, between the label
  text and `#set-tier`, `hidden` by default. A new overlay window `#paths-win` (hidden) with a
  textarea (one path per line), Save and Cancel. A <button> inside a <label> is safe: the label's
  activation behavior does not fire for interactive descendants.
- `app.js`:
  - `writablePaths` variable, filled from the `settings` reply.
  - `syncPathsUi()`: gear visible when tier is read_only or user, hidden at admin (and the window
    closes if it is open when the gear hides). Called from the settings reply, the tier change
    handler and attachEvents — same single-source-of-truth pattern as syncDockerUi (issue 59).
  - Gear click: open the window, textarea = current paths joined by newlines.
  - Save: textarea split on newlines, strip, drop empties -> send `set_settings` with ONLY
    `writable_paths` (the daemon keeps tier/mode/socket when the keys are missing); on the reply
    refresh `writablePaths` and close. Cancel/overlay click close without saving.
- `style.css`: `.overlay` (fixed, dimmed, centred), `.paths-card`, textarea (mono font), buttons
  row. The `[hidden] { display:none !important }` rule already exists.

### tests

- New `tests/test_writable_paths.py` (daemon, no root): set_settings with writable_paths ->
  echoed, cfg updated, persisted in the settings table; `settings` reply carries them; a
  non-list is rejected; `/` and an empty list are accepted; a tier-only set_settings leaves the
  paths untouched.
- `tests/test_plugin.js`: gear visibility follows the tier (read_only/user show, admin hides);
  gear opens the window with the saved paths; Save sends set_settings with the split lines;
  Cancel closes.

### docs

- `02-STRUCTURE.md`: index.html/app.js/control.py/main.py lines + the new test in the tests table.
- `README.md`: the `writable_paths` row (page-editable now, applies to read-only and user).

## Status

- [x] daemon (control.py, main.py)
- [x] plugin (index.html, app.js, style.css)
- [x] tests written and run
- [x] docs updated

## How it was solved

No sandbox change was needed: `sandbox.py` already binds `cfg["writable_paths"]` read-write after
the read-only root, so the feature is pure plumbing. `set_settings` now accepts an optional
`writable_paths` list (strings only, else an error reply; trimmed, empties dropped), updates the
live cfg and persists it as JSON in the settings table; `main.py` reloads it over config.ini at
startup with the issue-24 pattern (corrupt JSON keeps the config list). The `settings` reply
carries the list so the window refills. On the page: a gear button between the filesystem label
and the dropdown (`hidden` by default), `syncPathsUi()` shows it at read_only/user and hides it at
admin (closing the window), Save sends `set_settings` with ONLY `writable_paths` so the other
settings survive, and the settings reply refreshes `writablePaths` and closes the window.

Tests: `tests/test_writable_paths.py` 15/15 (new), `tests/test_plugin.js` 94/94 (gear section
added), plus the touched-code neighbours `test_control_socket.py` 18/18 and `test_system_token.py`
20/20.