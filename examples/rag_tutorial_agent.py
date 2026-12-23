"""A typical 'tutorial' RAG agent: it searches documents and calls a weather API. Works on a good day.

Chaos-test it offline:  chaosllm run "python examples/rag_tutorial_agent.py" --replay examples/rag_agent.recording.json
"""
import json
import os

import requests
from openai import OpenAI

QUESTION = "Should I carry an umbrella in Kochi in June?"
TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Current weather in an Indian city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string", "default": "Kochi"}},
                       "required": ["city"]},
    },
}]

client = OpenAI(base_url=os.environ.get("OPENAI_BASE_URL"), api_key=os.environ.get("OPENAI_API_KEY", "x"))

vector = client.embeddings.create(model="text-embedding-3-small", input=QUESTION, dimensions=256).data[0].embedding
hits = requests.post(os.environ["SEARCH_URL"] + "/search", json={"vector": vector, "limit": 3}).json()["hits"]  # noqa: S113 - no timeout, on purpose
print("Best source:", hits[0]["title"])
context = "\n".join(h["title"] + ": " + h["text"] for h in hits)

messages = [{"role": "system", "content": "Answer from these documents:\n" + context},
            {"role": "user", "content": QUESTION}]
while True:
    msg = client.chat.completions.create(model="gpt-4o-mini", messages=messages, tools=TOOLS).choices[0].message
    if not msg.tool_calls:
        print("ANSWER:", msg.content)
        break
    messages.append(msg.model_dump(exclude_none=True))
    for call in msg.tool_calls:
        args = json.loads(call.function.arguments)
        weather = requests.get(os.environ["WEATHER_URL"] + "/weather", params=args).json()  # noqa: S113
        messages.append({"role": "tool", "tool_call_id": call.id,
                         "content": f"{weather['temp_c']} C, {weather['sky']}"})
