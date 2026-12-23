import asyncio

from _common import MODEL, QUESTION, main, population
from llama_index.core.agent.workflow import FunctionAgent
from llama_index.llms.openai import OpenAI


async def ask():
    return str(await FunctionAgent(tools=[population], llm=OpenAI(model=MODEL)).run(QUESTION))


main(lambda: asyncio.run(ask()))
