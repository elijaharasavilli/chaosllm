"""ChaosLLM driver for simonw/llm (the `llm` command line tool).

Points llm at ChaosLLM's proxy through extra-openai-models.yaml in a
throwaway config folder, then runs one prompt with the real `llm` CLI.

Run:  chaosllm run "python llm_driver.py" -t 120 -o llm.html -o llm.json
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="llm-chaos-"))
(home / "extra-openai-models.yaml").write_text(
    "- model_id: chaos\n"
    "  model_name: gpt-4o-mini\n"
    f"  api_base: \"{os.environ['OPENAI_BASE_URL']}\"\n"
    "  api_key_name: chaos\n"
)
(home / "keys.json").write_text('{"chaos": "chaosllm-mock-key"}')

env = dict(os.environ, LLM_USER_PATH=str(home))
cmd = ["llm", "-m", "chaos", "--no-log"]
if os.environ.get("NO_STREAM"):
    cmd.append("--no-stream")
result = subprocess.run([*cmd, "say hello"], env=env)
sys.exit(result.returncode)
