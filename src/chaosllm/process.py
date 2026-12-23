"""Start the app as a separate process, stop it when it hangs, and say how it ended."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
from dataclasses import dataclass
from typing import Any

TRACEBACK = "Traceback (most recent call last)"
_NODE_STACK = re.compile(r"^\s+at .+:\d+:\d+\)?\s*$", re.M)  # "    at run (file:///app/agent.mjs:12:9)"
_GO_PANIC = re.compile(r"^panic: .*\n(.*\n)*?goroutine \d+", re.M)


def looks_crashed(text: str) -> bool:
    """An unhandled error: a Python traceback, a Node.js stack trace or a Go panic."""
    return TRACEBACK in text or bool(_NODE_STACK.search(text)) or bool(_GO_PANIC.search(text))


@dataclass
class Outcome:
    """What happened when the app ran (independent of how it was run)."""

    finished: bool  # False = killed by timeout
    success: bool  # exit code 0 / function returned
    crashed: bool  # traceback / unexpected exception
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    error: str = ""


def _kill_tree(p: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            p.kill()
        except OSError:
            pass


_SHELL_TOKENS = {"|", "||", "&&", "&", ";", ">", ">>", "<", "2>", "2>&1", "1>"}


def split_command(cmd: str) -> list[str]:
    """Turn "python app.py --flag 'two words'" into an argument list, without a shell.

    Raises ValueError for an empty command, or one that needs shell features (pipes, &&, redirects),
    so the user can pass --shell on purpose instead.
    """
    if os.name == "nt":
        parts = shlex.split(cmd, posix=False)
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    else:
        parts = shlex.split(cmd)
    if not parts:
        raise ValueError("the command is empty")
    if any(p in _SHELL_TOKENS for p in parts):
        raise ValueError(f"{cmd!r} uses shell features (pipes, &&, redirects). Add --shell to run it through "
                         "your shell, or put it in a script.")
    if os.name == "nt":
        found = shutil.which(parts[0])  # finds npm.cmd, uv.exe and other launchers on PATH
        if found:
            parts[0] = found
    return parts


def run_process(cmd: str, env: dict[str, str], timeout: float, cwd: str | None = None,
                shell: bool = False) -> Outcome:
    """Run the app. No shell unless asked for, so the command string is never interpreted twice."""
    args: str | list[str] = cmd if shell else split_command(cmd)
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen(args, shell=shell, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **kwargs)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return Outcome(finished=False, success=False, crashed=False, exit_code=None, stdout=out or "",
                       stderr=err or "", error=f"killed after {timeout:g}s timeout")
    crashed = p.returncode != 0 and (looks_crashed(err or "") or looks_crashed(out or ""))
    return Outcome(finished=True, success=p.returncode == 0, crashed=crashed, exit_code=p.returncode,
                   stdout=out or "", stderr=err or "")
