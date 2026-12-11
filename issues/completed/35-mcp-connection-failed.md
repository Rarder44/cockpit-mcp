# 35 — MCP client "connection failed" on port 8765

## Symptom
The LLM client cannot connect to http://<host>:8765/mcp, with or without the /mcp path.

## Diagnosis (no remote access to the real host; operator ran the checks)
- `ss -tlnp | grep 8765` -> LISTEN 127.0.0.1:8765 : the daemon RUNS but binds loopback only.
- Log shows a healthy start: "[mcp] listening on http://127.0.0.1:8765/mcp".
- config-DEFAULT.ini ships http_bind = 127.0.0.1 and require_token = false; the install copies
  it to /etc/cockpit-mcp/config.ini and leaves it alone on reinstall.
So it was never "the server not starting": it only answers the local machine.

## Fix (operator-side, no code change)
On the Cockpit host:
    sudo sed -i -e 's/^http_bind *=.*/http_bind = 0.0.0.0/' \
                -e 's/^require_token *=.*/require_token = true/' /etc/cockpit-mcp/config.ini
    sudo systemctl restart cockpit-mcp.service
require_token goes true together with the exposure (the loopback default exists BECAUSE the token
is off by default; the token box on the page is what the client pastes as Bearer).
If still unreachable after that: firewall (firewall-cmd --add-port=8765/tcp).

## Added while diagnosing
- `tools/ssh-run.py`: sshpass substitute (this box has no sshpass and no sudo); feeds the
  password from tools/remote.env over a pty. Note: remote.env currently points at the TEST
  container only, so it cannot reach the real host.

## Follow-up (repo side)
config-DEFAULT.ini changed: http_bind = 0.0.0.0 and require_token = true (comments updated).
Fresh installs now listen on the LAN with the token enforced, so the URL the page shows works.
NOTE: an already-installed machine keeps its /etc/cockpit-mcp/config.ini (install.sh leaves it
alone), so it still needs the sed + restart, or a Cockpit root shell to paste it in.
Tests: config parses (0.0.0.0/True), test_daemon_log 10/10, test_identity 18/18, test_system_token 20/20.

## Post-mortem (token "rejection" chapter)
The daemon (even the v20 one) was NEVER rejecting a valid token: the test token sent by the AI
assistant was being redacted/truncated in its tool-call pipeline to the literal "Kahse…W"
(a 9-char string), so every curl carried a wrong token and got the correct 401. Reproduced
locally with a tagged debug print (token vs sys_tok), confirmed equal=True with the full 32-char
token, command landed in the approval queue (mode=approval blocks the request until the page
answers — curl then times out, by design). No code bug; debug print removed, tree clean.
Lesson: the token string must never be retyped through chat/tool layers — the client should read
it from the page directly; regenerate it after testing since it circulated in chat.
