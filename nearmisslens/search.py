"""Web search run by this code, for models whose server has no web_search tool (NML_PROVIDER=openai-compat).

The Meta API searches the web on its own server; an OpenAI-compatible endpoint does not, so the desk, the finder and
the single-model baseline get a client-side `web_search` function instead. Its result is a list of titles, URLs and
snippets, and nothing more: the model must still open a page with read_page before it may quote it, and the citation
gate checks every quote against the page itself, so the search source never decides what is published.

Sources, tried in order until one answers (NML_SEARCH, comma-separated, sets the order; default "tavily,ddgs"):
- tavily  Tavily's search API (TAVILY_API_KEY; a free monthly allowance, no card);
- ddgs    DuckDuckGo through the ddgs package (no key; unofficial, so a fallback only: `uv sync --extra free`).

Every answer is cached on disk like every fetch (NML_REPLAY=1 serves the cache and never searches)."""
from __future__ import annotations

import os
from typing import Callable, Protocol

import httpx

from .agent import Tool
from .cache import Cache, ReplayMiss, request_key
from .config import SETTINGS

MAX_RESULTS = 8
SNIPPET_CHARS = 300


class SearchError(RuntimeError):
    pass


class SearchTool(Protocol):
    name: str

    def available(self) -> bool: ...

    def search(self, query: str, n: int) -> list[dict]:
        """[{"title", "url", "snippet"}], best first."""
        ...


class Tavily:
    name = "tavily"
    URL = "https://api.tavily.com/search"

    def available(self) -> bool:
        return bool(os.environ.get("TAVILY_API_KEY"))

    def search(self, query: str, n: int) -> list[dict]:
        key = os.environ.get("TAVILY_API_KEY", "")
        with httpx.Client(timeout=30) as c:
            r = c.post(self.URL, json={"query": query, "max_results": n, "search_depth": "basic"},
                       headers={"Authorization": f"Bearer {key}"})
        if r.status_code != 200:
            raise SearchError(f"tavily HTTP {r.status_code}: {r.text[:200]}")
        return [{"title": x.get("title") or "", "url": x.get("url") or "",
                 "snippet": (x.get("content") or "")[:SNIPPET_CHARS]} for x in r.json().get("results") or []]


class DuckDuckGo:
    name = "ddgs"

    def available(self) -> bool:
        try:
            import ddgs  # noqa: F401
            return True
        except ImportError:
            return False

    # its engines fail often and one at a time ("No results found"), and some answer with relative redirect links:
    # each is tried in turn until one gives direct links (measured in the Docker image, December 2026)
    BACKENDS = ("auto", "google", "yahoo", "duckduckgo", "brave", "mojeek")

    def search(self, query: str, n: int) -> list[dict]:
        from ddgs import DDGS
        why = []
        for backend in self.BACKENDS:
            try:
                rows = DDGS().text(query, max_results=n, backend=backend) or []
            except Exception as e:  # the package raises its own types; the next engine is tried
                why.append(f"{backend}: {str(e)[:60]}")
                continue
            out = [{"title": x.get("title") or "", "url": x.get("href") or x.get("url") or "",
                    "snippet": (x.get("body") or "")[:SNIPPET_CHARS]} for x in rows]
            out = [r for r in out if r["url"].startswith(("http://", "https://"))]
            if out:
                return out
            why.append(f"{backend}: no direct links")
        raise SearchError("ddgs: " + "; ".join(why))


SOURCES: dict[str, Callable[[], SearchTool]] = {"tavily": Tavily, "ddgs": DuckDuckGo}


def sources() -> list[SearchTool]:
    """The search sources in the order NML_SEARCH gives, keeping those that can run here."""
    names = [x.strip().lower() for x in os.environ.get("NML_SEARCH", "tavily,ddgs").split(",") if x.strip()]
    unknown = [x for x in names if x not in SOURCES]
    if unknown:
        raise RuntimeError(f"NML_SEARCH names unknown sources {unknown}; use {', '.join(SOURCES)}")
    return [s for s in (SOURCES[x]() for x in names) if s.available()]


def search(query: str, n: int = MAX_RESULTS, cache: Cache | None = None) -> dict:
    """{"source", "results"} from the first source that answers; {"error"} when none can."""
    query = " ".join(str(query or "").split())[:400]
    if not query:
        return {"error": "give a search query"}
    cache = cache or Cache(SETTINGS.cache_dir, replay=SETTINGS.replay)
    key = request_key("search", {"query": query, "n": n})
    try:
        hit = cache.get("search", key)
    except ReplayMiss:
        return {"error": "this copy runs on saved answers only, and this search has none saved"}
    if hit is not None:
        return hit
    tried = []
    for s in sources():
        try:
            rows = [r for r in s.search(query, n) if r.get("url", "").startswith(("http://", "https://"))][:n]
        except (SearchError, httpx.HTTPError) as e:
            tried.append(str(e)[:200])
            continue
        out = {"source": s.name, "results": rows}
        cache.put("search", key, out)
        return out
    if not tried:
        return {"error": "no web search source is set up here (set TAVILY_API_KEY, or install ddgs: "
                         "uv sync --extra free)"}
    return {"error": "web search did not answer: " + "; ".join(tried)}


def web_search_tool(on_search: Callable[[str, dict], None] | None = None, max_searches: int | None = None) -> Tool:
    """The client-side `web_search` function: same name as Meta's server tool, so the agents' instructions hold."""
    made: list[str] = []

    def web_search(query: str) -> dict:
        if max_searches is not None and len(made) >= max_searches:
            return {"error": f"made {max_searches} searches already: open the best results with read_page"}
        made.append(query)
        out = search(query)
        if on_search is not None:
            on_search(query, out)
        return out
    return Tool("web_search", "Search the web. Returns titles, URLs and short snippets; open a page with read_page "
                "before quoting it (a snippet is never a source).",
                {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"],
                 "additionalProperties": False}, web_search)


def server_side(client) -> bool:
    """Whether the client's server runs web_search and tool_search itself (the Meta API) or this code must."""
    return getattr(client, "server_tools", True)
