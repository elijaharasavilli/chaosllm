"""A typical 'tutorial' Gemini function-calling loop (Google Gen AI SDK). Let's see what ChaosLLM finds.

Run it under chaos:   chaosllm run "python examples/gemini_tutorial_agent.py" --expect "ANSWER: \\w"
"""
from google import genai
from google.genai import types

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
LOOKUP = types.FunctionDeclaration(
    name="lookup_population", description="Population of an Indian state (Census 2011).",
    parameters_json_schema={"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]})
config = types.GenerateContentConfig(tools=[types.Tool(function_declarations=[LOOKUP])])

client = genai.Client()
contents = [types.Content(role="user", parts=[types.Part(text="What is the population of Kerala?")])]

while True:
    resp = client.models.generate_content(model="gemini-3-flash", contents=contents, config=config)
    if not resp.function_calls:
        print("ANSWER:", resp.text)
        break
    contents.append(resp.candidates[0].content)
    for call in resp.function_calls:
        answer = {"lookup_population": lambda state: POPULATION.get(state.lower(), "unknown state")}[call.name](**call.args)
        contents.append(types.Content(role="user", parts=[
            types.Part.from_function_response(name=call.name, response={"result": answer})]))
