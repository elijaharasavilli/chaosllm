"""A tiny MCP server with one tool, used by the MCP chaos examples. Runs over stdio.

With a port it is a web server instead: python examples/mcp_weather_server.py 8000  ->  http://127.0.0.1:8000/mcp
"""

import json
import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("weather")


@server.tool()
def get_weather(city: str) -> str:
    """Current weather for a city, as JSON."""
    return json.dumps({"city": city, "temp_c": 21, "sky": "clear"})


if __name__ == "__main__":
    if len(sys.argv) > 1:
        server.run(transport="streamable-http", port=int(sys.argv[1]))
    else:
        server.run()  # stdio by default
