from _common import MODEL, QUESTION, main, population
from agents import Agent, Runner, function_tool, set_default_openai_api, set_tracing_disabled

set_tracing_disabled(True)
set_default_openai_api("chat_completions")


def run():
    agent = Agent(name="a", model=MODEL, tools=[function_tool(population)])
    return Runner.run_sync(agent, QUESTION).final_output


main(run)
