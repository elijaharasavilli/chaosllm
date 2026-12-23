"""The part every driver shares: one question, one tool, and clean error handling around the framework."""
import sys

MODEL = "gpt-4o-mini"
QUESTION = "What is the population of Kerala? Use the tool."


def population(state: str) -> str:
    """Population of an Indian state (Census 2011)."""
    return {"kerala": "33406061"}.get(str(state).lower(), "unknown state")


def main(run):
    """Every error the framework raises becomes one clean line: this measures the framework, not the driver."""
    try:
        text = run()
    except Exception as e:  # noqa: BLE001
        print(f"Sorry: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
        sys.exit(1)
    print("ANSWER:", str(text or "").strip())
