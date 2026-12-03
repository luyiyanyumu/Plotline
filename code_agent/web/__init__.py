"""联网能力（M19）：检索与取正文。

参考 deepseek harness 的分层：
- `builtin_search.WebSearchProvider`：优先用独立的 DeepSeek 原生检索，支持内置 Bing 搜索；
- `fetch.fetch_page`：拿到某条结果的正文（两段式的第二段）。

对上只暴露两件事：`availability()`（界面据此禁用开关 + 给原因）与两个工具。
"""

from __future__ import annotations

from code_agent.web.fetch import FetchError, fetch_page
from code_agent.web.search import (
    DeepSeekSearchProvider,
    SearchResult,
    Source,
    WebError,
    api_key,
    availability,
    search_config,
)
from code_agent.web.builtin_search import WebSearchProvider

__all__ = [
    "DeepSeekSearchProvider",
    "FetchError",
    "SearchResult",
    "Source",
    "WebError",
    "WebSearchProvider",
    "api_key",
    "availability",
    "fetch_page",
    "search_config",
]
