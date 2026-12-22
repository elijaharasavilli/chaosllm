"""v0.1.1: commands run without a shell by default, and the proxy handler is a plain class."""
import os
import re
import sys
from pathlib import Path

import httpx
import pytest

import chaosllm
from chaosllm import run_command
from chaosllm.cli import main
from chaosllm.proxy import ChaosProxy, _Handler, _make_handler
from chaosllm.runner import run_process, split_command

PY = f'"{sys.executable}"'
ENV = dict(os.environ)
posix_only = pytest.mark.skipif(os.name == "nt", reason="cmd.exe quoting differs; the no-shell path is what matters on Windows")


def test_split_simple_and_quoted():
    assert split_command('python app.py --name "two words"')[1:] == ["app.py", "--name", "two words"]


def test_split_keeps_quoted_python_path():
    parts = split_command(f'{PY} -c "print(1)"')
    assert parts[0] == sys.executable and parts[1:] == ["-c", "print(1)"]


@pytest.mark.parametrize("cmd", ["python a.py | tee out.txt", "python a.py && echo ok", "python a.py > out.txt"])
def test_shell_features_need_the_shell_flag(cmd):
    with pytest.raises(ValueError, match="--shell"):
        split_command(cmd)


def test_empty_command():
    with pytest.raises(ValueError, match="empty"):
        split_command("   ")


def test_no_shell_means_no_expansion():
    # Without a shell, $HOME / %PATH% style text reaches the app untouched.
    out = run_process(f'{PY} -c "import sys; print(sys.argv[1])" "$HOME;%PATH%"', ENV, timeout=20)
    assert out.success and out.stdout.strip() == "$HOME;%PATH%"


@posix_only
def test_shell_flag_runs_through_the_shell():
    out = run_process(f'{PY} -c "print(1)" && {PY} -c "print(2)"', ENV, timeout=20, shell=True)  # noqa: S604 - this test checks the --shell option
    assert out.success and out.stdout.split() == ["1", "2"]


def test_run_command_rejects_shell_syntax_before_any_run():
    with pytest.raises(ValueError, match="--shell"):
        run_command("python app.py | cat", ["hang"])


def test_cli_shell_syntax_is_a_clear_error(capsys):
    code = main(["run", "python app.py && echo hi", "-s", "hang"])
    assert code == 2 and "--shell" in capsys.readouterr().err


@posix_only
def test_cli_shell_flag_runs(example, tmp_path):
    cmd = f'{example("robust_agent.py")} && {PY} -c "print(0)"'
    code = main(["run", cmd, "--shell", "-s", "rate_limit_burst", "-t", "20", "--retry-after", "0.2",
                 "--expect", r"ANSWER: \w", "--fail-under", "100"])
    assert code == 0


def test_handler_class_is_bound_per_proxy():
    a, b = ChaosProxy([]), ChaosProxy([])
    ha, hb = _make_handler(a), _make_handler(b)
    assert issubclass(ha, _Handler) and ha.proxy is a and hb.proxy is b and _Handler is not ha


def test_bad_json_body_still_answers_400():
    with ChaosProxy([]) as p:
        r = httpx.post(p.url + "/chat/completions", content=b"[1, 2]", headers={"Content-Type": "application/json"})
        assert r.status_code == 400 and "JSON object" in r.text
        assert p.stats().requests == 0


def test_server_header_and_version_match_pyproject():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert chaosllm.__version__ == re.search(r'^version = "([^"]+)"', text, re.M).group(1)
    with ChaosProxy([]) as p:
        r = httpx.get(p.url.rsplit("/v1", 1)[0] + "/health")
        assert r.headers["server"].startswith(f"ChaosLLM/{chaosllm.__version__}")


def test_run_command_takes_a_config_or_keywords():
    from chaosllm.runner import RunConfig

    with pytest.raises(ValueError, match="--shell"):  # same check, settings passed as one object
        run_command("python app.py | cat", ["hang"], RunConfig(timeout=5))
    with pytest.raises(TypeError):  # a misspelt setting is an error, not silently ignored
        run_command("python app.py", ["hang"], timeot=5)
