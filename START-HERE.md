# START HERE: ChaosLLM on your laptop, GitHub and PyPI

## 1. Install and try it (5 min)

Unzip to `C:\Projects\chaosllm`, then in **PowerShell**:

```powershell
cd C:\Projects\chaosllm
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
chaosllm list
```

Score the two example agents. No API key is needed; it uses the built-in fake LLM.

```powershell
chaosllm run "python examples/tutorial_agent.py" --expect "ANSWER: \w" -t 15 -o tutorial.html
chaosllm run "python examples/robust_agent.py" --expect "ANSWER: \w" -o robust.html
start tutorial.html
```

The tutorial agent gets an **F** (about 33/100) and the robust agent gets an **A** (100/100).
Open both HTML reports in your browser.

Run the tests (about 1 minute):

```powershell
pytest
ruff check .
```

## 2. Push to GitHub (3 min)

Create a new **public** repo `chaosllm` on github.com (no README), then:

```powershell
git init
git add .
git status
```

Check that `.venv` and `*.html` reports are not listed.

```powershell
git commit -m "ChaosLLM v0.1: chaos testing for LLM apps and AI agents"
git branch -M main
git remote add origin https://github.com/elijaharasavilli/chaosllm.git
git push -u origin main
```

CI runs on Linux and Windows with Python 3.10 and 3.12. It runs the tests, then chaos-tests the robust example
agent and fails if it scores below 100.

## 3. Publish to PyPI so anyone can `pip install chaosllm` (optional, 10 min, free)

1. Create an account on **pypi.org** and turn on 2FA (required).
2. Account settings → **API tokens** → Add token (scope: entire account for the first upload). Copy it.
   ⚠️ Don't share it.
3. Build and upload:
   ```powershell
   pip install build twine
   python -m build
   python -m twine upload dist/*
   ```
   Username: `__token__`. Password: paste the token.
4. Check https://pypi.org/project/chaosllm/. Now `pip install chaosllm` works everywhere.

For a new version later: bump `version` in `pyproject.toml` and in `src/chaosllm/__init__.py`, then build and upload
again.

## 4. Use it on your own projects

Your AID project uses its own variable for the base URL, so pass it with `--env`:

```powershell
chaosllm serve --scenario rate_limit_burst --port 8900
# in another window: set AID_BASE_URL=http://127.0.0.1:8900/v1 and start AID, then ask a question
```

Watch the requests stream into the first window. This is a nice 30-second demo for interviews.
