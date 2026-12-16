# 05 — How to run and test

## Running the daemon

    cp config-DEFAULT.ini config.ini     # then edit it
    python3 -m daemon.main               # foreground, ctrl-c to stop
    python3 daemon/config.py             # check the config without starting anything

Drive it by hand:

    curl -s -X POST http://127.0.0.1:8765/mcp -H 'Content-Type: application/json' \
      -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_command","arguments":{"argv":["uname","-a"]}}}'

## The unit tests

    python3 tests/test_history.py
    python3 tests/test_mcp_tools.py
    python3 tests/test_control_socket.py
    python3 tests/test_daemon_log.py   # log tee + log_path config default (issue 20)
    python3 tests/test_daemon_startup_log.py  # startup failures reach the log file (issues 70+73)
    python3 tests/test_config_no_sandbox.py   # a config.ini without [sandbox] still loads (issue 72)
    python3 tests/test_sandbox.py          # only meaningful as root
    python3 tests/test_docker_ro_proxy.py  # the read-only Docker proxy against a fake dockerd
    python3 tests/test_container_filter.py # the per-connection container filter (issue 52)
    python3 tests/test_user_name.py        # the dedicated sandbox account name resolves to a uid
    python3 tests/test_file_tools.py       # the download/upload MCP tools through the tier sandbox
    python3 tests/test_approval.py
    python3 tests/test_privilege.py       # privilege requests (issue 67), no root/docker needed
    node    tests/test_plugin_priv.js     # the privilege-request banner (issue 67)
    node    tests/test_plugin_github.js   # the GitHub icon button (issue 76), static guard
    node    tests/test_install_probe.js   # the daemon-down Install probe (issue 68)
    python3 tests/test_identity.py
    python3 tests/test_integration.py
    node    tests/test_plugin.js
    node    tests/test_update.js            # auto-update button logic, no network
    bash    tests/test_generate_install.sh  # release artifacts (writes dist/)
    bash    tests/test_daemon_install.sh    # daemon lands in a daemon/ subdir, importable; a dead daemon fails the install (issue 71)

Plain scripts, no framework, one feature each, stopping at the first failure. Run only the test for
what you touched.

---

# Verification tooling for the sandbox

There is no Cockpit plugin yet. What exists is the **verification tooling** that produced the
sandbox measurements, and that tooling is the thing to re-run after any change to the sandbox recipe.

## The sandbox test suite

`tools/sandbox-test.sh` — the single most important test in the project. It checks that the read-only
tier really contains an LLM: writes blocked, host still fully readable, host processes still visible,
the D-Bus socket question, and resource limits.

```bash
BWRAP=/usr/bin/bwrap tools/sandbox-test.sh          # locally, as root
tools/remote-sandbox-test.sh                        # against the target container
tools/remote-run-tests.sh tests/test_sandbox.py     # pytest-style suite, as root, on the target
```

`tools/remote-run-tests.sh` copies daemon/ tests/ plugin/ tools/ (minus `tools/remote.env`, the
credentials) and config-DEFAULT.ini to the target and runs each test as root (it `apk add`s
bwrap/capsh/setpriv if missing). It needs `sshpass`; if it is not in PATH the script falls back to
`/tmp/bwrapdl/root/usr/bin/sshpass`. Issue 65: the default full run (no args) used to feed the two
`*.sh` tests to `python3` (SyntaxError, OVERALL "failed" even when everything passed) and never
synced `tools/` (test_generate_install.sh needs `tools/generate_install.sh` there); both fixed —
`*.sh` now runs with `bash`, and the full default run is green.

`tests/test_sandbox.py` also carries the issue-27 check: with the Docker/Podman switch off the
runtime socket is hidden from the sandbox (`test -S` fails inside), and on it is visible. It stats
the socket rather than connecting, so it is safe against a live Docker daemon, and it stands up a
fake socket at the path when Docker is not running on the host.

Run it **as root**. As a normal user the results are misleading: ordinary file permissions already
block most writes, so the checks pass for the wrong reason and the `/proc` hole never appears.

What each section means:

| section | what it proves |
|---|---|
| 1 write blocking | `EROFS` from the kernel in `/etc`, `/usr`, `/var`, `/opt`, `/srv`, `/proc/sys`; `/tmp` writable |
| 2 the view from inside | private `/proc` (only own processes, issue 53), `/etc/passwd`, `/usr/bin`, host binaries against host glibc |
| 3 unix socket | the D-Bus hole, with a read-write control case so a refusal cannot be a false negative |
| 4 resource limits | a runaway loop is killable inside the sandbox |
| 5 non-filesystem effects | signals: a root-owned host pid is unreachable (the `--unshare-pid` fix) while own children stay killable, and a ro-bound dir is readable but unwritable |
| 6 the /proc door | issue 53: a write through `/proc/1/root` is refused (the escape is closed) while reads through it still work |

Reading the summary: **FAIL is not always a defect.** The socket `CONNECTED` result is a measured
property of read-only mounts, not a bug in our code — the fix is the `--tmpfs` punch, which the suite
verifies separately. Read the line, not just the count.

## Rules learned the hard way (break these and you get false results)

1. **A control case is mandatory.** Any "blocked" result must be paired with proof that the action
   succeeds outside the sandbox. `/proc/1/mem` and `/proc/1/oom_score_adj` looked blocked and were
   simply refused everywhere.
2. **For `kill` tests the victim matters.** kill() on a same-uid process succeeds without
   `CAP_KILL`, so a root-owned victim proves nothing about the cap drop. And since the signal fix,
   host pids are unaddressable from the sandbox anyway (`--unshare-pid`): use a victim pid captured
   OUTSIDE the sandbox, never pid 1 — inside, pid 1 is the sandbox's own init.
3. **Never put a test socket under `/tmp`** — the sandbox tmpfs-es over it, so `connect()` fails with
   `ENOENT` and looks like a pass while proving nothing.
4. **A listener must stay alive.** An exited listener gives `ECONNREFUSED`, which says nothing about
   the mount.
5. **Ship payloads as files, not heredocs.** `sshpass` steals stdin, and nested quoting through
   `ssh "...sudo bash -c '...'"` is unmaintainable.
6. **Alpine specifics:** `/bin/sh` is busybox ash (no bash arrays), `scp` wants `-P` for the port
   (`-p` means `--preserve`), and `capsh` wants `-- -c "cmd"` not `-- /bin/sh -c "cmd"`.

## Other tools

| script | use |
|---|---|
| `tools/extract-rpm.py` | extract an RPM without root and without `cpio`; used to get `bwrap` and `sshpass` onto a machine where they could not be installed |
| `tools/probe-proc-write.sh` | which bwrap option stops root writing through `/proc` |
| `tools/probe-capkill-remote.sh` | whether `CAP_KILL` can be dropped while keeping read access |
| `tools/probe-killfix-remote.sh` | the four variants measured for the signal hole; `--unshare-pid` won |
| `tools/probe-recipe-remote.sh` | the final read-only argument list, including the conditional punch |

The probe scripts run on the target; their payloads are scp'd. The target address and credentials
live in `tools/remote.env` (gitignored; copy `tools/remote.env.example` and fill it in).
`tools/remote-status.sh "<command>"` runs a command on the target as root for diagnostics
(default: service status + journal of cockpit-mcp).

## What to run after which change

| change | run |
|---|---|
| anything in the bwrap argument list | `tools/sandbox-test.sh` as root |
| the tier definitions | `tools/sandbox-test.sh` as root, then the per-tier write attempts |
| the privilege-request feature | `python3 tests/test_privilege.py` + `node tests/test_plugin_priv.js`; sandbox changes to the expose/writable logic also need `tools/sandbox-test.sh` as root |
| capability drops | `tools/probe-capkill-remote.sh` |
| the target machine or its packages | `tools/remote-sandbox-test.sh` |
