# Issue 57: network inspect must not leak hidden containers (Compose's next step)

## Found during
Issue 56's live verification. The image-inspect fix worked - Compose advanced past its first
step - and then hit the NEXT gap: `refused GET /v1.57/networks/pc_default`. Compose inspects
its project network (does it exist? create or reuse?) and that path was not on the allowlist.

## The security angle
A network inspect answer (`GET /networks/<id>`) carries a `Containers` map: every connected
container by FULL ID, name, IP and MAC. Relaying it raw would let the model enumerate HIDDEN
containers (list networks -> inspect each -> read the connected ids/names), breaking the
operator's standing rule that hidden wins over everything. The network LIST (`GET /networks`)
carries no container info and stays unconditional, as always.

## The fix
- `GET /networks/<id>` is allowed (not gated on the checkbox - networks are not containers), but
  its answer goes through a new `scrub_network()` transform: hidden container ids are stripped
  from the `Containers` map, everything else passes. Fail closed: if a hidden set exists and the
  body is not the expected JSON object, answer 502 rather than relay an unscrubbed answer.
- No hidden set = passthrough (nothing to hide).
- A 404 (network does not exist, the normal Compose "create it" path) passes through untouched.

## Done when
- [x] `_NET_INSPECT` regex + `("pass", "netinspect")` case + `scrub_network()`/`_hidden_cid()`.
- [x] tests: hidden stripped, visible kept, no-hidden passthrough, non-JSON fails closed,
      the path is allowed end-to-end.
- [x] live: the two-service Compose comes up with the checkbox on (network + both containers).
## Status
Code + tests done (proxy 46/46, 8 new; filter 65/65 unchanged). Live verification pending the
daemon update, shared with issue 56: once the daemon runs both fixes, the two-service Compose
should come up fully (inspect -> network -> both containers) with the checkbox on.

## Verified live (daemon updated)
The two-service Compose came up fully: network pc_default created, pc-web-1 + pc-db-1 created
and started, both "Up", both on the shared pc_default network (grouped), both visible in the
filtered list (page view), zero refusals in the log, disk count 21 -> 23. Issues 56 + 57 together
make Docker Compose work under the create/pull checkbox.
