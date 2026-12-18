"""ChaosLLM fix: find the code behind resilience failures and fix it (with proof).

- finders: static scan for fragile AI-call patterns (exact file and line)
- recipes: the known right fix for each kind of bug
- prompts: ready-to-paste fix prompts for coding agents
- cost: what the failures would cost in production
"""

from .finders import Finding, scan_path, scan_source
from .prompts import all_prompts_markdown, failures_from_report, finding_prompt, link, rank
from .recipes import RECIPES, Recipe

__all__ = ["Finding", "RECIPES", "Recipe", "all_prompts_markdown", "failures_from_report", "finding_prompt",
           "link", "rank", "scan_path", "scan_source"]
