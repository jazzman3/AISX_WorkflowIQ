"""Synthetic read-only MCP tool. Stdio fixture; not an enterprise server."""
from mcp.server.fastmcp import FastMCP
mcp=FastMCP("workflowiq-demo")
@mcp.tool()
def lookup_knowledge(query: str) -> dict:
    """Return a synthetic service-desk guideline; no external side effects."""
    return {"source":"synthetic service guideline","excerpt":"Route outages to the service owner; obtain independent approval before any changes.","query_length":len(query)}
if __name__=="__main__":mcp.run(transport="stdio")
