from _common import MODEL, QUESTION, main, population
from agno.agent import Agent
from agno.models.openai import OpenAIChat


def run():
    out = Agent(model=OpenAIChat(id=MODEL), tools=[population], telemetry=False).run(QUESTION)
    status = str(getattr(out, "status", ""))
    if "error" in status.lower():
        raise RuntimeError(f"{status}: {out.content}")
    return out.content


main(run)
