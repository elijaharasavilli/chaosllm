"""Static finders: point at the exact lines that make an AI app fragile.

Reads Python files with the standard `ast` module (never imports or runs the code). Each finding names a
fix recipe and the ChaosLLM scenarios that would expose it, so a chaos run can confirm it.

Silence a line with a comment:  # chaosllm: ignore   or   # chaosllm: ignore[timeout]
"""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .recipes import RECIPES

SECONDARY_DIRS = {"examples", "example", "docs", "doc", "cookbook", "cookbooks", "notebooks", "benchmarks",
                  "scripts"}
SKIP_DIRS = {".git", ".hg", ".venv", "venv", "env", "node_modules", "site-packages", "__pycache__", "build",
             "dist", ".tox", ".nox", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".eggs"}
TEST_DIR_NAMES = {"tests", "test", "testing"}
MAX_FILE_BYTES = 1_500_000

# AI SDK clients that default to a very long (or no) timeout. value = keyword(s) that set a timeout.
CLIENTS: dict[str, tuple[str, ...]] = {
    "OpenAI": ("timeout",), "AsyncOpenAI": ("timeout",),
    "AzureOpenAI": ("timeout",), "AsyncAzureOpenAI": ("timeout",),
    "Anthropic": ("timeout",), "AsyncAnthropic": ("timeout",),
    "AnthropicBedrock": ("timeout",), "AnthropicVertex": ("timeout",),
    "Groq": ("timeout",), "AsyncGroq": ("timeout",),
    "Together": ("timeout",), "AsyncTogether": ("timeout",),
    "Cerebras": ("timeout",), "AsyncCerebras": ("timeout",),
}
LITELLM_CALLS = {"completion", "acompletion", "responses", "aresponses"}
AI_HINTS = re.compile(
    r"openai|anthropic|google\.genai|google\.generativeai|groq|litellm|mistral|cohere|together|"
    r"chat/completions|/v1/messages|generateContent|api\.openai\.com|generativelanguage", re.I)
IGNORE_RE = re.compile(r"#\s*chaosllm:\s*ignore(?:\[([\w,\s-]+)\])?", re.I)


@dataclass
class Finding:
    rule: str  # = the recipe key
    title: str
    message: str  # what is wrong on this line, specifically
    file: str  # relative to the scanned folder, with / separators
    line: int
    end_line: int
    function: str  # enclosing function ("" = module level)
    code: str  # the offending lines
    scenarios: list[str]
    severity: str  # high | medium
    confidence: str  # high | medium
    confirmed_by: list[str] = field(default_factory=list)  # failing chaos scenarios that match

    @property
    def id(self) -> str:
        return f"{self.rule}:{self.file}:{self.line}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        return d


# --------------------------------------------------------------------------- helpers


def _name(node: ast.AST) -> str:
    """Last part of a called name: OpenAI for OpenAI(...) and openai.OpenAI(...)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _kwargs(call: ast.Call) -> set[str]:
    return {k.arg for k in call.keywords if k.arg}


def _has_star_kwargs(call: ast.Call) -> bool:
    return any(k.arg is None for k in call.keywords)


def _catches(handler: ast.ExceptHandler, names: set[str]) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(_name(t) in names for t in types)


class _Scanner(ast.NodeVisitor):
    def __init__(self, rel: str, lines: list[str], source: str) -> None:
        self.rel = rel
        self.lines = lines
        self.source = source
        self.ai_file = bool(AI_HINTS.search(source))
        lines_wo_clients = re.sub(r"max_retries\s*=\s*0", "", source)
        self.has_tenacity_or_backoff = bool(re.search(r"tenacity|backoff|retr(y|ies)|attempt", lines_wo_clients,
                                                      re.I))
        self.tree: ast.AST | None = None
        self.reported_owners: set[tuple[str, str]] = set()
        # In some files "requests" is a list or an object of the project, not the HTTP library
        self.has_requests = bool(re.search(r"^\s*(import requests\b|from requests\b|import .*, ?requests\b)", source, re.M))
        self.mentions_quota = "insufficient_quota" in source or "quota" in source.lower()
        self.findings: list[Finding] = []
        self.func_stack: list[ast.AST] = []
        self.try_stack: list[ast.Try] = []

    # ------------------------------------------------------------------ plumbing
    def _func_name(self) -> str:
        names = [f.name for f in self.func_stack if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        return ".".join(names)

    def _ignored(self, line: int, rule: str) -> bool:
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        m = IGNORE_RE.search(text)
        if not m:
            return False
        only = m.group(1)
        return not only or rule in {r.strip() for r in only.split(",")}

    def _add(self, rule: str, node: ast.AST, message: str, severity: str = "high",
             confidence: str = "high", scenarios: Iterable[str] | None = None) -> None:
        line = getattr(node, "lineno", 1)
        end = getattr(node, "end_lineno", line) or line
        if self._ignored(line, rule):
            return
        recipe = RECIPES[rule]
        code = "\n".join(self.lines[line - 1:end])
        self.findings.append(Finding(
            rule=rule, title=recipe.title, message=message, file=self.rel, line=line, end_line=end,
            function=self._func_name(), code=code, scenarios=list(scenarios or recipe.scenarios),
            severity=severity, confidence=confidence))

    def _inside_try_catching(self, names: set[str]) -> bool:
        return any(any(_catches(h, names) for h in t.handlers) for t in self.try_stack)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_decorators(node)
        self.func_stack.append(node)
        saved, self.try_stack = self.try_stack, []  # a try outside the function doesn't protect its body
        self.generic_visit(node)
        self.try_stack = saved
        self.func_stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Try(self, node: ast.Try) -> None:
        self.try_stack.append(node)
        for stmt in node.body:
            self.visit(stmt)
        self.try_stack.pop()
        for part in (*node.handlers, *node.orelse, *node.finalbody):
            self.visit(part)

    visit_TryStar = visit_Try  # type: ignore[assignment]

    # ------------------------------------------------------------------ rules
    def visit_Call(self, node: ast.Call) -> None:
        name = _name(node.func)
        dotted = _dotted(node.func)
        kw = _kwargs(node)
        if name in CLIENTS:
            self._check_sdk_client(node, name, kw)
        self._check_other_timeouts(node, name, dotted, kw)
        self._check_tool_json(node, dotted)
        self._check_retry_config(node, name, dotted)
        self.generic_visit(node)

    def _check_sdk_client(self, node: ast.Call, name: str, kw: set[str]) -> None:
        """An AI SDK client without a timeout, or with its own retries turned off and nothing instead."""
        no_timeout = not (kw & set(CLIENTS[name]))
        if _has_star_kwargs(node):
            if no_timeout and "timeout" not in self._scope_source():
                self._add("timeout", node,
                          f"{name}(**...) gets its settings from a dict, but nothing in this function sets a "
                          "timeout, so a silent server blocks for the SDK default (600 s for OpenAI/Anthropic).",
                          confidence="medium")
        elif no_timeout:
            self._add("timeout", node,
                      f"{name}(...) is created without timeout=, so a silent server blocks for the SDK "
                      "default (600 s for OpenAI/Anthropic) and is then retried.")
        if "max_retries" in kw and self._kw_value(node, "max_retries") == 0 and not self.has_tenacity_or_backoff:
            self._add("own_retry", node, f"{name}(max_retries=0) turns off the SDK retries and this file has "
                      "no retry of its own, so one 429 or 503 fails the task.", confidence="medium")

    def _check_other_timeouts(self, node: ast.Call, name: str, dotted: str, kw: set[str]) -> None:
        """google-genai, LiteLLM and raw HTTP calls to an AI API without a timeout."""
        if _has_star_kwargs(node):
            return
        if dotted.endswith("genai.Client") and "http_options" not in kw:
            self._add("timeout", node, "genai.Client(...) without http_options=HttpOptions(timeout=...) "
                      "waits as long as the connection stays open.", confidence="medium")
        if name in LITELLM_CALLS and dotted.startswith("litellm") and not kw & {"timeout", "request_timeout"}:
            self._add("timeout", node, f"{dotted}(...) has no timeout=, so a hung provider blocks for "
                      "LiteLLM's default (600 s).")
        # httpx has a 5 s default; requests has none
        if self.ai_file and self.has_requests and dotted in {"requests.post", "requests.get", "requests.request"} and "timeout" not in kw:
            self._add("requests_timeout", node, f"{dotted}(...) has no timeout, so the agent waits "
                      "forever if that server (an AI API or a tool's web service) stops answering.")

    def _check_tool_json(self, node: ast.Call, dotted: str) -> None:
        """Tool-call arguments from the model parsed with json.loads and no try/except."""
        if dotted not in {"json.loads", "loads"} or not node.args:
            return
        if isinstance(node.args[0], ast.Name) and not re.search(r"tool|function", self._scope_source(), re.I):
            return  # a plain variable called "arguments" in code that has nothing to do with tools
        arg_src = ast.unparse(node.args[0])
        if re.search(r"argument", arg_src) and not re.search(r"\brow\b|_row\b|record|\bdb\b", arg_src) and \
                not self._inside_try_catching({"JSONDecodeError", "ValueError", "Exception", "BaseException"}):
            self._add("tool_json", node, f"json.loads({arg_src}) has no try/except, so cut-off or "
                      "invalid tool arguments from the model crash the agent.")

    @staticmethod
    def _kw_value(node: ast.Call, key: str):
        for k in node.keywords:
            if k.arg == key and isinstance(k.value, ast.Constant):
                return k.value.value
        return None

    def visit_Subscript(self, node: ast.Subscript) -> None:
        # response.choices[0] / response.candidates[0] without a length check
        if isinstance(node.value, ast.Attribute) and node.value.attr in {"choices", "candidates"} and \
                isinstance(node.slice, ast.Constant) and node.slice.value == 0:
            owner = ast.unparse(node.value)
            once = (self._func_name(), owner)
            if once not in self.reported_owners and not self._guarded_list(owner) and \
                    not self._validated(ast.unparse(node.value.value)) and not self._inside_try_catching(
                    {"IndexError", "LookupError", "Exception", "BaseException"}):
                self.reported_owners.add(once)
                self._add("empty_choices", node, f"{owner}[0] is read without checking {owner} is non-empty, "
                          "so an empty list from the provider raises IndexError.")
        # tools[name] lookup with a name chosen by the model
        if isinstance(node.ctx, ast.Load) and self._is_model_tool_name(node.slice) and \
                re.search(r"tool|func|handler|dispatch|registry", ast.unparse(node.value), re.I) and \
                re.search(r"tool_call|function_call|tool_calls|tool_use|\.function\.name", self._scope_source()):
            key_src = ast.unparse(node.slice)
            if not self._guarded_membership(ast.unparse(node.value), key_src) and \
                    not self._chosen_by_the_code(key_src) and \
                    not self._inside_try_catching({"KeyError", "LookupError", "Exception", "BaseException"}):
                self._add("unknown_tool", node, f"{ast.unparse(node)} assumes the model only calls tools that "
                          "exist; a made-up tool name raises KeyError.", severity="medium", confidence="medium")
        self.generic_visit(node)

    @staticmethod
    def _is_model_tool_name(key: ast.AST) -> bool:
        """A key that holds the tool name the model chose (not a literal field like row['name'])."""
        if isinstance(key, ast.Name):
            return key.id in {"name", "tool_name", "function_name", "fn_name", "func_name"}
        if isinstance(key, ast.Attribute):
            return key.attr == "name" and bool(re.search(r"(function|tool|call)", ast.unparse(key.value), re.I))
        if isinstance(key, ast.Subscript) and isinstance(key.slice, ast.Constant) and key.slice.value == "name":
            return bool(re.search(r"call|function|tool|\bc\b", ast.unparse(key.value), re.I))
        return False

    def _scope_source(self) -> str:
        scope = self._scope()
        if scope is None or scope is self.tree:
            return self.source
        return "\n".join(self.lines[scope.lineno - 1:(scope.end_lineno or scope.lineno)])

    def _scope(self) -> ast.AST | None:
        return self.func_stack[-1] if self.func_stack else self.tree

    def _guarded_list(self, owner: str) -> bool:
        """Is `owner` (e.g. response.choices) checked for emptiness anywhere in this function?"""
        scope = self._scope()
        if scope is None:
            return False
        for n in ast.walk(scope):
            tests: list[ast.AST] = []
            if isinstance(n, (ast.If, ast.While, ast.IfExp, ast.Assert)):
                tests.append(n.test)
            elif isinstance(n, ast.BoolOp):
                tests += n.values
            elif isinstance(n, ast.comprehension):
                tests += n.ifs
            for t in tests:
                for sub in ast.walk(t):
                    if ast.unparse(sub) == owner:
                        return True
            if isinstance(n, ast.Call) and _name(n.func) == "len" and n.args and ast.unparse(n.args[0]) == owner:
                return True
        return False

    def _validated(self, obj: str) -> bool:
        """Is `obj` (e.g. response) passed to a validate/check/ensure helper in this function?"""
        scope = self._scope()
        if scope is None:
            return False
        for n in ast.walk(scope):
            if isinstance(n, ast.Call) and re.search(r"valid|check|ensure|assert|verify|raise_for",
                                                     _name(n.func), re.I):
                if any(ast.unparse(a) == obj for a in n.args):
                    return True
        return False

    def _guarded_membership(self, container: str, key: str) -> bool:
        """Is `key in container` / `container.get(...)` used anywhere in this function?"""
        scope = self._scope()
        if scope is None:
            return False
        for n in ast.walk(scope):
            if isinstance(n, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in n.ops):
                if ast.unparse(n.left) == key and any(ast.unparse(c) == container for c in n.comparators):
                    return True
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and \
                    ast.unparse(n.func.value) == container:
                return True
        return False

    def _chosen_by_the_code(self, key: str) -> bool:
        """Is the name a fixed text or loop value of this function, so the model can't make it up?"""
        for n in ast.walk(self._scope() or ast.Module([], [])):
            if isinstance(n, (ast.For, ast.comprehension)) and ast.unparse(n.target) == key and \
                    isinstance(n.iter, (ast.Tuple, ast.List, ast.Set)) and \
                    all(isinstance(x, ast.Constant) for x in n.iter.elts):
                return True
            if isinstance(n, ast.Assign) and any(ast.unparse(t) == key for t in n.targets) and \
                    isinstance(n.value, (ast.Constant, ast.JoinedStr)):
                return True
        return False

    def _check_decorators(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for dec in node.decorator_list:
            call = dec if isinstance(dec, ast.Call) else None
            target = call.func if call else dec
            dotted = _dotted(target)
            if dotted.split(".")[-1] == "retry" and ("tenacity" in self.source or dotted.startswith("tenacity")):
                kw = _kwargs(call) if call else set()
                if "stop" not in kw and not (call and _has_star_kwargs(call)):
                    self._add("bounded_retry", dec, f"@{dotted} on {node.name}() has no stop=, so during an "
                              "outage it retries forever.")
            if dotted.endswith("on_exception") and "backoff" in dotted and call is not None:
                kw = _kwargs(call)
                if not (kw & {"max_tries", "max_time"}) and not _has_star_kwargs(call):
                    self._add("bounded_retry", dec, f"@{dotted} on {node.name}() has no max_tries or "
                              "max_time, so during an outage it retries forever.")

    def _check_retry_config(self, node: ast.Call, name: str, dotted: str) -> None:
        if name not in {"retry_if_exception_type", "on_exception"}:
            return
        args_src = " ".join(ast.unparse(a) for a in node.args)
        if re.search(r"(^|\W)(Exception|BaseException)(\W|$)", args_src):
            self._add("selective_retry", node, f"{ast.unparse(node)} retries every error, including bad "
                      "requests, wrong keys, retired models and too-long prompts that can never succeed.",
                      severity="medium")
        elif "RateLimitError" in args_src and not self.mentions_quota:
            self._add("quota_no_retry", node, f"{ast.unparse(node)} retries RateLimitError, which also "
                      "covers insufficient_quota (no credits): those retries can never succeed.",
                      severity="medium", confidence="medium")


# --------------------------------------------------------------------------- public


def iter_python_files(root: Path, include_tests: bool = False, include_examples: bool = False) -> Iterator[Path]:
    if root.is_file():
        if root.suffix == ".py":
            yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                             and (include_tests or d not in TEST_DIR_NAMES)
                             and (include_examples or d not in SECONDARY_DIRS))
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            if not include_tests and (fn.startswith("test_") or fn.endswith("_test.py") or fn == "conftest.py"):
                continue
            yield Path(dirpath) / fn


def scan_source(source: str, rel: str = "<string>") -> list[Finding]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    sc = _Scanner(rel, source.splitlines(), source)
    sc.tree = tree
    sc.visit(tree)
    seen: set[str] = set()
    unique = []
    for f in sorted(sc.findings, key=lambda f: (f.line, f.rule)):
        if f.id not in seen:
            seen.add(f.id)
            unique.append(f)
    return unique


def scan_path(path: str | os.PathLike[str], include_tests: bool = False,
              include_examples: bool = False) -> list[Finding]:
    root = Path(path)
    base = root if root.is_dir() else root.parent
    findings: list[Finding] = []
    for file in iter_python_files(root, include_tests, include_examples):
        try:
            if file.stat().st_size > MAX_FILE_BYTES:
                continue
            source = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        findings += scan_source(source, file.relative_to(base).as_posix())
    return findings
