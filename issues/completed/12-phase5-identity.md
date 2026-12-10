# 12 — Phase 5: identity and registration

Status: **in progress**

## Goal
A token identifies the connecting MCP client and decides its `{tier, mode}`. Done when two clients
with different tiers get different results for the same command.

## Design
- A `connections` table: name, **sha256 of the token**, tier, mode, enabled, created_at. The token
  itself is never stored and never logged; it is shown once when created.
- Token arrives as `Authorization: Bearer <t>` or `X-MCP-Token: <t>`.
- `require_token` in config, **default false**: with no token configured the daemon keeps serving the
  default tier/mode, so local use and the tests keep working. Turning it on makes an unknown or
  missing token a 401. The default is false because a wrong default here means either a locked-out
  operator or an open port, and the safe-for-now choice is the one that fails loudly when enabled.
- The page gains a registrations section: list, add (token shown once), revoke.

## Note on scope
This is authentication of *which client* is calling, not authorisation of *what it runs* - that is
the tier, already enforced by sandbox.py. A token that says `admin` really does get admin.

## How it was solved

A `connections` table stores name, **sha256 of the token**, tier, mode and enabled. The token itself
is generated on the host (`secrets.token_urlsafe`), returned once over the control socket, and never
stored - so the page can say "shown once" and mean it.

Identity is resolved **before** the call is recorded, so an unauthorised call never lands in the
history and a recorded row always carries the caller's real tier and mode rather than the default.

`require_token` defaults to **false**. With it false anyone who can reach the port gets the default
tier, which is why `http_bind` defaults to loopback. The alternative default was worse in one
direction or the other: true would lock out an operator who had not registered anything yet, false
leaves the port open but only on loopback.

The page gained a registrations section: list, register (tier and mode chosen at registration),
revoke, and a token that is displayed once with an explicit note that it cannot be shown again.

## Results
`tests/test_identity.py`: **18 passed**, including the phase 5 definition of done - the same command
run by a `read_only` client and an `admin` client gives different results, and each call is
attributed to the right client in the history. Revoking takes effect on the next call.

`tests/test_plugin.js`: **24 passed** after adding the registrations UI.

## Note on scope
This authenticates *which client* is calling. Authorisation of *what it runs* is the tier, enforced
by `sandbox.py`. A token that says `admin` really does get admin - there is no second gate.
