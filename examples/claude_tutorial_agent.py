"""A typical 'tutorial' Claude tool-use loop (Anthropic SDK). Works on a good day. Let's see what ChaosLLM finds.

Run it under chaos:   chaosllm run "python examples/claude_tutorial_agent.py" --expect "ANSWER: \\w"
"""
import anthropic

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
TOOLS = [{"name": "lookup_population", "description": "Population of an Indian state (Census 2011).",
          "input_schema": {"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]}}]

client = anthropic.Anthropic()
messages = [{"role": "user", "content": "What is the population of Kerala?"}]

while True:
    msg = client.messages.create(model="claude-sonnet-4-5", max_tokens=1024, messages=messages, tools=TOOLS)
    if msg.stop_reason != "tool_use":
        print("ANSWER:", msg.content[0].text)
        break
    messages.append({"role": "assistant", "content": msg.content})
    results = []
    for block in msg.content:
        if block.type == "tool_use":
            answer = {"lookup_population": lambda state: str(POPULATION.get(state.lower(), "unknown state"))}[block.name](**block.input)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": answer})
    messages.append({"role": "user", "content": results})
