"""Test the newest version of 7 agent frameworks and write the public results page's data.

    python case-studies/leaderboard.py                     all of them (30 to 60 minutes)
    python case-studies/leaderboard.py agno pydantic       only these

Every framework gets its own fresh virtual environment, the small app in drivers/frameworks/ and the same 16 failures in mock
mode, so it needs no API key and costs nothing. GitHub runs this every Monday (.github/workflows/leaderboard.yml).

A framework that can't be installed or doesn't start keeps its last real result, with a note that says so. Nothing is estimated.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))

from chaosllm.scenarios import DEFAULT_SET  # noqa: E402

DATA = ROOT / "docs" / "site" / "leaderboard.json"
TIMEOUT = 60
KEEP = 60  # results per framework in the history

# key (the file name of the app) -> what to show and what to install; the first package is the one whose version counts
FRAMEWORKS = {
    "haystack": ("Haystack", "https://github.com/deepset-ai/haystack", ["haystack-ai"]),
    "pydantic": ("Pydantic AI", "https://github.com/pydantic/pydantic-ai", ["pydantic-ai-slim[openai]"]),
    "crewai": ("CrewAI", "https://github.com/crewAIInc/crewAI", ["crewai"]),
    "llamaindex": ("LlamaIndex", "https://github.com/run-llama/llama_index", ["llama-index-core", "llama-index-llms-openai"]),
    "agno": ("Agno", "https://github.com/agno-agi/agno", ["agno", "openai"]),
    "openaiagents": ("OpenAI Agents SDK", "https://github.com/openai/openai-agents-python", ["openai-agents"]),
    "langgraph": ("LangChain create_agent", "https://github.com/langchain-ai/langchain", ["langchain", "langchain-openai"]),
}


class NotTested(Exception):
    """This framework has no new result, and why."""


def _run(cmd: list[str], **k) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **k)


def test_one(key: str, workdir: Path) -> dict:
    """One framework in a fresh environment: {"version", "score", "grade", "results"}."""
    _name, _url, packages = FRAMEWORKS[key]
    env_dir = workdir / key
    venv.create(env_dir, with_pip=True)
    python = str(env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    done = _run([python, "-m", "pip", "install", "-q", "--disable-pip-version-check", str(ROOT), *packages], timeout=1500)
    if done.returncode:
        raise NotTested("the newest version could not be installed: " + done.stderr.strip().splitlines()[-1][:160])
    package = packages[0].split("[")[0]
    version = _run([python, "-c", f"import importlib.metadata as m; print(m.version({package!r}))"]).stdout.strip()
    report, text = workdir / f"{key}.json", workdir / f"{key}.md"
    app = f"case-studies/drivers/frameworks/{key}_app.py"
    clean = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    clean.update(CREWAI_DISABLE_TELEMETRY="true", OTEL_SDK_DISABLED="true", HAYSTACK_TELEMETRY_ENABLED="False",
                 AGNO_TELEMETRY="false", PATH=str(Path(python).parent) + os.pathsep + os.environ["PATH"])
    done = _run([python, "-m", "chaosllm", "run", f"python {app}", "--expect", r"ANSWER: \w", "-s", ",".join(DEFAULT_SET), "-t", str(TIMEOUT),
                 "-o", str(report), "-o", str(text)], cwd=ROOT, env=clean, timeout=3600)
    if not report.exists():
        raise NotTested("ChaosLLM made no report: " + (done.stderr or done.stdout).strip()[-160:])
    d = json.loads(report.read_text(encoding="utf-8"))
    if d["aborted"] or not d["results"]:
        raise NotTested("the test app does not work with this version: " + _reason(d))
    return {"version": version, "score": round(d["score"], 1), "grade": d["grade"], "markdown": text.read_text(encoding="utf-8"),
            "results": [{"name": r["name"], "title": r["title"], "verdict": r["verdict"], "passed": r["passed"],
                         "points": r["points"], "seconds": round(r["seconds"], 1)} for r in d["results"]]}


def _reason(d: dict) -> str:
    lines = [x for x in ((d.get("baseline") or {}).get("stderr_tail") or "").strip().splitlines() if x.strip()]
    return (lines[-1] if lines else d["aborted"])[:160]


def merge(old: dict, key: str, new: dict | None, problem: str, today: str) -> dict:
    """The entry of one framework after a test. Without a new result the last real one stays, with the reason."""
    name, url, _ = FRAMEWORKS[key]
    entry = {**old, "key": key, "name": name, "url": url}
    if new is None:
        entry["problem"] = f"{today}: {problem}"
        return entry
    entry.pop("problem", None)
    point = {"date": today, "version": new["version"], "score": new["score"]}
    history = [h for h in old.get("history", []) if h["date"] != today]
    # a week with the same version and the same score adds nothing: keep the first and the last day of a flat line
    if len(history) >= 2 and all((h["version"], h["score"]) == (point["version"], point["score"]) for h in history[-2:]):
        history.pop()
    return {**entry, "date": today, "version": new["version"], "score": new["score"], "grade": new["grade"],
            "results": new["results"], "history": [*history, point][-KEEP:]}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("frameworks", nargs="*", help=f"some of: {', '.join(FRAMEWORKS)}")
    p.add_argument("--data", type=Path, default=DATA)
    a = p.parse_args()
    if unknown := set(a.frameworks) - set(FRAMEWORKS):
        p.error(f"unknown: {', '.join(sorted(unknown))}")
    data = json.loads(a.data.read_text(encoding="utf-8")) if a.data.exists() else {"frameworks": []}
    rows = {f["key"]: f for f in data["frameworks"]}
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    workdir = Path(tempfile.mkdtemp(prefix="chaosllm-board-"))
    tested = 0
    try:
        for key in a.frameworks or FRAMEWORKS:
            print(f"{FRAMEWORKS[key][0]} ...", flush=True)
            new, problem = None, ""
            try:
                new = test_one(key, workdir)
            except (NotTested, subprocess.TimeoutExpired) as e:
                problem = str(e) if isinstance(e, NotTested) else "the test took too long"
            rows[key] = merge(rows.get(key, {}), key, new, problem, today)
            shutil.rmtree(workdir / key, ignore_errors=True)  # these environments are big
            if new:
                tested += 1
                (HERE / "frameworks" / f"{key}.md").write_text(new["markdown"], encoding="utf-8", newline="\n")
            print(f"   {new['version']}  {new['score']} ({new['grade']})" if new else f"   not tested: {problem}", flush=True)
            found = [r for r in rows.values() if r.get("results")]
            out = {"python": ".".join(map(str, sys.version_info[:2])), "timeout": TIMEOUT, "chaosllm": _own_version(),
                   "frameworks": sorted(found, key=lambda r: (-r["score"], r["name"].lower()))}
            a.data.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return 0 if tested else 1


def _own_version() -> str:
    text = (ROOT / "src" / "chaosllm" / "_version.py").read_text(encoding="utf-8")
    return text.split('"')[1]


if __name__ == "__main__":
    sys.exit(main())
