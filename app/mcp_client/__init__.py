"""The app's side of the two MCP servers. README.md in this folder says what is where.

    from app import mcp_client                      # mcp_client.enabled(...), McpRefused, McpDown
    from app.mcp_client import documents, tickets   # what can be asked of each server
"""
from app.mcp_client.connection import McpDown, McpRefused, enabled

__all__ = ["McpDown", "McpRefused", "enabled"]
