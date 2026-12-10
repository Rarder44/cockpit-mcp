"""Run a command and return its outcome as data.

PHASE 1: the command runs directly, unsandboxed. Phase 2 wraps it in the bwrap sandbox and applies
the tier. The signature already carries the tier so phase 2 does not change the callers.
"""
import subprocess
import time


class Result:
    """exit_code, output, duration_ms. output is always a string; failures are reported in it."""

    def __init__(self, exit_code, output, duration_ms):
        self.exit_code = exit_code
        self.output = output
        self.duration_ms = duration_ms


def run(argv, cwd=None, timeout=30, tier="read_only"):
    """Run argv in cwd. Never raises: a failure comes back as a Result with a non-zero exit code."""
    if not argv or not isinstance(argv, list):
        return Result(-1, f"argv must be a non-empty list, got {argv!r}", 0)

    started = time.monotonic()
    try:
        p = subprocess.run(
            argv,
            cwd=cwd or "/",
            capture_output=True,
            timeout=timeout,
            # no shell: the model gives an argv, never a command line to interpret
            shell=False,
        )
        out = (p.stdout or b"").decode("utf-8", "replace")
        err = (p.stderr or b"").decode("utf-8", "replace")
        text = out + (f"\n[stderr]\n{err}" if err.strip() else "")
    except subprocess.TimeoutExpired as e:
        elapsed = int((time.monotonic() - started) * 1000)
        partial = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else ""
        return Result(124, f"{partial}\n[timed out after {timeout}s]", elapsed)
    except FileNotFoundError:
        return Result(127, f"executable not found: {argv[0]}", 0)
    except PermissionError as e:
        return Result(126, f"permission denied: {e}", 0)
    except Exception as e:
        # anything else is still data: the model gets a message, the daemon keeps running
        return Result(-1, f"execution failed: {type(e).__name__}: {e}", 0)

    return Result(p.returncode, text, int((time.monotonic() - started) * 1000))
