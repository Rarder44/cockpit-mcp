# 05 — Run the sandbox tests as root on the target machine

Status: **done** — the gating item from issue 04 is closed.

## What was asked
Connect to the user's machine (container at `192.0.2.10:2222 (address in tools/remote.env)`, user `user`) and run the sandbox
tests. The first password given was rejected; the correct one worked.

## Connection
- TCP 2222 open, `SSH-2.0-OpenSSH_10.3`, auth methods `publickey,password,keyboard-interactive`.
- First credential attempt refused; a second one succeeded. **Target is Alpine Linux**, hostname
  `ff02b0c8cd89`, login `user` (uid 1000) with sudo available via password.
- `CapEff` under sudo is `000001ffffffffff` — **all capabilities, a genuinely privileged container**,
  so mounting works and the tests are meaningful.
- No `sshpass` locally: fetched and extracted the RPM with `tools/extract-rpm.py`.

## What had to be built
- `tools/remote-sandbox-test.sh` — connects, installs `bubblewrap`/`python3`/`bash` with apk, uploads
  the suite, runs it as root. Two bugs fixed: `scp` needs `-P` for the port (`-p` means `--preserve`
  and swallowed the number as a filename), and the suite needs `bash` because Alpine's `/bin/sh` is
  busybox ash and cannot parse bash arrays.
- `tools/probe-proc-write.sh` + `tools/probe-proc-remote.sh` — variant probe for the `/proc` hole.
- `tools/probe-recipe-remote.sh` — verifies the final argument list.
- Heredocs through `sshpass` do not work (it steals stdin); payloads must be scp'd and run.

## Results — 21 PASS, 1 FAIL, 2 SKIP (as root)

Confirmed working:
- **Writes blocked** everywhere: `/etc`, `/usr`, `/var`, `/opt`, `/srv`, `/proc/sys`,
  `/proc/sysrq-trigger`. `/tmp` writable as designed.
- **Reads everything as root** — `/etc/shadow` returns `root:!::0:::::`. This is the property the
  whole read-only tier exists for, and it could not be tested at all in issue 04.
- **Exact view preserved**: 74 processes visible inside vs 69-72 on the host (shared PID ns), host
  `/etc/passwd`, 454 entries in `/usr/bin`, host binaries against host glibc.
- **Resource limits work** (runaway loop killed, `rc=137`).

Two wrong assumptions, both corrected by measurement:
1. **A read-only `/run` does not block D-Bus.** With a valid control case, the same unix socket gave
   `CONNECTED` through the read-only bind. Fix verified: tmpfs punch over the socket directory →
   `ENOENT`, while `/run` stays readable.
2. **`--proc /proc` is unsafe.** A fresh procfs lets root write `/proc/sys` **on the real host** —
   `WROTE` both outside and inside. Fix verified: `--ro-bind /proc /proc` blocks the writes *and*
   keeps every host process visible.

Method note: `/proc/1/mem` and `/proc/1/oom_score_adj` looked "blocked" but a control run showed
they are refused outside the sandbox too, so those results were discarded as false negatives.

Implementation constraint found: `bwrap` can only mount **over an existing directory**, so
`--tmpfs /run/dbus` aborts the sandbox with `Can't create file /run/dbus: Read-only file system` on
a machine without dbus. **The daemon must build the argument list conditionally.** Verified both
ways: with the dir created the punch empties it and `/run` stays readable; with it absent bwrap
refuses to start.

## Test bugs I hit (recorded so they are not repeated)
1. A rejected `edit` call applies **nothing** — one bad `oldText` silently lost the `SB` array
   change, and the next run looked like a regression. Verify with grep after a multi-edit call.
2. A patch that replaces a comment block must re-include the code that followed it; one edit deleted
   the `SB=(...)` line entirely and made every write test "succeed" because the sandbox never ran.
3. Nested quoting through `ssh "...sudo bash -c '...'"` is unmaintainable — always ship a payload
   script.

## What is left
The two remaining SKIPs cannot be closed on this target because it has no dbus installed: a real
`/run/dbus/system_bus_socket` plus a real `systemctl` attempt. Both halves are verified
independently (hole proven, punch proven), so it is an inference rather than a measurement — low risk.
`kill` reachability is now answered rather than skipped: as root it works, recorded as accepted
residual risk.

Next step is the design decision list in `ANALYSIS-sandbox-and-transport.md` §5, then the daemon
skeleton in §8 of `DESIGN-analysis.md`.
