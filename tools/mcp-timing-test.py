#!/usr/bin/env python3
# Purpose: launch K MCP commands at once and MEASURE, mechanically, how long each takes from
#          launch to answer — including the human approval in the middle. The stopwatch lives
#          here, not in anybody's chat.
# Params:  --token TOK     Bearer token (default: read from the local history db)
#          --db PATH       history db holding the token (default /var/lib/cockpit-mcp/history.db)
#          --host H        MCP server (default 127.0.0.1)
#          --port P        MCP port (default 8765)
#          --cmds "a|b"    '|' separated commands to launch (default two echoes)
#          --wait S        max seconds to wait for all answers (default 300)
# Usage:   python3 tools/mcp-timing-test.py                 # on the Cockpit host, token from db
#          python3 tools/mcp-timing-test.py --host my.host --token ***
import json
import sqlite3
import sys
import threading
import time
import urllib.request

HOST, PORT, WAIT = "127.0.0.1", 8765, 300
DB = "/var/lib/cockpit-mcp/history.db"
TOKEN = None
CMDS = ["echo timing-one", "echo timing-two"]

args = sys.argv[1:]
i = 0
while i < len(args):
    a = args[i]
    if a == "--token": TOKEN = args[i + 1]; i += 2
    elif a == "--db": DB = args[i + 1]; i += 2
    elif a == "--host": HOST = args[i + 1]; i += 2
    elif a == "--port": PORT = int(args[i + 1]); i += 2
    elif a == "--wait": WAIT = int(args[i + 1]); i += 2
    elif a == "--cmds": CMDS = args[i + 1].split("|"); i += 2
    else:
        print(f"unknown option: {a}", file=sys.stderr); sys.exit(2)

if TOKEN is None:
    try:
        con = sqlite3.connect(DB)
        TOKEN = con.execute("SELECT value FROM settings WHERE key='system_token'").fetchone()[0]
    except Exception as e:
        print(f"no token: pass --token TOK or point --db at the history db ({e})", file=sys.stderr)
        sys.exit(1)

URL = f"http://{HOST}:{PORT}/mcp"
results = {}          # index -> (status, detail, seconds)
lock = threading.Lock()


def one(idx, argv):
    body = json.dumps({"jsonrpc": "2.0", "id": idx + 1, "method": "tools/call",
                       "params": {"name": "run_command", "arguments": {"argv": argv.split()}}})
    req = urllib.request.Request(URL, data=body.encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + TOKEN})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=WAIT) as r:
            payload = json.loads(r.read())
        secs = time.monotonic() - t0
        text = payload.get("result", {}).get("content", [{}])[0].get("text", "")
        with lock:
            results[idx] = ("answered", text, secs)
    except Exception as e:
        with lock:
            results[idx] = ("FAILED", str(e), time.monotonic() - t0)


print(f"launching {len(CMDS)} commands at {time.strftime('%H:%M:%S')} against {URL}")
print("answer them on the Cockpit page — this script only measures\n")
threads = []
for i, cmd in enumerate(CMDS):
    t = threading.Thread(target=one, args=(i, cmd))
    t.start()
    threads.append(t)
    time.sleep(0.2)   # stagger a little so the queue order is deterministic

t_start = time.monotonic()
for t in threads:
    t.join(timeout=WAIT + 10)
total = time.monotonic() - t_start

print(f"{'command':<22} {'result':<10} {'seconds':>8}")
ok = 0
for i, cmd in enumerate(CMDS):
    status, detail, secs = results.get(i, ("no answer", "", 0))
    ok += status == "answered"
    print(f"{cmd:<22} {status:<10} {secs:>8.1f}")
    if status == "answered":
        print(f"{'':<22} {detail[:100]}")
print(f"\nall answered in {total:.1f}s ({ok}/{len(CMDS)})")
sys.exit(0 if ok == len(CMDS) else 1)