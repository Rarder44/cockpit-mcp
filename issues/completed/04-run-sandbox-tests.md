# 04 — Run the sandbox tests

Status: **done on this machine, partially blocked** (needs a real target to finish)

## What was asked
Run the three sandbox tests proposed in issue 03 §2.4. The user offered a more permissive machine or
subcontainers if needed.

## What was done
This machine turned out to be an unprivileged Fedora 44 container: no `bwrap`, no root, `NoNewPrivileges`
set, no `cpio`, no systemd, no dbus — but user namespaces work and the network is up. So instead of
asking for a machine first, bubblewrap was obtained locally and the tests were run:

- `dnf download bubblewrap` fetched the RPM (no root to install it).
- `rpm2cpio | cpio` was unavailable, so **`tools/extract-rpm.py`** was written: a ~50 line newc cpio
  reader. Two bugs found and fixed while doing it — wrong header offsets (`mode@14`, `filesize@54`,
  not `@4`/`@58`), and Fedora's rpm pads names and file data to a **4-byte** boundary, not newc's 2.
  Verified against all 15 entries of the stream. bwrap 0.12.0 then ran.
- **`tools/sandbox-test.sh`** implements the tests with a per-item PASS/FAIL/SKIP log and a summary.

## Results
**20 PASS, 1 FAIL, 3 SKIP.** The FAIL is a real finding, not a bug.

Confirmed:
- **Write blocking holds.** `/etc`, `/usr`, `/var`, `/opt`, `/srv` and `/proc/sys` all refuse writes
  with `Read-only file system`; `/tmp` writable as designed. Kernel-enforced `EROFS`, not command
  classification.
- **The "exact view" claim holds** — and this is exactly what the container idea would have broken:
  host processes visible (`ps`, shared PID ns), host `/etc/passwd` readable, 523 entries in
  `/usr/bin`, `df` and `/proc/net/dev` fine, and host binaries execute with the **host's own glibc**.
- **Resource limits work** inside the sandbox (runaway loop killed, `rc=137`), so the availability
  insurance is achievable.
- A ro-bound directory is readable **and** unwritable — the property the fix relies on.

**The wrong assumption, corrected.** Issue 03 guessed that a read-only `/run` would block D-Bus
because `connect()` needs write access to a unix socket. **It does not.** Tested with a control case
(dir bound rw → `CONNECTED`, proving the harness valid), the same socket through the read-only root
bind also gave `CONNECTED`. So `--ro-bind / /` alone does **not** stop `systemctl restart`,
`hostnamectl` or any D-Bus call; the mount's read-only flag is not consulted for `AF_UNIX` connect.

**Fix verified:** punch an empty tmpfs over the socket's directory so the path does not exist — then
`connect()` fails with `ENOENT`, while `/run` stays readable. Recipe recorded in the analysis doc:
`--ro-bind / / --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run/dbus --tmpfs /run/user/$UID`.
Caveat found: bwrap can only mount **over an existing directory** (it errored with
`Can't create file /run/dbus: Read-only file system` here because this machine has no dbus), so the
punch was proven on a directory that did exist.

## Two test bugs I had to fix (worth remembering)
1. The first socket test used `/tmp`, which the sandbox `--tmpfs`es over — the connect failed with
   `ENOENT` and looked like a PASS while proving nothing. Moved the socket to `$HOME` and added a
   rw control case.
2. The first listener exited immediately, so `ECONNREFUSED` came from having no listener rather than
   from the mount. The listener now stays alive for 25 s.

## What is left (needs a real machine)
Three checks SKIPped because this environment cannot answer them — recorded in the analysis doc §2.5:
1. **Reads as root** — the whole point of the read-only tier. We were uid 1000, so `/root` and other
   users' files were unreachable for reasons unrelated to the sandbox.
2. **A real system bus** — the hole was proven with a synthetic socket plus control; an actual
   `systemctl` attempt and the `--tmpfs /run/dbus` punch against a real bus are unverified.
3. **`kill` reachability** — `kill -0 1` succeeded here only because PID 1 in this container is owned
   by our own uid. On a real host this is the remaining non-filesystem write path.

To finish: run `BWRAP=/usr/bin/bwrap tools/sandbox-test.sh` on the target **as root**, after
`dnf/apt install bubblewrap`. Needs host/credentials from the user.
