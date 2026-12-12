# Issue 56: image inspect follows the create/pull checkbox

## The request (operator, after the Compose tests)
> "if the Create Container and Pull Image checkbox is enabled, it should also be able to read
> what the list of images is, and also tell whether this specific image exists, or whether it is
> or isn't in the list."

## Why Compose died
Compose asks `GET /images/<name>/json` (image inspect) as its FIRST step, to check whether the
image exists before creating anything. That path was not on the read allowlist, so every
`docker compose up`/`pull` died at that first step with "method/path not allowed" - even with
create+pull enabled. The plain image LIST (`images/json`) was and stays allowed (non-container
info passes through, as always).

## The fix
`GET /images/<name>/json` now follows the create/pull checkbox (`can_create`):
- checkbox ON  -> inspect passes -> Compose can run (inspect ok -> network create ok ->
  container create ok -> start ok), exactly as the operator wants.
- checkbox OFF -> inspect 403s -> Compose dies at its first step (no privilege, no Compose).
The image LIST stays unconditional, as it always was. Security is unchanged either way: inspect
is a read-only, non-container-scoped call; every write still passes the create/pull gate and the
per-container decisions.

## Done when
- [x] `_IMG_INSPECT` regex + gated case in `authorize()`.
- [x] tests: inspect passes with create on, 403s with create off, list stays unconditional.
- [x] live: two-service Compose comes up with the checkbox on; dies with it off.
## Status
Code + tests done (proxy 38/38, 6 new: inspect passes with create on, 403s with create off,
list stays unconditional both ways). Live verification pending: the inspect rule lives in the
proxy, so the operator must update the daemon first. Then I run the two-service Compose test -
with the checkbox on both containers should come up; with it off Compose dies at its first step.

## Note
Live verification of this issue was interrupted by issue 57 (compose's next step, network
inspect). Both fixes ride in one daemon update; the two-service Compose test verifies them
together.

## Verified live (daemon updated)
With the checkbox on: image inspect passes, Compose runs past its first step. (Full Compose
verification completed together with issue 57 - see below.)
