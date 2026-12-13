"""A tiny MCP server with one tool, used by the MCP chaos examples. Runs over stdio."""

import json

from mcp.server.mcpserver import MCPServer

server = MCPServer("weather")


@server.tool()
def get_weather(city: str) -> str:
    """Current weather for a city, as JSON."""
    return json.dumps({"city": city, "temp_c": 21, "sky": "clear"})


if __name__ == "__main__":
    server.run()  # stdio by default
