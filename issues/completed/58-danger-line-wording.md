# 58 — Rewrite the Docker/Podman danger line to match the proxy world

## The request (operator)
The red line that appears when the Docker/Podman box is checked was "no longer consistent with
what's happening at the moment" — rewrite it.

## What was stale
The old text (issue 27 era): "Docker and Podman are not mounted read-only — a read-only command
could run commands inside a container." That described the pre-proxy world, when enabling meant a
raw read-write socket mount. It is no longer true:
- the socket is now exposed through the daemon's FILTERING PROXY (issue 44), not a raw mount;
- what the model may do is governed by the policy below (issue 52/54): hidden wins, explicit read
  wins, and NO DECISION = READ-WRITE (issue 54, verified live);
- the read/hidden/read-write dropdowns and the create/pull checkbox appear right below when the
  box is checked.

## The fix (plugin/index.html, the #docker-warn span)
New text: "warning: Docker and Podman are exposed to the sandbox through a filtering proxy.
Containers are read-write by default — mark them read or hidden below to restrict access."
The neighbouring comment ("On = mounted") was corrected to "exposed through the filtering proxy".
The off-state tooltip (line 72) was left as-is — it is still accurate.

## Tests
plugin 74/74 — the danger-line checks assert visibility (hidden on/off), not the text, so the
wording change is transparent to them.

## Resolution
Done in one pass: message + comment rewritten, tests green, docs already describe only the
line's existence (still true), so no .AGENTIC_PROGRAMMING change was needed.