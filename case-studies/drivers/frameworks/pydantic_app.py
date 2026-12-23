from _common import MODEL, QUESTION, main, population
from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel


def run():
    return Agent(OpenAIChatModel(MODEL), tools=[population]).run_sync(QUESTION).output


main(run)
