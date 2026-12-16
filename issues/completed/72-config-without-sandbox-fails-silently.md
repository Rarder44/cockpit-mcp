# 72 — A config.ini without the [sandbox] section fails SILENTLY, though load() claims to tolerate it

## Found while

Smoke-testing issue 70 with a minimal hand-written config.ini (no [sandbox] section):
`config.load()` returned None with NO message on stderr and no log line.

## Root cause

Two eras that never met:

- Phase 1 (86ff116) added the final loop in `load()`:
  `for k, v in cfg.items(): if v is None: return None` — to propagate a `get()` cast failure
  (get() already printed the reason).
- Phase 2 (3d5b546) added the `else` branch for a config.ini written BEFORE [sandbox] existed:
  it fills `user_uid = None`, `user_home = None` ON PURPOSE (issue 47 resolves the uid from
  user_name instead; sandbox.py treats None as "no dedicated account").

The Phase 1 loop never knew about the intentional Nones: any config without [sandbox] hits the
loop and dies silently — exactly the configs the comment says "tolerate". Not the operator's
live-host blocker (install.sh always writes/migrates [sandbox]), but the same silent-failure
family as issues 69/70, found by the issue-70 smoke test.

## Fix

- `daemon/config.py`: the None loop exempts the two intentionally-None keys (`user_uid`,
  `user_home`) with a comment saying why. A real get() cast failure still returns None (its
  reason was already printed by get()).
- tests/test_config_no_sandbox.py (new): a config.ini without [sandbox] loads - returns a dict,
  user_name "", user_uid/user_home None; and the control: a cast failure (http_port = abc) still
  returns None.

## Resolution

(to be filled in when done)
## Resolution

The None loop exempts `user_uid`/`user_home` (the intentional Nones of the pre-[sandbox] else
branch) with a comment. tests/test_config_no_sandbox.py: stripped-[sandbox] defaults load (6
checks incl. the cast-failure control); a no-[sandbox] smoke config now boots to "SUMMARY:
running" (it used to die silently).
