"""An agent that uses an MCP server for its tools, hardened against broken tools.

It starts the server through ChaosLLM's MCP proxy (`python -m chaosllm mcp -- ...`). That proxy passes
everything through until `chaosllm run` turns on an MCP scenario, so it is safe to leave in.
The model calls reuse the hardened call_model from robust_agent.py.

Run it under chaos:   chaosllm run "python examples/mcp_agent.py" --expect "ANSWER: \\w"

The same agent can use a server behind a web address. Then ChaosLLM needs no change in the agent at all:
    python examples/mcp_weather_server.py 8000
    chaosllm run "python examples/mcp_agent.py" --expect "ANSWER: \\w" --mcp WEATHER_MCP_URL=http://127.0.0.1:8000/mcp
"""
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

sys.path.insert(0, str(Path(__file__).parent))
import robust_agent as llm  # noqa: E402  (the hardened model calls)

HERE = Path(__file__).parent
SERVER = StdioServerParameters(
    command=sys.executable,
    args=["-m", "chaosllm", "mcp", "--", sys.executable, str(HERE / "mcp_weather_server.py")],
)
TOOL_TIMEOUT = 8.0  # never wait forever for a tool                              [mcp_hang, mcp_slow_tool]
MAX_TOOL_TRIES = 3  # cap retries per tool call                                    [no hammering]
MAX_RESULT_CHARS = 20_000  # cut huge results before they reach the model          [mcp_huge_result]


class Tools:
    """One MCP session. Restarts the server once if it dies."""                    # [mcp_server_crash]

    def __init__(self) -> None:
        self.stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None
        self.restarts = 0
        self.names: list[str] = []
        self.schemas: list[dict] = []

    async def start(self) -> None:
        self.stack = AsyncExitStack()
        url = os.environ.get("WEATHER_MCP_URL")
        transport = streamable_http_client(url) if url else stdio_client(SERVER)
        read, write = await self.stack.enter_async_context(transport)
        self.session = await self.stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        await self.refresh()

    async def refresh(self) -> None:
        listed = await self.session.list_tools()
        self.names = [t.name for t in listed.tools]
        self.schemas = [{"type": "function", "function": {
            "name": t.name, "description": t.description or "", "parameters": t.input_schema}} for t in listed.tools]

    async def close(self) -> None:
        if self.stack:
            try:
                await self.stack.aclose()
            except Exception:  # the server may already be gone
                pass
            self.stack = None

    async def restart(self) -> None:
        if self.restarts >= 1:
            raise llm.AgentError("The tool server stopped working. Please try again later.")
        self.restarts += 1
        await self.close()
        await self.start()

    def current_name(self, name: str) -> str | None:
        """The tool may have been renamed (get_weather -> get_weather_v2)."""     # [mcp_tools_changed]
        if name in self.names:
            return name
        return next((n for n in self.names if n.startswith(name) or name.startswith(n)), None)

    async def call(self, name: str, args: dict) -> str:
        for attempt in range(MAX_TOOL_TRIES):
            try:
                res = await self.session.call_tool(name, args, read_timeout_seconds=TOOL_TIMEOUT)
            except MCPError as e:
                if "closed" in str(e).lower():                                    # [mcp_server_crash]
                    await self.restart()
                    continue
                await anyio.sleep(0.5 * 2 ** attempt)  # timeouts and protocol errors  [mcp_hang, mcp_rpc_error]
                continue
            text = "\n".join(getattr(c, "text", "") for c in res.content)
            if res.is_error:                                                     # [mcp_tool_error]
                if "unknown tool" in text.lower():
                    await self.refresh()
                    new = self.current_name(name)
                    if new and new != name:
                        name = new
                        continue
                if attempt + 1 < MAX_TOOL_TRIES:
                    await anyio.sleep(0.5 * 2 ** attempt)
                    continue
                return f"Tool error: {text}"
            if len(text) > MAX_RESULT_CHARS:
                text = text[:MAX_RESULT_CHARS] + f"\n[cut: the tool returned {len(text):,} characters]"
            return text  # passed on as text; never assume it is valid JSON       [mcp_garbled_result]
        return "Tool error: the tool did not answer after several tries."


async def run(question: str) -> str:
    tools = Tools()
    try:
        await tools.start()
        llm.TOOLS[:] = tools.schemas  # let the hardened model call offer the MCP tools
        messages = [{"role": "user", "content": question}]
        model_idx = [0]
        for _ in range(llm.MAX_STEPS):
            msg = await anyio.to_thread.run_sync(llm.call_model, messages, model_idx)
            if not msg["tool_calls"]:
                return msg["content"]
            messages.append({"role": "assistant", "content": msg["content"] or None, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in msg["tool_calls"]]})
            for c in msg["tool_calls"]:
                name = tools.current_name(c["name"])
                try:
                    args = json.loads(c["arguments"] or "{}")
                except json.JSONDecodeError as e:
                    result = f"Error: invalid arguments ({e}). Call the tool again with valid JSON."
                else:
                    result = (await tools.call(name, args)) if name else f"Error: unknown tool '{c['name']}'."
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
        raise llm.AgentError("The agent ran out of steps.")
    finally:
        await tools.close()


def ask(question: str) -> str:
    """Over HTTP a dead server cancels everything that used the connection, so the run starts again, once."""
    for last_try in (False, True):
        try:
            return anyio.run(run, question)
        except (llm.AgentError, KeyboardInterrupt, SystemExit):
            raise
        except BaseException:  # a group of errors, or a cancelled run                [mcp_server_crash over HTTP]
            if last_try:
                raise llm.AgentError("The tool server stopped working. Please try again later.") from None
    raise AssertionError("not reached")


if __name__ == "__main__":
    try:
        print("ANSWER:", ask("What is the weather in Pune?"))
    except llm.AgentError as e:
        print(f"Sorry: {e}", file=sys.stderr)
        sys.exit(1)
