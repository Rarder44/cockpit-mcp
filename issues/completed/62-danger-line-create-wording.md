# 62 — Danger line should say: create ON means the host filesystem is writable via bind mounts

## Context (from the issue 61 real-host verification)

After the issue 61 fix the LLM's test kit on the real host shows: direct write FAIL, in-call
remount FAIL (EPERM — the fix works), but the container-bind route still PASSES — because the
Docker/Podman switch is ON there and the "Create containers / pull images" checkbox is checked
(the compose work of issues 56/57 needed it). With create allowed, `docker run --rm -v
<hostdir>:/w alpine …` works: dockerd (host ns, root, rw) creates the bind mount, the container
writes the host filesystem. That is the feature working as designed — the switch is an explicit
operator decision — but the wording does not say this consequence.

Current danger line (issue 58): "warning: Docker and Podman are exposed to the sandbox through
a filtering proxy. Containers are read-write by default — mark them read or hidden below to
restrict access."

"Mark them read or hidden" restricts EXISTING containers; a freshly CREATED one with a bind
mount writes the host fs regardless. The operator turning create ON should know that.

## Proposal (awaiting the operator's wording — issue 58 shows they care)

Add to the danger line (or the create checkbox's hint), e.g.:
"Creating containers also lets the model bind-mount host paths — that is a way to write the
host filesystem."

## Status

- [ ] operator decides the wording (or rejects the change)
- [ ] index.html/app.js wording + test_plugin.js if the text is asserted there
## Resolution (2026-12-14)

Superseded by issue 64: the operator chose the bind-filter feature instead of wording-only.
With create-time bind filtering the premise changes (create ON no longer means "the whole host
filesystem is writable" - only the writable paths are bindable), so the wording lands together
with the feature in 64.
