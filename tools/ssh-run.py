#!/usr/bin/env python3
# Purpose: run a command over ssh on the target host, feeding the password from tools/remote.env
#          (the sshpass substitute: this box has no sshpass and no sudo to install it).
# Params:  the command as arguments, e.g.:
#            python3 tools/ssh-run.py "ss -tlnp | grep 8765"
#          reads HOST/PORT/USER/PASS from tools/remote.env. Root is NOT assumed; prefix with
#          `sudo` yourself if needed (it will fail without a tty for the sudo password — keep
#          commands user-level, or use `echo PASS | sudo -S`).
import os, pty, sys, re

here = os.path.dirname(os.path.abspath(__file__))
env = {}
with open(os.path.join(here, "remote.env")) as f:
    for line in f:
        line = line.strip()
        if line and "=" in line:
            k, v = line.split("=", 1)
            env[k] = v

cmd = " ".join(sys.argv[1:]) or "echo connected"
host, port, user, pw = env["HOST"], env["PORT"], env["USER"], env["PASS"]

pid, fd = pty.fork()
if pid == 0:
    os.execvp("ssh", ["ssh", "-p", port, "-o", "StrictHostKeyChecking=no",
                      "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10",
                      f"{user}@{host}", cmd])

out = b""
sent = False
while True:
    try:
        data = os.read(fd, 4096)
    except OSError:
        break
    if not data:
        break
    out += data
    if not sent and re.search(rb"(?i)password", out):
        os.write(fd, (pw + "\n").encode())
        sent = True
_, status = os.waitpid(pid, 0)
sys.stdout.write(out.decode(errors="replace"))
sys.exit(os.waitstatus_to_exitcode(status))