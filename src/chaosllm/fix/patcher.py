"""Automatic fixes, kept only when proven.

For one finding: show the model the located code, the fix recipe and the project's test style; it answers
with exact search/replace edits plus a regression test. Each attempt runs in a throwaway copy of the
project (a git worktree when possible, never your working tree):

1. the new test must FAIL on the original code (it really tests the bug),
2. the edits must apply cleanly,
3. the project's tests must pass with the edits,
4. optionally the chaos scenarios must improve with no regressions (chaosllm verify).

If a check fails, the model sees why and tries again (max 3). Only a fully verified fix is written out, as a
.patch file plus pull-request text. Nothing is ever pushed or applied to your files.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .finders import SKIP_DIRS, Finding
from .prompts import RULES
from .recipes import RECIPES
from .verify import TestRun, compare, evidence_markdown, run_tests

Complete = Callable[[list[dict]], str]  # messages -> model text

SYSTEM = (
    "You fix reliability bugs in Python projects that call AI APIs. You answer with ONE JSON object only, "
    "no prose. Edits are exact search/replace pairs: `search` must be copied character for character from "
    "the file (including indentation) and must appear exactly once."
)

FORMAT = """Answer with exactly this JSON (no markdown fences):
{
  "edits": [{"file": "path/relative/to/project.py", "search": "exact old text", "replace": "new text"}],
  "test_file": "tests/test_chaosllm_<short_name>.py",
  "test_code": "complete pytest file that FAILS on the current code and PASSES after your edits",
  "summary": "one or two sentences: what you changed and why"
}"""


@dataclass
class Attempt:
    number: int
    ok: bool
    stage: str  # parse | apply | test-fails-before | tests | chaos | done
    message: str


@dataclass
class FixResult:
    finding: Finding
    ok: bool
    attempts: list[Attempt] = field(default_factory=list)
    patch: str = ""
    summary: str = ""
    evidence: str = ""
    pr_text: str = ""
    patch_path: str = ""

    @property
    def reason(self) -> str:
        return self.attempts[-1].message if self.attempts else "not attempted"


# ------------------------------------------------------------------ context for the model


def _context(root: Path, f: Finding, around: int = 60) -> str:
    lines = (root / f.file).read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(0, f.line - 1 - around)
    end = min(len(lines), f.end_line + around)
    numbered = "\n".join(f"{i + 1:>5}| {lines[i]}" for i in range(start, end))
    return f"File `{f.file}` lines {start + 1}-{end} (line numbers are NOT part of the file):\n{numbered}"


def _test_style(root: Path, limit: int = 1500) -> str:
    for d in ("tests", "test"):
        folder = root / d
        if folder.is_dir():
            files = sorted(folder.glob("test_*.py"))
            if files:
                sample = files[0].read_text(encoding="utf-8", errors="replace")[:limit]
                return (f"The project's tests live in `{d}/` (pytest). Example test file "
                        f"`{files[0].relative_to(root).as_posix()}` (start):\n{sample}")
    return "The project has no tests folder: put the test in tests/ and use plain pytest."


def build_messages(root: Path, f: Finding) -> list[dict]:
    r = RECIPES[f.rule]
    steps = "\n".join(f"- {s}" for s in r.steps)
    rules = "\n".join(f"- {x}" for x in RULES)
    user = (
        f"Bug: {r.title}\nWhere: {f.file} line {f.line}" + (f" in {f.function}" if f.function else "") + "\n"
        f"What's wrong: {f.message}\nWhy it matters: {r.problem}\n\n"
        f"Known fix:\n{steps}\nExample of the fixed pattern:\n{r.example}\n\n"
        f"Regression test idea: {r.test_idea}\n\nRules:\n{rules}\n"
        "- The test must not call a real AI API or the network: use a fake object, monkeypatch, or a local "
        "stub server, and finish in a few seconds.\n\n"
        f"{_context(root, f)}\n\n{_test_style(root)}\n\n{FORMAT}"
    )
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse_answer(text: str) -> dict[str, Any]:
    """The first JSON object in the answer (fences and chatter around it are ignored)."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("the answer has no JSON object")
    data = json.loads(m.group(0))
    edits = data.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ValueError("the answer has no edits")
    for e in edits:
        if not all(isinstance(e.get(k), str) for k in ("file", "search", "replace")):
            raise ValueError("every edit needs file, search and replace strings")
        if e["search"] == e["replace"]:
            raise ValueError(f"an edit in {e['file']} changes nothing")
    if not isinstance(data.get("test_file"), str) or not isinstance(data.get("test_code"), str):
        raise ValueError("the answer needs test_file and test_code")
    tf = data["test_file"]
    if Path(tf).is_absolute() or ".." in Path(tf).parts or not tf.endswith(".py"):
        raise ValueError(f"test_file must be a relative .py path inside the project, got {tf!r}")
    return data


# ------------------------------------------------------------------ sandbox


class Sandbox:
    """A throwaway copy of the project: a git worktree at HEAD, or a plain copy without git."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.dir = Path(tempfile.mkdtemp(prefix="chaosllm-fix-"))
        self.git = (root / ".git").exists() and shutil.which("git") is not None
        if self.git:
            target = self.dir / "work"
            r = subprocess.run(["git", "worktree", "add", "--detach", str(target), "HEAD"], cwd=root,
                               capture_output=True, text=True)
            if r.returncode != 0:
                self.git = False
        if not self.git:
            shutil.copytree(root, self.dir / "work", ignore=shutil.ignore_patterns(*SKIP_DIRS),
                            dirs_exist_ok=True)
        self.path = self.dir / "work"

    def env(self) -> dict[str, str]:
        """Imports must come from this copy, even if the project is pip-installed in editable mode."""
        e = dict(os.environ)
        paths = [str(self.path / "src"), str(self.path)]
        if e.get("PYTHONPATH"):
            paths.append(e["PYTHONPATH"])
        e["PYTHONPATH"] = os.pathsep.join(paths)
        e["PYTHONDONTWRITEBYTECODE"] = "1"
        return e

    def apply(self, edits: list[dict]) -> None:
        for e in edits:
            rel = Path(e["file"])
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"edit path must stay inside the project: {e['file']}")
            target = self.path / rel
            if not target.is_file():
                raise ValueError(f"{e['file']} doesn't exist")
            text = target.read_text(encoding="utf-8")
            n = text.count(e["search"])
            if n != 1:
                raise ValueError(f"the search text appears {n} times in {e['file']} (it must appear exactly once)")
            target.write_text(text.replace(e["search"], e["replace"], 1), encoding="utf-8")

    def write(self, rel: str, code: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding="utf-8")

    def reset(self) -> None:
        if self.git:
            subprocess.run(["git", "checkout", "--", "."], cwd=self.path, capture_output=True)
            subprocess.run(["git", "clean", "-fdq"], cwd=self.path, capture_output=True)
        else:
            shutil.rmtree(self.path, ignore_errors=True)
            shutil.copytree(self.root, self.path, ignore=shutil.ignore_patterns(*SKIP_DIRS))

    def diff(self, files: list[str]) -> str:
        if self.git:
            subprocess.run(["git", "add", "-N", "--", *files], cwd=self.path, capture_output=True)
            r = subprocess.run(["git", "diff", "--", *files], cwd=self.path, capture_output=True, text=True)
            return r.stdout
        import difflib
        out = []
        for rel in files:
            old_p, new_p = self.root / rel, self.path / rel
            old = old_p.read_text(encoding="utf-8").splitlines(True) if old_p.exists() else []
            new = new_p.read_text(encoding="utf-8").splitlines(True) if new_p.exists() else []
            out += difflib.unified_diff(old, new, f"a/{rel}", f"b/{rel}")
        return "".join(out)

    def close(self) -> None:
        if self.git:
            subprocess.run(["git", "worktree", "remove", "--force", str(self.path)], cwd=self.root,
                           capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)


# ------------------------------------------------------------------ the loop


def _pytest_cmd(test_command: str, test_file: str) -> str:
    """Run only the new test, with the same runner as the project's test command."""
    if "pytest" in test_command:
        head = test_command.split("pytest")[0] + "pytest"
        return f"{head} -q {test_file}"
    return f"python -m pytest -q {test_file}"


def _check_fix(box: Sandbox, data: dict[str, Any], test_command: str, test_timeout: float,
               chaos: Callable[[Sandbox], dict[str, Any]] | None,
               before: dict[str, Any] | None) -> tuple[str, str, str]:
    """Prove one proposed fix in the sandbox. Returns (failed stage, why, evidence); stage "" means proven."""
    only_test = _pytest_cmd(test_command, data["test_file"])
    # 1. the new test must fail on the original code
    box.write(data["test_file"], data["test_code"])
    if run_tests(only_test, cwd=str(box.path), timeout=test_timeout, env=box.env()).passed:
        return ("test-fails-before", "the new test already passes on the unfixed code, so it doesn't test "
                "the bug. Make it reproduce the failure.", "")
    # 2. apply the edits
    try:
        box.apply(data["edits"])
    except (ValueError, OSError) as e:
        return "apply", str(e), ""
    # 3. the new test and the whole suite must pass
    post = run_tests(only_test, cwd=str(box.path), timeout=test_timeout, env=box.env())
    if not post.passed:
        return "tests", f"the new test still fails after the edits:\n{post.tail[-1500:]}", ""
    suite: TestRun = run_tests(test_command, cwd=str(box.path), timeout=test_timeout, env=box.env())
    if not suite.passed:
        return "tests", f"the project's tests fail with the edits:\n{suite.tail[-1500:]}", ""
    # 4. chaos scenarios (optional)
    if chaos is None or before is None:
        return "", "", ""
    v = compare(before, chaos(box), suite)
    return ("chaos", v.reason, "") if not v.ok else ("", "", evidence_markdown(v))


def fix_finding(root: str | Path, f: Finding, complete: Complete, test_command: str = "python -m pytest -q",
                max_attempts: int = 3, chaos: Callable[[Sandbox], dict[str, Any]] | None = None,
                before: dict[str, Any] | None = None, test_timeout: float = 1800.0) -> FixResult:
    """Try up to `max_attempts` times to produce a verified fix for one finding."""
    root = Path(root).resolve()
    result = FixResult(f, False)
    messages = build_messages(root, f)
    box = Sandbox(root)
    try:
        for n in range(1, max_attempts + 1):
            box.reset()
            try:
                reply = complete(messages)
            except Exception as e:  # the fixer model itself failed: stop, don't spin
                result.attempts.append(Attempt(n, False, "model", str(e)))
                break
            messages.append({"role": "assistant", "content": reply})
            try:
                data = parse_answer(reply)
            except (ValueError, json.JSONDecodeError) as e:
                data, (stage, why, evidence) = {}, ("parse", str(e), "")
            else:
                stage, why, evidence = _check_fix(box, data, test_command, test_timeout, chaos, before)
            if stage:
                result.attempts.append(Attempt(n, False, stage, why))
                messages.append({"role": "user", "content": f"That attempt failed at '{stage}': {why}\n"
                                 "Fix the problem and answer again with the full JSON."})
                continue
            result.evidence = evidence or result.evidence
            files = sorted({e["file"] for e in data["edits"]} | {data["test_file"]})
            result.patch = box.diff(files)
            result.summary = str(data.get("summary", "")).strip()
            result.ok = True
            result.attempts.append(Attempt(n, True, "done", "verified: the new test failed before the fix, "
                                           "passes after it, and the project's tests pass"))
            result.pr_text = pr_text(result, test_command)
            return result
        return result
    finally:
        box.close()


def pr_text(res: FixResult, test_command: str) -> str:
    f, r = res.finding, RECIPES[res.finding.rule]
    parts = [
        f"## {r.title}",
        "",
        f"**Problem:** {f.message}",
        "",
        f"{r.problem}",
        "",
        f"**Fix:** {res.summary or r.steps[0]}",
        "",
        f"**Test:** a regression test that fails before this change and passes after it. "
        f"`{test_command}` passes.",
    ]
    if res.evidence:
        parts += ["", res.evidence.strip()]
    parts += ["", "Found with [ChaosLLM](https://github.com/elijaharasavilli/chaosllm), a chaos-testing tool for "
                  "LLM apps. The patch was drafted with AI help and checked by me: the test, the suite and the "
                  "chaos run above."]
    return "\n".join(parts) + "\n"


def write_outputs(res: FixResult, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{res.finding.rule}-{Path(res.finding.file).stem}-L{res.finding.line}"
    patch = out / f"{stem}.patch"
    patch.write_text(res.patch, encoding="utf-8")
    (out / f"{stem}.PR.md").write_text(res.pr_text, encoding="utf-8")
    res.patch_path = str(patch)
    return patch
