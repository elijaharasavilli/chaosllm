"""`chaosllm init`: write chaosllm.yaml and a GitHub workflow that checks it on every push."""

from __future__ import annotations

import os

from .contract import DEFAULT_FILE, template

WORKFLOW = """name: ChaosLLM
on:
  push:
  pull_request:

permissions:
  contents: read
  pull-requests: write  # lets ChaosLLM post the score on pull requests

jobs:
  chaos:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # Install your own app's dependencies here, for example:
      # - run: pip install -r requirements.txt
      - uses: elijaharasavilli/chaosllm@v0
        with:
          config: chaosllm.yaml
"""


def init(command: str, fail_under: float, expect: str, directory: str = ".", force: bool = False) -> list[str]:
    """Create chaosllm.yaml and .github/workflows/chaosllm.yml. Returns the files written."""
    if "\n" in command or "\n" in expect:
        raise ValueError("command and --expect must be one line; edit chaosllm.yaml by hand afterwards")
    files = {os.path.join(directory, DEFAULT_FILE): template(command, expect, fail_under),
             os.path.join(directory, ".github", "workflows", "chaosllm.yml"): WORKFLOW}
    for path in files:
        if os.path.exists(path) and not force:
            raise FileExistsError(f"{path} already exists (use --force to overwrite)")
    for path, text in files.items():
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return list(files)
