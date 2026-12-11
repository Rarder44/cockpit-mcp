# 47 — dedicated sandbox user for the user tier

## Why (operator proposal, 2026-12-12)
The user tier runs as the HOST's standard user (user_uid=1000 = neo). Two problems measured
during the issue-46 work:
1. neo is a member of the `docker` group. The sandbox is safe only because of `setpriv
   --clear-groups`; if that flag ever went away, the user tier would own docker.sock access.
2. `user_home = /home` binds ALL of /home writable and the sandbox runs as uid 1000: the model
   can write the operator's personal files. (Not reported by the operator; found while thinking
   about the proposal.)

A dedicated system account with its own home removes both: never in any group, and writes are
confined to a directory the model owns.

## Design
- install.sh creates the account (idempotent): `cockpit-mcp`, system (`useradd -r -m`), no
  password, shell /usr/sbin/nologin, no supplementary groups. Alpine fallback: busybox adduser
  best-effort (the real hosts are Debian; Alpine is only the test container).
- config: new [sandbox] key `user_name = cockpit-mcp`. main.py resolves it via pwd at startup
  and overwrites cfg["user_uid"]; on KeyError it warns and keeps the legacy user_uid value.
  config-DEFAULT.ini: user_name + user_home = /home/cockpit-mcp; user_uid stays as the documented
  legacy fallback.
- Migration of an existing config.ini by install.sh, targeted only:
  * append `user_name = cockpit-mcp` to [sandbox] if the key is absent;
  * `user_home = /home` -> `user_home = /home/cockpit-mcp` (the old value is exactly the problem;
    an operator who changed it deliberately gets a NOTE in the output instead).

## Steps
1. [x] issue written
2. [x] config.py: user_name key + pwd resolution at the end of load() (main.py untouched: it
      already passes cfg["user_uid"] through)
3. [x] config-DEFAULT.ini: user_name = cockpit-mcp, user_home = /home/cockpit-mcp, user_uid
      documented as the legacy fallback
4. [x] install.sh: idempotent account creation (useradd -r / busybox adduser fallback) + home +
      chown, plus the targeted config migration (add user_name if absent; repoint user_home only
      when it is still /home; deliberate values get a note, never an edit)
5. [x] tests: test_user_name.py (5 checks: resolve, unknown-name fallback, empty-name legacy,
      shipped defaults); test_daemon_install.sh dry-run still green (9 passed)
6. [x] docs: README, 02-STRUCTURE
7. [ ] commit+push, operator updates, live verify as the user tier: uid = cockpit-mcp's uid,
      /home/cockpit-mcp writable, /home/neo NOT writable