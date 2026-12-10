# 07 — Test dropping CAP_KILL

Status: **done** — it works.

## What was asked
Test whether `CAP_KILL` can be dropped from the read-only tier, so that it keeps reading everything
but cannot signal host processes. This closes the residual risk recorded in issue 05.

## Result: the hole is closable, and the read privilege survives

Tested with a victim owned by **nobody** (uid 65534):

| variant | can signal | can read /etc/shadow | CapEff |
|---|---|---|---|
| full capabilities | OK | OK | `000001ffffffffff` |
| `capsh --drop=cap_kill` | **BLOCKED** | **OK** | `000001ffffffffdf` |

Bit 5 (`CAP_KILL`) cleared, everything else intact.

## The method trap worth remembering
`kill()` on a process owned by the **same** uid succeeds *without* `CAP_KILL`. My first attempts
targeted a root-owned process, which would have reported "kill works" regardless of the drop and
hidden the result. The victim must belong to a different uid.

## Alpine gotchas
- `capsh` wants `-- -c "cmd"`. Passing a shell after `--` (`-- /bin/sh -c ...`) makes capsh exec
  `/bin/sh` as a *script* → `cannot execute binary file`.
- `libcap-utils` (capsh) and `setpriv` are not installed by default; `apk add` them.

## Generalises
Any capability can be dropped the same way (`CAP_SYS_MODULE`, `CAP_NET_ADMIN`, ...), so extra
hardening is available. Each needs its own test — some are required by bwrap itself.

## Files
`tools/probe-capkill-remote.sh`. Recorded in `ANALYSIS-sandbox-and-transport.md` §2.5, which
replaces the "accepted residual risk" wording from issue 05.
