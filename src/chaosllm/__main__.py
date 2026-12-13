"""Lets you run `python -m chaosllm ...` (used by the GitHub Action)."""

from .cli import main

raise SystemExit(main())
