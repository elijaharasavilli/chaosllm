"""`chaosllm init`: write a ready-to-use GitHub workflow so every push gets chaos-tested."""

from __future__ import annotations

import os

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
          command: '{command}'
          fail-under: '{fail_under}'
          expect: '{expect}'
"""


def init(command: str, fail_under: float, expect: str, directory: str = ".", force: bool = False) -> list[str]:
    """Create .github/workflows/chaosllm.yml. Returns the list of files written."""
    path = os.path.join(directory, ".github", "workflows", "chaosllm.yml")
    if os.path.exists(path) and not force:
        raise FileExistsError(f"{path} already exists (use --force to overwrite)")
    if "\n" in command or "\n" in expect:
        raise ValueError("command and --expect must be one line; edit the workflow file by hand afterwards")
    command, expect = command.replace("'", "''"), expect.replace("'", "''")  # YAML single-quote escape
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(WORKFLOW.format(command=command, fail_under=f"{fail_under:g}", expect=expect))
    return [path]
