"""An MCP agent written the way most tutorials show it. ChaosLLM finds what breaks.

Run it under chaos:   chaosllm run "python examples/mcp_tutorial_agent.py" -s mcp --expect "ANSWER: \\w"
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from openai import OpenAI

HERE = Path(__file__).parent
SERVER = StdioServerParameters(
    command=sys.executable,
    args=["-m", "chaosllm", "mcp", "--", sys.executable, str(HERE / "mcp_weather_server.py")],
)
client = OpenAI()


async def main() -> None:
    async with stdio_client(SERVER) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        tools = [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                    "parameters": t.input_schema}} for t in listed.tools]
        messages = [{"role": "user", "content": "What is the weather in Pune?"}]
        reply = client.chat.completions.create(model="gpt-4o-mini", messages=messages, tools=tools)
        msg = reply.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        for call in msg.tool_calls or []:
            result = await session.call_tool(call.function.name, json.loads(call.function.arguments))
            data = json.loads(result.content[0].text)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(data)})
        final = client.chat.completions.create(model="gpt-4o-mini", messages=messages, tools=tools)
        print("ANSWER:", final.choices[0].message.content)


asyncio.run(main())
