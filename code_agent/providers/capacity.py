"""Model capacity settings shared by persistence, routing, and context budgeting."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from typing import Any


MAX_MODEL_TOKENS = 10_000_000

# Window sizes from the official DeepSeek model metadata. Explicit profile
# limits still take precedence, including for compatible gateways.
_EXACT_CONTEXT_WINDOWS = dict.fromkeys((
    "deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp",
), 1_048_576)

# Compatibility estimates used when a user has not supplied a model capacity.
_CONTEXT_WINDOW_RULES: tuple[tuple[str, int], ...] = (
    ("deepseek-v4", 1_000_000),
    ("deepseek", 131_072),
    ("kimi", 131_072),
    ("moonshot", 131_072),
    ("claude", 200_000),
    ("gpt-5", 400_000),
    ("gpt-4o", 128_000),
    ("qwen3", 32_768),
    ("qwen", 32_768),
    ("llama", 131_072),
    ("mistral", 32_768),
)


def context_window_for_model(model: str) -> int:
    return known_context_window_for_model(model) or 131_072


def known_context_window_for_model(model: str) -> int | None:
    """Distinguish a recognized capacity rule from the compatibility fallback."""
    name = (model or "").strip().lower()
    if name in _EXACT_CONTEXT_WINDOWS:
        return _EXACT_CONTEXT_WINDOWS[name]
    return next((window for fragment, window in _CONTEXT_WINDOW_RULES if fragment in name), None)


def normalize_capacity(value: Any, field: str) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if type(value) is not int or not 1 <= value <= MAX_MODEL_TOKENS:
        label = "上下文窗口" if field == "context_window" else "最大输出 Token"
        raise ValueError(f"{label}必须是 1 到 {MAX_MODEL_TOKENS} 之间的整数")
    return value


def effective_model_capacity(
    model: str, context_window: int | None = None, max_output_tokens: int | None = None,
) -> dict[str, int | None]:
    window = normalize_capacity(context_window, "context_window") or context_window_for_model(model)
    output = normalize_capacity(max_output_tokens, "max_output_tokens")
    if output is not None and output >= window:
        raise ValueError("最大输出 Token 必须小于上下文窗口")
    return {"context_window": window, "max_output_tokens": output}


def estimate_tokens(text: str) -> int:
    """Coarse mixed-language estimate, used for budgeting rather than billing."""
    return max(1, round(len(text.encode("utf-8")) / 2.2)) if text else 0


def image_tokens_for_model(model: str = "") -> int:
    """Bound image planning cost independently of its transport encoding.

    DeepSeek Flash documents at most 1024 tokens per image. Other compatible
    models use an intentionally conservative 8192-token planning allowance;
    this is not a vendor tokenizer or a billing prediction.
    """
    name = (model or "").lower().rsplit("/", 1)[-1]
    return 1024 if name in {"deepseek-flash", "deepseek-v4-flash"} else 8192


def _priced_content(content: Any, model: str = "") -> tuple[Any, int]:
    """Make an estimation-only copy of actual image blocks, never parse text.

    Only direct message content blocks count as images. Tool schemas, JSON in
    text, and text blocks containing data URLs must still pay their text cost.
    Actual request content and image bytes are never changed by this function.
    """
    if not isinstance(content, list):
        return content, 0
    parts, images = [], 0
    for block in content:
        image = block.get("image_url") if isinstance(block, dict) and block.get("type") == "image_url" else None
        if isinstance(image, dict) and isinstance(image.get("url"), str) and image["url"]:
            parts.append({**block, "image_url": {**image, "url": "[image]"}})
            images += 1
        else:
            parts.append(block)
    return parts, images * image_tokens_for_model(model)


def content_size_chars(content: Any) -> int:
    """Text/history weight with image costs expressed as ASCII-equivalent chars."""
    if isinstance(content, str):
        return len(content)
    if not content:
        return 0
    priced, image_tokens = _priced_content(content)
    return len(json.dumps(priced, ensure_ascii=False)) + math.ceil(image_tokens * 2.2)


def price_message(message: dict[str, Any], *, model: str = "") -> tuple[dict[str, Any], int]:
    """Return the text estimation surface and the separate image allowance."""
    content, image_tokens = _priced_content(message.get("content"), model)
    return ({**message, "content": content} if image_tokens else message), image_tokens


def estimate_message_tokens(message: dict[str, Any], *, model: str = "") -> int:
    priced, image_tokens = price_message(message, model=model)
    return estimate_tokens(json.dumps(priced, ensure_ascii=False, sort_keys=True, separators=(",", ":"))) + image_tokens


def estimate_request_tokens(
    messages: Iterable[dict[str, Any]], tools: Iterable[dict[str, Any]] = (), *, model: str = "",
) -> int:
    """Price the HTTP request surface without tokenizing image URL/base64 bytes."""
    priced_messages, image_tokens = [], 0
    for message in messages:
        priced, cost = price_message(message, model=model)
        priced_messages.append(priced)
        image_tokens += cost
    return estimate_tokens(json.dumps(
        {"messages": priced_messages, "tools": list(tools)}, ensure_ascii=False,
    )) + image_tokens
