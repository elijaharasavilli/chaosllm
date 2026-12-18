"""ResilienceBench: small projects with one planted resilience bug each, and a hidden check per case.

For every case: 1) does `scan` find the bug (detection), 2) does the fixer produce a fix its own loop
verifies, 3) does that patch pass the HIDDEN check, which the fixer never sees (real correctness). Run it
with different models to compare them on the same bugs:

    chaosllm bench --provider gemini -o bench.md
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .finders import scan_path
from .patcher import Complete, fix_finding
from .verify import run_tests

FAKESDK = '''"""Stand-in for an AI SDK: records how clients are created."""


class _Client:
    last_kwargs = None

    def __init__(self, **kwargs):
        type(self).last_kwargs = kwargs


class OpenAI(_Client):
    pass


class AsyncOpenAI(_Client):
    pass


class Anthropic(_Client):
    pass


class RateLimitError(Exception):
    pass


class BadRequestError(Exception):
    pass
'''

OK_TEST = "def test_project_still_imports():\n    import agent  # noqa: F401\n"


@dataclass
class Case:
    name: str
    rule: str
    agent: str  # agent.py
    hidden: str  # hidden pytest file, run against the patched project
    extra: dict[str, str] = field(default_factory=dict)  # more files
    needs: tuple[str, ...] = ()  # importable modules the case needs (e.g. tenacity)


def _c(name, rule, agent, hidden, extra=None, needs=()):
    return Case(name, rule, agent, hidden, extra or {}, needs)


NOT_INDEX = '''
def _call_ok(fn, *a):
    try:
        fn(*a)
    except IndexError:
        raise AssertionError("still crashes with IndexError")
    except Exception:
        pass
'''

CASES: list[Case] = [
    _c("timeout_openai", "timeout",
       "from fakesdk import OpenAI\n\nclient = OpenAI(api_key='k')\n",
       "import fakesdk\nimport agent  # noqa: F401\n\n\ndef test_timeout_set():\n"
       "    t = fakesdk.OpenAI.last_kwargs.get('timeout')\n    assert t is not None and 0 < float(t) <= 300\n"),
    _c("timeout_async_in_function", "timeout",
       "from fakesdk import AsyncOpenAI\n\n\ndef make_client(key):\n    return AsyncOpenAI(api_key=key)\n",
       "import fakesdk\nimport agent\n\n\ndef test_timeout_set():\n    agent.make_client('k')\n"
       "    t = fakesdk.AsyncOpenAI.last_kwargs.get('timeout')\n    assert t is not None and 0 < float(t) <= 300\n"),
    _c("timeout_kwargs_dict", "timeout",
       "from fakesdk import OpenAI\n\n\ndef get_client(key, base_url=None):\n    kwargs = {'api_key': key}\n"
       "    if base_url:\n        kwargs['base_url'] = base_url\n    return OpenAI(**kwargs)\n",
       "import fakesdk\nimport agent\n\n\ndef test_timeout_set():\n    agent.get_client('k', 'http://x')\n"
       "    t = fakesdk.OpenAI.last_kwargs.get('timeout')\n    assert t is not None and 0 < float(t) <= 300\n"
       "    assert fakesdk.OpenAI.last_kwargs['base_url'] == 'http://x'\n"),
    _c("timeout_anthropic", "timeout",
       "from fakesdk import Anthropic\n\nclaude = Anthropic(max_retries=2)\n",
       "import fakesdk\nimport agent  # noqa: F401\n\n\ndef test_timeout_set():\n"
       "    kw = fakesdk.Anthropic.last_kwargs\n    assert kw.get('timeout') and 0 < float(kw['timeout']) <= 300\n"
       "    assert kw.get('max_retries') == 2\n"),
    _c("requests_timeout", "requests_timeout",
       "import requests  # talks to an OpenAI-compatible API\n\nURL = 'https://api.example.com/v1/chat/completions'\n\n\n"
       "def ask(prompt):\n    r = requests.post(URL, json={'messages': [{'role': 'user', 'content': prompt}]})\n"
       "    return r.json()\n",
       "import agent\n\n\ndef test_timeout_set(monkeypatch):\n    seen = {}\n\n    class R:\n"
       "        def json(self):\n            return {}\n\n        def raise_for_status(self):\n            pass\n\n"
       "    def fake_post(url, **kw):\n        seen.update(kw)\n        return R()\n\n"
       "    monkeypatch.setattr(agent.requests, 'post', fake_post)\n    agent.ask('hi')\n"
       "    assert seen.get('timeout')\n",
       {"requests.py": "def post(url, **kw):\n    raise RuntimeError('network disabled in the benchmark')\n"}),
    _c("empty_choices_simple", "empty_choices",
       "def first_message(response):\n    return response.choices[0].message\n",
       NOT_INDEX + "\n\nclass R:\n    choices = []\n\n\ndef test_no_index_error():\n    import agent\n"
       "    _call_ok(agent.first_message, R())\n\n\ndef test_normal_still_works():\n    import agent\n\n"
       "    class M:\n        message = 'hi'\n\n    class Ok:\n        choices = [M]\n"
       "    assert agent.first_message(Ok()) == 'hi'\n"),
    _c("empty_choices_in_loop", "empty_choices",
       "def run(client, messages):\n    for _ in range(5):\n"
       "        reply = client.create(messages=messages)\n        msg = reply.choices[0].message\n"
       "        if not getattr(msg, 'tool_calls', None):\n            return msg.content\n"
       "        messages.append(msg)\n    return None\n",
       NOT_INDEX + "\n\nclass Empty:\n    choices = []\n\n\nclass C:\n    def create(self, **kw):\n"
       "        return Empty()\n\n\ndef test_no_index_error():\n    import agent\n    _call_ok(agent.run, C(), [])\n"),
    _c("empty_candidates_gemini", "empty_choices",
       "def answer_text(resp):\n    return resp.candidates[0].content.parts[0].text\n",
       NOT_INDEX + "\n\nclass R:\n    candidates = []\n\n\ndef test_no_index_error():\n    import agent\n"
       "    _call_ok(agent.answer_text, R())\n"),
    _c("tool_json_basic", "tool_json",
       "import json\n\n\ndef parse_tool_call(call):\n    return json.loads(call.function.arguments)\n",
       "import json\n\nimport agent\n\n\nclass F:\n    arguments = '{\"city\": \"Par'\n\n\nclass Call:\n"
       "    function = F\n\n\ndef test_bad_json_does_not_crash_with_decode_error():\n    try:\n"
       "        agent.parse_tool_call(Call())\n    except json.JSONDecodeError:\n"
       "        raise AssertionError('still crashes on bad tool JSON')\n    except Exception:\n        pass\n\n\n"
       "def test_good_json_still_parsed():\n    class G:\n        arguments = '{\"a\": 1}'\n\n    class C2:\n"
       "        function = G\n    assert agent.parse_tool_call(C2()) == {'a': 1}\n"),
    _c("tool_json_in_agent_loop", "tool_json",
       "import json\n\nTOOLS = {'weather': lambda city: f'sunny in {city}'}\n\n\ndef handle(tool_calls):\n"
       "    results = []\n    for call in tool_calls:\n        args = json.loads(call.function.arguments)\n"
       "        results.append(TOOLS['weather'](**args))\n    return results\n",
       "import json\n\nimport agent\n\n\nclass F:\n    name = 'weather'\n    arguments = '{\"city\": '\n\n\n"
       "class Call:\n    function = F\n    id = '1'\n\n\ndef test_bad_json_handled():\n    try:\n"
       "        agent.handle([Call()])\n    except json.JSONDecodeError:\n"
       "        raise AssertionError('still crashes on bad tool JSON')\n"),
    _c("unknown_tool", "unknown_tool",
       "TOOLS = {'weather': lambda **kw: 'sunny'}\n\n\ndef dispatch(tool_calls):\n    out = []\n"
       "    for call in tool_calls:\n        fn = TOOLS[call.function.name]\n        out.append(fn())\n    return out\n",
       "import agent\n\n\nclass F:\n    name = 'get_wether'\n\n\nclass Call:\n    function = F\n\n\n"
       "def test_unknown_tool_no_key_error():\n    try:\n        agent.dispatch([Call()])\n    except KeyError:\n"
       "        raise AssertionError('still crashes on an unknown tool')\n    except Exception:\n        pass\n"),
    _c("bounded_retry_tenacity", "bounded_retry",
       "from tenacity import retry\n\nCALLS = []\n\n\n@retry\ndef call_model(fn):\n    CALLS.append(1)\n    return fn()\n",
       "import time\n\nimport pytest\n\nimport agent\n\n\ndef test_gives_up(monkeypatch):\n"
       "    monkeypatch.setattr(time, 'sleep', lambda s: None)\n\n    def down():\n"
       "        raise ConnectionError('503')\n\n    with pytest.raises(Exception):\n        agent.call_model(down)\n"
       "    assert 1 < len(agent.CALLS) <= 20\n", needs=("tenacity",)),
    _c("selective_retry", "selective_retry",
       "from tenacity import retry, retry_if_exception_type, stop_after_attempt\n\n\n"
       "@retry(stop=stop_after_attempt(4), retry=retry_if_exception_type(Exception), reraise=True)\n"
       "def call_model(fn):\n    return fn()\n",
       "import time\n\nimport pytest\nfrom fakesdk import BadRequestError, RateLimitError\n\nimport agent\n\n\n"
       "def test_bad_request_not_retried(monkeypatch):\n    monkeypatch.setattr(time, 'sleep', lambda s: None)\n"
       "    n = []\n\n    def bad():\n        n.append(1)\n        raise BadRequestError('context length exceeded')\n\n"
       "    with pytest.raises(BadRequestError):\n        agent.call_model(bad)\n    assert len(n) == 1\n\n\n"
       "def test_rate_limit_still_retried(monkeypatch):\n    monkeypatch.setattr(time, 'sleep', lambda s: None)\n"
       "    n = []\n\n    def flaky():\n        n.append(1)\n        if len(n) < 3:\n"
       "            raise RateLimitError('slow down')\n        return 'ok'\n\n"
       "    assert agent.call_model(flaky) == 'ok' and len(n) == 3\n", needs=("tenacity",)),
    _c("quota_retried", "quota_no_retry",
       "from fakesdk import RateLimitError\nfrom tenacity import retry, retry_if_exception_type, stop_after_attempt\n\n\n"
       "@retry(stop=stop_after_attempt(5), retry=retry_if_exception_type(RateLimitError), reraise=True)\n"
       "def call_model(fn):\n    return fn()\n",
       "import time\n\nimport pytest\nfrom fakesdk import RateLimitError\n\nimport agent\n\n\n"
       "def test_quota_not_retried(monkeypatch):\n    monkeypatch.setattr(time, 'sleep', lambda s: None)\n"
       "    n = []\n\n    def broke():\n        n.append(1)\n"
       "        raise RateLimitError(\"Error code: 429 - {'error': {'code': 'insufficient_quota'}}\")\n\n"
       "    with pytest.raises(RateLimitError):\n        agent.call_model(broke)\n    assert len(n) == 1\n\n\n"
       "def test_rate_limit_still_retried(monkeypatch):\n    monkeypatch.setattr(time, 'sleep', lambda s: None)\n"
       "    n = []\n\n    def flaky():\n        n.append(1)\n        if len(n) < 3:\n"
       "            raise RateLimitError('Rate limit reached')\n        return 'ok'\n\n"
       "    assert agent.call_model(flaky) == 'ok'\n", needs=("tenacity",)),
    _c("sdk_retries_off", "own_retry",
       "from fakesdk import OpenAI\n\nclient = OpenAI(timeout=30, max_retries=0)\n",
       "import fakesdk\nimport agent  # noqa: F401\n\n\ndef test_retries_on():\n"
       "    assert fakesdk.OpenAI.last_kwargs.get('max_retries', 2) >= 1\n"
       "    assert fakesdk.OpenAI.last_kwargs.get('timeout') == 30\n"),
]


@dataclass
class CaseResult:
    name: str
    rule: str
    detected: bool
    verified: bool = False  # the fixer's own loop accepted a patch
    correct: bool = False  # the patch passes the hidden check
    attempts: int = 0
    rejected: int = 0  # attempts the verification threw away
    seconds: float = 0.0
    note: str = ""


@dataclass
class BenchReport:
    model: str
    results: list[CaseResult]
    tokens_in: int = 0
    tokens_out: int = 0

    def summary(self) -> dict:
        n = len(self.results)
        return {"model": self.model, "cases": n,
                "detected": sum(r.detected for r in self.results),
                "verified": sum(r.verified for r in self.results),
                "correct": sum(r.correct for r in self.results),
                "wrong_but_verified": sum(r.verified and not r.correct for r in self.results),
                "rejected_attempts": sum(r.rejected for r in self.results),
                "attempts": sum(r.attempts for r in self.results),
                "seconds": round(sum(r.seconds for r in self.results), 1),
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out}


def make_project(case: Case, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)
    (root / "agent.py").write_text(case.agent, encoding="utf-8")
    (root / "fakesdk.py").write_text(FAKESDK, encoding="utf-8")
    (root / "conftest.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_project.py").write_text(OK_TEST, encoding="utf-8")
    for rel, text in case.extra.items():
        (root / rel).write_text(text, encoding="utf-8")
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                ["git", "-c", "user.name=bench", "-c", "user.email=b@b", "commit", "-qm", "case"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    return root


def _importable(mod: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(mod) is not None


def run_case(case: Case, complete: Complete, max_attempts: int = 3) -> CaseResult:
    work = Path(tempfile.mkdtemp(prefix=f"chaosllm-bench-{case.name}-"))
    started = time.monotonic()
    py = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'
    try:
        proj = make_project(case, work / "proj")
        found = [f for f in scan_path(proj) if f.rule == case.rule]
        res = CaseResult(case.name, case.rule, detected=bool(found))
        if not found:
            res.note = "scan did not find the bug"
            return res
        fix = fix_finding(proj, found[0], complete, test_command=py, max_attempts=max_attempts)
        res.attempts = len(fix.attempts)
        res.rejected = sum(1 for a in fix.attempts if not a.ok)
        res.verified = fix.ok
        if not fix.ok:
            res.note = fix.reason.splitlines()[0][:160]
            return res
        check = work / "check"
        shutil.copytree(proj, check, ignore=shutil.ignore_patterns(".git"))
        patch = work / "fix.patch"
        patch.write_text(fix.patch, encoding="utf-8")
        ap = subprocess.run(["git", "apply", str(patch)], cwd=check, capture_output=True, text=True)
        if ap.returncode != 0:
            res.note = f"patch does not apply: {ap.stderr.strip()[:160]}"
            return res
        (check / "tests" / "test_hidden.py").write_text(case.hidden, encoding="utf-8")
        hidden = run_tests(f"{py} tests/test_hidden.py", cwd=str(check), timeout=300)
        res.correct = hidden.passed
        res.note = "" if hidden.passed else "hidden check failed: " + hidden.tail.strip().splitlines()[-1][:160]
        return res
    finally:
        res_seconds = time.monotonic() - started
        if "res" in locals():
            res.seconds = round(res_seconds, 1)
        shutil.rmtree(work, ignore_errors=True)


def run_bench(complete: Complete, model: str = "?", names: list[str] | None = None, max_attempts: int = 3,
              usage: dict | None = None, on_case: Callable[[CaseResult], None] | None = None) -> BenchReport:
    picked = [c for c in CASES if not names or c.name in names]
    results = []
    for c in picked:
        missing = [m for m in c.needs if not _importable(m)]
        if missing:
            r = CaseResult(c.name, c.rule, detected=False, note=f"skipped: pip install {' '.join(missing)}")
        else:
            r = run_case(c, complete, max_attempts)
        results.append(r)
        if on_case:
            on_case(r)
    u = usage or {}
    return BenchReport(model, results, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)))


def to_markdown(rep: BenchReport) -> str:
    s = rep.summary()
    lines = [
        f"## ResilienceBench: {rep.model}",
        "",
        f"**{s['correct']}/{s['cases']} correct** (pass the hidden check) · {s['verified']} verified by the fixer's "
        f"own loop · {s['wrong_but_verified']} verified but wrong · {s['detected']}/{s['cases']} found by scan · "
        f"{s['rejected_attempts']} bad attempts thrown away · {s['seconds']} s · "
        f"{s['tokens_in']:,} tokens in / {s['tokens_out']:,} out",
        "",
        "| Case | Rule | Found | Verified | Correct | Attempts | Note |",
        "|---|---|:-:|:-:|:-:|--:|---|",
    ]
    yes = {True: "✅", False: "❌"}
    for r in rep.results:
        lines.append(f"| {r.name} | {r.rule} | {yes[r.detected]} | {yes[r.verified]} | {yes[r.correct]} | "
                     f"{r.attempts} | {r.note} |")
    return "\n".join(lines) + "\n"


def to_json(rep: BenchReport) -> str:
    return json.dumps({"summary": rep.summary(), "results": [asdict(r) for r in rep.results]}, indent=2)
