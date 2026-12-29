"""MCP server exposing a local SearXNG instance as a web-search tool.

Run standalone for debugging:
    python mcp_servers/searxng_server.py

Requires a running SearXNG instance with `search.formats: [html, json]`
enabled in searxng/settings.yml (see docker-compose.yml in the repo root).
"""

import os
import re

import httpx
from mcp.server.fastmcp import FastMCP

SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://localhost:8080").rstrip("/")

mcp = FastMCP("searxng")


@mcp.tool()
async def web_search(query: str, num_results: int = 5) -> str:
    """Search the web via a local SearXNG meta-search instance.

    Args:
        query: The search query.
        num_results: Max number of results to return (default 5, capped at 20).

    Returns:
        A formatted list of results with title, url, and a short snippet.
    """
    num_results = max(1, min(num_results, 20))
 
    # makes an HTTP request over to your local SearXNG container
    # Note a new client is created for every search request, client is not shared.
    async with httpx.AsyncClient(timeout=15) as client:  # raises an httpx.TimeoutException after 15 seconds instead of hanging the agent's tool call forever
        resp = await client.get(
            f"{SEARXNG_URL}/search",
            params={"q": query, "format": "json"},
        )
        resp.raise_for_status()
        data = resp.json()

    results = data.get("results", [])[:num_results]
    if not results:
        return f"No results found for query: {query!r}"

    lines = []
    for i, r in enumerate(results, start=1):
        title = r.get("title", "(no title)")
        url = r.get("url", "")
        content = (r.get("content") or "").strip()
        lines.append(f"{i}. {title}\n   {url}\n   {content}")

    return "\n\n".join(lines)


def parse_results(text: str) -> list[tuple[str, str, str]]:
    """Parses web_search()'s own formatted "N. Title\\n   URL\\n   content"
    blocks back into (title, url, content) triples -- the inverse of the
    formatting above, kept here since this is the module that defines that
    format. Used by callers (app/quality_gate.py) that need each result's
    title/url/snippet back apart rather than one opaque text blob."""
    triples = []
    for block in text.strip().split("\n\n"):
        lines = block.splitlines()
        if len(lines) < 2:
            continue
        title = re.sub(r"^\d+\.\s*", "", lines[0]).strip()
        url = lines[1].strip().rstrip(").,;")
        content = " ".join(line.strip() for line in lines[2:])
        triples.append((title, url, content))
    return triples


if __name__ == "__main__":
    mcp.run()
