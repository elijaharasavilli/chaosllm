# ChaosLLM 0.3.0: install and release (about 25 minutes)

Run these in PowerShell, one at a time. Send a photo if anything is red.

## 1. Put the files in

```powershell
cd C:\Projects\chaosllm
git status                     # must say "nothing to commit, working tree clean"
git pull
git log -1 --oneline           # must say 737fa0f (if not, stop and send a photo)
Expand-Archive "$HOME\Downloads\ChaosLLM-v0.3.0.zip" -DestinationPath "$HOME\Desktop\ch03" -Force
Copy-Item "$HOME\Desktop\ch03\chaosllm\*" . -Recurse -Force
git status --short             # changed and new files only, nothing outside the project
```

## 2. Test

```powershell
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q 2>&1 | Select-Object -Last 1     # 165 passed, 1 skipped (or 166 passed)
.venv\Scripts\python -m ruff check .                                 # All checks passed!
.venv\Scripts\python -m chaosllm --version                           # chaosllm 0.3.0
.venv\Scripts\python -m chaosllm scan examples --include-examples    # 10 findings in the tutorial agents
```

If your venv folder has another name, use that instead of `.venv`.

## 3. Try the new commands (2 minutes)

```powershell
.venv\Scripts\python -m chaosllm run "python examples/tutorial_agent.py" -s quick -t 20 -o report.json
.venv\Scripts\python -m chaosllm fix examples --include-examples -r report.json --app "python examples/tutorial_agent.py" --html FIXES.html
start FIXES.html
.venv\Scripts\python -m chaosllm verify --before report.json --app "python examples/robust_agent.py" -t 60
.venv\Scripts\python -m chaosllm cost report.json
Remove-Item report.json, FIX-PROMPTS.md, FIXES.html
```

Optional, with your free Gemini key (about 5 minutes, uses a few dozen requests):

```powershell
$env:GEMINI_API_KEY = "paste-your-key-here"
.venv\Scripts\python -m chaosllm bench -o bench.md
```

Send me the score table from bench.md: it goes into the README and the LinkedIn post.

## 4. Push

```powershell
git add .
git status --short             # no report.json, no .env, no bench.md
git commit -m "ChaosLLM 0.3.0: scan, fix, verify, cost, agent, bench"
git push
```

Wait for the GitHub Actions tick to go green.

## 5. Release (same as 0.2)

```powershell
Remove-Item dist -Recurse -ErrorAction SilentlyContinue
.venv\Scripts\python -m build
.venv\Scripts\python -m twine check dist/*
$env:TWINE_USERNAME = "__token__"
$env:TWINE_PASSWORD = "paste-a-new-pypi-token-here"
.venv\Scripts\python -m twine upload dist/*
git tag v0.3.0
git tag -f v0
git push origin v0.3.0
git push origin v0 --force
cd npm
npm publish
cd ..
```

Then make the GitHub release for v0.3.0 and paste the 0.3.0 part of CHANGELOG.md.
Delete the PyPI token on pypi.org afterwards, like last time.
