import os

os.environ.update(CREWAI_DISABLE_TELEMETRY="true", OTEL_SDK_DISABLED="true", CREWAI_TRACING_ENABLED="false")
from _common import MODEL, QUESTION, main, population  # noqa: E402
from crewai import LLM, Agent  # noqa: E402
from crewai.tools import tool  # noqa: E402


def run():
    agent = Agent(role="Analyst", goal="Answer", backstory="Knows India", llm=LLM(model=f"openai/{MODEL}"),
                  tools=[tool("population")(population)])
    return agent.kickoff(QUESTION).raw


main(run)
