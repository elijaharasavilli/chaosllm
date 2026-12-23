from _common import MODEL, QUESTION, main, population
from haystack.components.agents import Agent
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.dataclasses import ChatMessage
from haystack.tools import create_tool_from_function


def run():
    agent = Agent(chat_generator=OpenAIChatGenerator(model=MODEL), tools=[create_tool_from_function(population)])
    return agent.run(messages=[ChatMessage.from_user(QUESTION)])["messages"][-1].text


main(run)
