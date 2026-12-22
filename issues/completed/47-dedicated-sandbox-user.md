# 47 — dedicated sandbox user for the user tier

## Why (operator proposal, 2026-12-12)
The user tier runs as the HOST's standard user (user_uid=1000). Two problems measured
during the issue-46 work:
1. the standard user is a member of the `docker` group. The sandbox is safe only because of `setpriv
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
      /home/cockpit-mcp writable, /home/<user> NOT writable
## Follow-up 1 (v35): containerd mask broke the user tier start
The issue-46 mask sat in the shared argv section; under the tier's unprivileged account bwrap
failed with "Can't mkdir parents for /run/containerd/containerd.sock: Permission denied".
Scoped to read_only (commit 789e372). The user tier's tmpfs punches (issue 45) work fine
unprivileged - verified live: /run/cockpit-mcp empty inside the user sandbox.

## Follow-up 2 (v36): the account got the crontab primary group
Live measurement after v35: uid=997(cockpit-mcp) but gid=997(crontab) - useradd -r without an
explicit group collided with the existing crontab GID, and /var/spool/cron/crontabs is
drwx-wx--T root:crontab. The tier's ro / bind stops any write to it (EROFS), so it is not
exploitable as shipped, but the gid must not be there. install.sh now creates the account's own
group first (groupadd -r / addgroup -S) and repairs an existing account whose primary group is
wrong (usermod -g).

## Live verification
v35: own home writable; /home/<user> NOT writable; docker.sock connect blocked; /run/cockpit-mcp
punched empty. v36: account repaired (passwd gid 986). v37 FINAL: inside the sandbox
`uid=997(cockpit-mcp) gid=986(cockpit-mcp) gruppi=986(cockpit-mcp)` - the real primary group,
crontab gone; own home writable, /home/<user> blocked, cron spool blocked (call 73). CLOSED.

## Follow-up 3 (v37): the recipe used the uid NUMBER as the group
After v36 the account was repaired (primary gid 986 = cockpit-mcp group) but the sandbox still
showed gid=997(crontab): the recipe passes setpriv --regid={uid}, i.e. the uid number as a group
id, which on this host is the crontab group. config.py now resolves pw_gid alongside pw_uid and
the user branch passes the account's real primary group; legacy configs (no user_name) keep the
old uid-as-group behaviour. Tests: test_user_name.py checks the resolved gid and its absence on
the fallback path.
