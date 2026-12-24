"""ResilienceBench: small projects with one planted resilience bug each, and a hidden check per case.

For every case: 1) does `scan` find the bug (detection), 2) does the fixer produce a fix its own loop
verifies, 3) does that patch pass the HIDDEN check, which the fixer never sees (real correctness). Run it
with different models to compare them on the same bugs:

    chaosllm bench --provider gemini -o bench.md

A case where the model never answered (network down, busy, daily quota gone) is SKIPPED, not failed: it is
retried once after a pause, left out of the score, and `--resume bench.json` runs only those cases later.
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
from .llm import ModelUnreachable, QuotaUsedUp
from .patcher import Complete, fix_finding
from .verify import run_tests

# 2: selective_retry shows where the SDK's error classes live (v1 hid them, so every model guessed wrong).
BENCH_VERSION = 2
TEST_TIMEOUT = 120.0  # a planted endless retry must not hang a test for 30 minutes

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


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class InternalServerError(Exception):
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
       "import fakesdk  # the AI SDK this project uses: its error classes live here\n"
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
    skipped: str = ""  # "" = the model had its turn; else why not: unreachable, quota, needs <module>


@dataclass
class BenchReport:
    model: str
    results: list[CaseResult]
    tokens_in: int = 0
    tokens_out: int = 0

    def summary(self) -> dict:
        n = len(self.results)
        ran = [r for r in self.results if not r.skipped]
        return {"model": self.model, "bench_version": BENCH_VERSION, "cases": n, "answered": len(ran),
                "skipped": n - len(ran),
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


def run_case(case: Case, complete: Complete, max_attempts: int = 3,
             test_timeout: float = TEST_TIMEOUT) -> CaseResult:
    work = Path(tempfile.mkdtemp(prefix=f"chaosllm-bench-{case.name}-"))
    started = time.monotonic()
    py = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'
    model_error: list[Exception] = []

    def ask(messages):  # remember WHY the model failed: a skip is not a wrong fix
        try:
            return complete(messages)
        except Exception as e:
            model_error.append(e)
            raise

    res = CaseResult(case.name, case.rule, detected=False)
    try:
        proj = make_project(case, work / "proj")
        found = [f for f in scan_path(proj) if f.rule == case.rule]
        res.detected = bool(found)
        if not found:
            res.note = "scan did not find the bug"
            return res
        fix = fix_finding(proj, found[0], ask, test_command=py, max_attempts=max_attempts,
                          test_timeout=test_timeout)
        res.attempts = len(fix.attempts)
        res.rejected = sum(1 for a in fix.attempts if not a.ok)
        res.verified = fix.ok
        if not fix.ok:
            err = model_error[-1] if model_error else None
            if isinstance(err, QuotaUsedUp):
                res.skipped, res.note = "quota", "skipped: the model's quota is used up"
            elif isinstance(err, ModelUnreachable):
                res.skipped, res.note = "unreachable", "skipped: " + str(err)[:150]
            else:
                res.note = fix.reason.splitlines()[0][:160] if fix.reason else (
                    fix.attempts[-1].reason.splitlines()[0][:160] if fix.attempts else "no fix")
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
        if not hidden.passed:
            tail = hidden.tail.strip().splitlines()
            res.note = "hidden check failed: " + (tail[-1][:160] if tail else "no output")
        return res
    finally:
        res.seconds = round(time.monotonic() - started, 1)
        shutil.rmtree(work, ignore_errors=True)


def run_bench(complete: Complete, model: str = "?", names: list[str] | None = None, max_attempts: int = 3,
              usage: dict | None = None, on_case: Callable[[CaseResult], None] | None = None,
              done: list[CaseResult] | None = None, retry_rounds: int = 1, retry_wait: float = 60.0,
              on_retry: Callable[[int, float], None] | None = None, sleep: Callable[[float], None] = time.sleep,
              runner: Callable[..., CaseResult] = run_case) -> BenchReport:
    """Run the cases. `done` = results of an earlier run (--resume): cases the model answered are kept.

    A case where the model never answered is retried `retry_rounds` times after `retry_wait` seconds.
    When the quota is used up, the remaining cases are skipped at once (every call would fail)."""
    picked = [c for c in CASES if not names or c.name in names]
    kept = {r.name: r for r in (done or []) if not r.skipped}
    results: dict[str, CaseResult] = {}
    quota_gone = False

    def one(c: Case) -> CaseResult:
        nonlocal quota_gone
        missing = [m for m in c.needs if not _importable(m)]
        if missing:
            r = CaseResult(c.name, c.rule, detected=False, skipped="needs " + " ".join(missing),
                           note=f"skipped: pip install {' '.join(missing)}")
        elif quota_gone:
            r = CaseResult(c.name, c.rule, detected=False, skipped="quota",
                           note="skipped: the model's quota is used up")
        else:
            r = runner(c, complete, max_attempts)
            quota_gone = quota_gone or r.skipped == "quota"
        if on_case:
            on_case(r)
        return r

    for c in picked:
        results[c.name] = kept[c.name] if c.name in kept else one(c)
    for _ in range(retry_rounds):
        again = [c for c in picked if results[c.name].skipped == "unreachable"]
        if not again or quota_gone:
            break
        if on_retry:
            on_retry(len(again), retry_wait)
        sleep(retry_wait)
        for c in again:
            results[c.name] = one(c)
    u = usage or {}
    return BenchReport(model, [results[c.name] for c in picked],
                       int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)))


def to_markdown(rep: BenchReport) -> str:
    s = rep.summary()
    if s["skipped"]:
        why = sorted({r.skipped.split()[0] for r in rep.results if r.skipped})
        head = (f"**{s['correct']}/{s['answered']} correct** of the cases the model answered "
                f"({s['skipped']} skipped: {', '.join(why)}; not counted)")
    else:
        head = f"**{s['correct']}/{s['cases']} correct** (pass the hidden check)"
    lines = [
        f"## ResilienceBench v{BENCH_VERSION}: {rep.model}",
        "",
        f"{head} · {s['verified']} verified by the fixer's own loop · {s['wrong_but_verified']} verified but "
        f"wrong · {s['detected']}/{s['cases']} found by scan · {s['rejected_attempts']} bad attempts thrown "
        f"away · {s['seconds']} s · {s['tokens_in']:,} tokens in / {s['tokens_out']:,} out",
        "",
        "| Case | Rule | Found | Verified | Correct | Attempts | Note |",
        "|---|---|:-:|:-:|:-:|--:|---|",
    ]
    yes = {True: "✅", False: "❌"}
    for r in rep.results:
        if r.skipped:
            lines.append(f"| {r.name} | {r.rule} | {yes[r.detected] if r.detected else '·'} | ⏭ | ⏭ | "
                         f"{r.attempts} | {r.note} |")
        else:
            lines.append(f"| {r.name} | {r.rule} | {yes[r.detected]} | {yes[r.verified]} | {yes[r.correct]} | "
                         f"{r.attempts} | {r.note} |")
    return "\n".join(lines) + "\n"


def to_json(rep: BenchReport) -> str:
    return json.dumps({"summary": rep.summary(), "results": [asdict(r) for r in rep.results]}, indent=2)


def from_json(text: str) -> tuple[str, int, list[CaseResult]]:
    """(model, bench version, results) of a saved run, for --resume."""
    data = json.loads(text)
    s = data.get("summary") or {}
    known = set(CaseResult.__dataclass_fields__)
    results = [CaseResult(**{k: v for k, v in r.items() if k in known}) for r in data.get("results") or []]
    return str(s.get("model", "?")), int(s.get("bench_version", 1)), results
