"""Route the built-in search tool to DeepSeek or to public Bing RSS."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET

import httpx

from code_agent.web.fetch import html_to_text
from code_agent.web.search import (
    NATIVE_UNSUPPORTED,
    USER_AGENT,
    DeepSeekSearchProvider,
    SearchResult,
    Source,
    WebError,
    _configuration,
    _valid_endpoint,
    clean_queries,
    collect_search,
    native_unsupported,
    remember_native_unsupported,
)

SEARCH_URL = "https://www.bing.com/search"
SEARCH_TIMEOUT = 6.0
MAX_FEED_BYTES = 128 * 1024
MAX_QUERY_CHARS = 512


def _map_feed(body: bytes) -> SearchResult:
    error = WebError("内置 Bing 搜索返回了无法识别的结果。", "WEB_BUILTIN_BAD_RESPONSE")
    try:
        # UTF-8 decoding before checking declarations also blocks UTF-16/32
        # input from disguising a DTD. Bing serves this feed as UTF-8.
        feed = body.decode("utf-8-sig")
        if "\x00" in feed or "<!DOCTYPE" in feed or "<!ENTITY" in feed:
            raise error
        root = ET.fromstring(feed)
    except (UnicodeDecodeError, ET.ParseError) as exc:
        raise error from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise error
    sources = []
    for item in channel.findall("item"):
        url = (item.findtext("link") or "").strip()
        if not _valid_endpoint(url, allow_parameters=True):
            continue
        sources.append(Source(
            url=url,
            title=(item.findtext("title") or "").strip(),
            snippet=html_to_text((item.findtext("description") or "")[:1200])[1],
            published_at=(item.findtext("pubDate") or "").strip(),
        ))
    return SearchResult(sources=sources, backends=("bing",))


class WebSearchProvider:
    """Keep provider-specific transports behind the same model-callable tool."""

    def __init__(
        self, *, native_client: httpx.AsyncClient | None = None,
        builtin_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._native = DeepSeekSearchProvider(client=native_client)
        self._builtin_client = builtin_client

    async def search(self, queries: list[str], *, max_results: int = 0) -> SearchResult:
        cfg, key, info = _configuration()

        async def lookup(query: str) -> SearchResult:
            if info["available"] and not native_unsupported(cfg, key):
                try:
                    return await self._native.search_one(query, cfg, key)
                except WebError as exc:
                    if exc.code != NATIVE_UNSUPPORTED:
                        raise
                    remember_native_unsupported(cfg, key)
            return await self._search_bing(query)

        return await collect_search(clean_queries(queries), max_results or cfg["max_results"], lookup)

    async def _search_bing(self, query: str) -> SearchResult:
        client = self._builtin_client or httpx.AsyncClient(timeout=SEARCH_TIMEOUT)
        body = bytearray()
        try:
            async with asyncio.timeout(SEARCH_TIMEOUT):
                async with client.stream(
                    "GET", SEARCH_URL, params={"format": "rss", "q": query[:MAX_QUERY_CHARS]},
                    headers={"accept": "application/rss+xml, text/xml, application/xml",
                             "accept-encoding": "identity",
                             "user-agent": USER_AGENT},
                    follow_redirects=False,
                ) as response:
                    if response.status_code != 200:
                        raise WebError(f"内置 Bing 搜索返回 HTTP {response.status_code}。",
                                       "WEB_BUILTIN_HTTP_ERROR")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise WebError("内置 Bing 搜索返回了不支持的内容编码。", "WEB_BUILTIN_BAD_RESPONSE")
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        body.extend(chunk)
                        if len(body) > MAX_FEED_BYTES:
                            raise WebError("内置 Bing 搜索结果超过大小上限。", "WEB_BUILTIN_BAD_RESPONSE")
        except (httpx.HTTPError, TimeoutError) as exc:
            raise WebError("内置 Bing 搜索连接失败或超时。", "WEB_BUILTIN_NETWORK_ERROR") from exc
        finally:
            if self._builtin_client is None:
                await client.aclose()
        return _map_feed(bytes(body))
