"""Case study: chaos-test the agent from Ask India's Data (github.com/elijaharasavilli/Ask-Indias-Data).

Run from the AID folder:
  chaosllm run "python path/to/aid_agent.py" --expect "ANSWER: \\w" -o aid-report.html
"""
import os
import sys

sys.path.insert(0, os.getcwd())  # run from the AID project folder
os.environ["AID_API_KEY"] = "chaos"
os.environ["AID_BASE_URL"] = os.environ["CHAOSLLM_URL"]
os.environ["AID_MODEL"] = "gemini-main"
os.environ["AID_FALLBACK_MODELS"] = "gemini-lite"
os.environ.pop("AID_BACKUP_API_KEY", None)
os.environ.setdefault("AID_RETRY_WAIT", "0.5")

from app.agent import OpenAICompatible, run_agent  # noqa: E402
from app.db import SafeDB  # noqa: E402

db = SafeDB(os.path.join(os.getcwd(), "data", "aid.duckdb"))
answer = None
for event in run_agent("Which state had the highest literacy in 2011?", db, OpenAICompatible()):
    if event.get("type") == "error":
        print("Sorry:", event["message"], file=sys.stderr)
        sys.exit(1)
    if "answer" in event:
        answer = event["answer"]
print("ANSWER:", answer)
