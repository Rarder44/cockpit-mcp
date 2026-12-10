# 09 — Phase 2: the sandbox tiers

Status: **in progress**

## Goal
`executor.run()` stops running everything unsandboxed and enforces the three tiers. Proves R5.

- `daemon/sandbox.py` builds the bwrap argv from a tier + config.
- read_only: root inside `--ro-bind / /`, `CAP_KILL` dropped, `/tmp` writable.
- user: that uid, its home writable, system read-only.
- admin: unsandboxed.
- Resource limits on every tier (availability, not trust).

## The recipe is already measured, so this is transcription, not invention
From `ANALYSIS-sandbox-and-transport.md` §2.2/§2.4:
`--ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp`, plus
1. `--proc /proc` is forbidden — a fresh procfs lets root write `/proc/sys` on the real host.
2. The D-Bus punch (`--tmpfs /run/dbus`) must be **conditional**: bwrap aborts if the mountpoint
   does not exist.
3. `CAP_KILL` can be dropped without losing read access (issue 07).

## Limits without a shell
No `systemd-run` on Alpine, so limits go through a wrapper that does not interpret the command:
`/bin/sh -c 'ulimit ...; exec "$@"' sh <argv...>`. `exec "$@"` passes argv through verbatim, so the
model never gets a shell.

## Done when
`tests/test_sandbox.py` proves, as root: a write fails under read_only in /etc and /proc/sys,
`kill` of another uid's process fails, reads of /etc/shadow still work, and the admin tier is
untouched.

## How it was solved

`daemon/sandbox.py` turns a tier into an argv; `executor.run()` calls it and turns a `SandboxError`
into a failed `Result` with exit code 78. The important property: **a tier that cannot be honoured is
refused, never silently downgraded.** Without bubblewrap the read-only tier fails instead of running
the command bare — tested.

The measured recipe is transcribed verbatim, including the two findings: `--ro-bind /proc /proc`
(not a fresh `--proc`) and the conditional `--tmpfs` punch for `/run/dbus`, since bwrap aborts when a
mountpoint does not exist.

`CAP_KILL` is dropped by wrapping the command in `capsh --drop=cap_kill -- -c ...` **inside** the
sandbox. Without `capsh` the daemon prints that the drop did not happen rather than pretending.

Resource limits go through `/bin/sh -c 'ulimit ...; exec "$@"' sh <argv>` because Alpine has no
`systemd-run`. `exec "$@"` passes argv through verbatim, so the model never gets a shell — proven by
a test that sends an argument containing both quote characters through intact.

## Results

`tests/test_sandbox.py`: **17 passed, 0 failed, 1 skipped** as root on the target.
The skip is "missing bwrap is refused", which cannot be tested where bwrap is installed.

Proved: writes fail in `/etc` and `/proc/sys` with `Read-only file system`; `/tmp` works; reading
`/etc/shadow` still works; host processes stay visible; **another uid's process cannot be signalled**;
the admin tier is genuinely unsandboxed.

All four suites pass on the target.

## Left for later
The user tier is built but not exercised end to end (needs a real non-root uid to test against).
