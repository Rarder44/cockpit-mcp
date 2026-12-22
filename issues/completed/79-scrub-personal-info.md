# 79 — scrub personal info from the published tree

## Why
The repo is public on GitHub (Rarder44/cockpit-mcp). An audit (2026-12-22) found no credentials
anywhere — no passwords, tokens or keys in the tree or in the history — but a few identifying
strings leaked into the published files:

1. LAN IP `192.168.1.240` (the lab/test host) in two completed issues:
   - `pi-mcp-header-missing-bearer.md` (curl target + the local absolute project path
     `/mnt/dati/Linux_Win_share/Projects/cockpit-mcp/.pi/cockpit-mcp.token`)
   - `sandbox-can-signal-root-host-processes.md` ("target 192.168.1.240")
2. The host's standard username `neo` (uid 1000) in five tracked files:
   issues 43, 46, 47, a comment in `plugin/install.sh`, a comment in `tests/test_sandbox.py`.

Private/local files that legitimately keep the real values (gitignored, never committed):
`.pi/mcp.json`, `.pi/cockpit-mcp.token`, `tools/remote.env`.

## Plan
- Replace `192.168.1.240` with `<host-ip>` in the two issues; the absolute token path with the
  project-relative `.pi/cockpit-mcp.token`.
- Replace the `neo` username with neutral wording ("the host's standard user", `/home/<user>`)
  in issues 43/46/47 and in the two code comments. Comments only — no logic changes.
- `.gitignore`: add `*.token` as a belt-and-braces rule so a stray token file can never be
  committed (`.pi/`, `.secrets/`, `.telegram/`, `tools/remote.env` were already covered).
- Commit + push. The OLD commits on GitHub keep the old strings — accepted by the operator,
  no history rewrite.

## Resolution (2026-12-22)
Done as planned. All occurrences replaced across 7 tracked files: the two issues with the IP
(+ the absolute project path), issues 43/46/47 and the two code comments for the username
("the host's standard user", `/home/<user>`). Comments-only in `plugin/install.sh` and
`tests/test_sandbox.py`: `bash -n` and `py_compile` green. Residual grep over `git ls-files` is
clean. `.gitignore` gained `*.token` (verified with `git check-ignore`; `.pi/`, `.secrets/`,
`.telegram/`, `tools/remote.env` were already ignored). The local-only files that legitimately
hold the real values (`.pi/mcp.json`, `.pi/cockpit-mcp.token`, `tools/remote.env`) stay
untouched. Pushed: the old commits on GitHub keep the old strings — operator decision,
no history rewrite.