"""Fetch and briefly cache the official DeepSeek API account balance."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timezone
import hashlib
import json
import re
import time
from urllib.parse import urlsplit

import httpx

from code_agent.providers.deepseek import DEFAULT_BASE_URL, DeepSeekProvider


_BALANCE_URL = f"{DEFAULT_BASE_URL}/user/balance"
_MAX_CREDENTIALS = 128
_MAX_BODY_BYTES = 8192
_AMOUNT = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def _official_connection(provider: object) -> bool:
    if not isinstance(provider, DeepSeekProvider) or not isinstance(provider.api_key, str) or not provider.api_key.strip():
        return False
    try:
        endpoint = urlsplit(provider.base_url)
        return (
            endpoint.scheme == "https"
            and endpoint.hostname == "api.deepseek.com"
            and endpoint.port in (None, 443)
            and endpoint.username is None
            and endpoint.password is None
            and endpoint.path.rstrip("/") in ("", "/v1")
            and not endpoint.query
            and not endpoint.fragment
        )
    except ValueError:
        return False


class DeepSeekBalance:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic):
        self._transport = transport
        self._clock = clock
        self._cache: OrderedDict[tuple[str, str], tuple[float, dict]] = OrderedDict()
        self._pending: dict[tuple[str, str], asyncio.Task[dict]] = {}

    async def get(self, provider: object, *, refresh: bool = False) -> dict:
        if not _official_connection(provider):
            return {"status": "unsupported"}
        api_key, proxy_mode = provider.api_key, provider.proxy_mode
        # Duplicate profiles/models with the same credential share one lookup.
        identity = (hashlib.sha256(api_key.encode()).hexdigest(), proxy_mode)
        task = self._pending.get(identity)
        if task is None:
            cached = self._cache.get(identity)
            if cached:
                fetched, result = cached
                ttl = 3 if refresh else (30 if result["status"] == "ok" else 10)
                if self._clock() - fetched < ttl:
                    self._cache.move_to_end(identity)
                    return result
            if len(self._pending) >= _MAX_CREDENTIALS:
                return {"status": "unavailable"}
            task = self._pending[identity] = asyncio.create_task(self._refresh(identity, api_key, proxy_mode))
        return await asyncio.shield(task)

    async def _refresh(self, identity: tuple[str, str], api_key: str, proxy_mode: str) -> dict:
        try:
            async with asyncio.timeout(5):
                data = await self._query(api_key, proxy_mode)
            result = _snapshot(data)
        except (httpx.HTTPError, TimeoutError, ValueError):
            result = {"status": "unavailable"}
        finally:
            self._pending.pop(identity, None)
        self._cache[identity] = (self._clock(), result)
        self._cache.move_to_end(identity)
        if len(self._cache) > _MAX_CREDENTIALS:
            self._cache.popitem(last=False)
        return result

    async def _query(self, api_key: str, proxy_mode: str) -> object:
        async with httpx.AsyncClient(transport=self._transport, trust_env=proxy_mode == "system",
                                     timeout=5, follow_redirects=False) as client:
            async with client.stream("GET", _BALANCE_URL, headers={"Authorization": f"Bearer {api_key}"}) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=1024):
                    if len(body) + len(chunk) > _MAX_BODY_BYTES:
                        raise ValueError("DeepSeek balance response exceeds the size limit")
                    body.extend(chunk)
                return json.loads(body)


def _snapshot(data: object) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("is_available"), bool):
        return {"status": "unavailable"}
    rows = data.get("balance_infos")
    if not isinstance(rows, list):
        return {"status": "unavailable"}
    balances = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        currency, total = item.get("currency"), item.get("total_balance")
        if currency in ("CNY", "USD") and isinstance(total, str) and len(total) <= 32 and _AMOUNT.fullmatch(total):
            balances[currency] = {"currency": currency, "total_balance": total}
    if not balances:
        return {"status": "unavailable"}
    return {"status": "ok", "is_available": data["is_available"], "balances": list(balances.values()),
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
