# 03 — Answer the three follow-up questions (transport, sandbox, auto mode)

Status: **done** (analysis only, no code)

## What was asked
After issue 02 the user raised three points:

1. He does not care about the architectural design as long as it is fast, reliable, not crash-prone
   and **without excessive polling**; he assumes there is a quick proven way to connect front end to
   daemon, since plugins for Docker exist.
2. He proposes a **read-only container**: an ephemeral container mounting the whole system
   (binaries and data) read-only, so commands can be launched but writes get stuck. Motivation: he
   wants the LLM to analyse logs automatically and chain further requests without approving each
   one, while still preventing accidental writes. He asks whether this is a good idea or whether
   something else exists.
3. He explicitly rejects the prompt-injection/exfiltration framing: auto mode must be available for
   **every** tier including root, because he trusts his own system and model. "If it breaks it is my
   problem."

## What was done
- Searched how `cockpit-podman` reaches its socket, and whether Cockpit channels support push.
- Tried to verify the sandbox assumptions locally; **this machine has no `bwrap`, `podman`, `docker`
  or `systemd-run`**, so the tests could not be run here.
- Result: **`ANALYSIS-sandbox-and-transport.md`**.

## Findings
1. **The quick way exists and is documented.** Cockpit's `stream` channel payload supports
   `"unix": <path>` (and `"port"` for localhost TCP) — `cockpit-bridge` connects to the socket and
   proxies bytes **both ways**. That is exactly what `cockpit-podman` does with `podman.socket`.
   → bidirectional stream = **push, no polling**. Replaces the spawn+poll idea from issue 02 §3.2.
   Caveat: cockpit #12580, processes with lots of output on a stream channel can get stuck, so push
   only events + ids and keep the output bodies in SQLite.
2. **The container idea is right in intent but the wrong tool.** Two concrete failures:
   (a) the image root is not the host root — its own glibc/`ld.so.cache` breaks host binaries and
   shifts every path by a prefix; (b) PID/mount/network/cgroup namespaces destroy the "exact view of
   my system" that is the whole point — `ps`, `ip`, `/proc`, `/sys`, `/run` all go wrong. Restoring
   the exact view means `--pid=host --net=host --ipc=host` plus ro binds, i.e. rebuilding bwrap with
   an image and a runtime as extra dependencies.
   → Recommend **`bwrap --ro-bind / /`**: host's own root and libs, unprivileged, no image, ms
   startup so per-command ephemeral is free, and writes fail with `EROFS` from the kernel rather than
   from command classification. Writable exceptions (his "leave something unlocked") are just extra
   `--bind`/`--tmpfs` arguments, i.e. a config list per tier. `systemd-run` + `ProtectSystem=strict`
   is the fallback.
3. **The real gaps are IPC and resource limits, not adversarial input.** A ro mount blocks filesystem
   writes only. Still open: **D-Bus** (`systemctl restart` — the most likely accidental state change
   an LLM makes), **signals** (`kill`, works if the host PID namespace is shared and we are root),
   `/proc/sys` writes, raw writes to a rw-bound `/dev`, and **resource exhaustion** (needs rlimits /
   `RuntimeMaxSec` / `MemoryMax` as availability insurance, unrelated to trust).
4. **One empirical unknown gates everything**: does a read-only bind of `/run` actually prevent
   `connect()` to `/run/dbus/system_bus_socket`? Three ready-to-run test commands are in the doc
   (§2.4). Could not be run in this environment.
5. **Auto mode for all tiers accepted.** Drops the constraint from issue 02 §5.3: 3 tiers × 2 modes
   = 6 legal combinations, per-connection `{tier, mode}` fields, no forbidding policy. Prompt
   injection / exfiltration defence declared **out of scope by user decision**, recorded so it is a
   decision and not an oversight. Accepted consequence: with auto+root the audit log is the only
   safety net, so the mode must be unmistakable in the UI and the audit record must be complete
   enough to reconstruct what happened.

## What is left
Open decisions, in `ANALYSIS-sandbox-and-transport.md` §5. The gating item is #1: run the three
sandbox tests on the real target machine. Everything else (D-Bus policy, writable paths, MCP
transport, distro/runtime) is downstream of that answer.
