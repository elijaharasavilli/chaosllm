"""ChaosLLM driver for huggingface/smolagents.

Runs one small ToolCallingAgent task through ChaosLLM's proxy.
Exit 0 and print the answer when it works; let errors surface as they normally would.

Run:  chaosllm run "python smolagents_driver.py" -t 120 -o smolagents.html -o smolagents.json
"""

import os

from smolagents import OpenAIServerModel, ToolCallingAgent, tool


@tool
def get_weather(city: str) -> str:
    """Get today's weather for a city.

    Args:
        city: name of the city
    """
    return f"Sunny and 31 C in {city}"


model = OpenAIServerModel(
    model_id=os.environ.get("MODEL_ID", "gpt-4o-mini"),
    api_base=os.environ["OPENAI_BASE_URL"],  # ChaosLLM sets this to its proxy
    api_key=os.environ.get("OPENAI_API_KEY", "chaosllm-mock-key"),
)

agent = ToolCallingAgent(tools=[get_weather], model=model, max_steps=4, verbosity_level=0)
answer = agent.run("What's the weather in Chennai?")
print("ANSWER:", answer)
