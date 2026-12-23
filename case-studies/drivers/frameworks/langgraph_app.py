from _common import MODEL, QUESTION, main, population
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI


def run():
    out = create_agent(ChatOpenAI(model=MODEL), tools=[population]).invoke({"messages": [("user", QUESTION)]})
    return out["messages"][-1].content


main(run)
