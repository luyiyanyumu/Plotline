"""Image transport bytes must not consume text budgets or become text excerpts."""

from copy import deepcopy
import json

import pytest

from code_agent.context import budget as budget_module
from code_agent.context.budget import RequestContextBudget
from code_agent.context.compact import (
    _fit_latest_group, compact_messages, message_size_chars, prune_old_tool_results,
)
from code_agent.providers.capacity import estimate_message_tokens, image_tokens_for_model
from code_agent.providers.openai_compat import LLMError, OpenAICompatProvider


def image_message(*, size=400_000, value="A", role="user"):
    return {"role": role, "content": [
        {"type": "text", "text": "Compare this image with the earlier evidence."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + value * size, "detail": "high"}},
    ]}


@pytest.mark.parametrize("model", ["deepseek-flash", "deepseek-v4-flash", "other-vision-model"])
def test_large_images_do_not_reject_valid_request_or_rewrite_wire_blocks(model):
    # Three maximum-size read_image inputs would previously cost millions of
    # estimated text tokens. No live provider/network is involved here.
    message = image_message(size=4 * 1024 * 1024 * 4 // 3)
    message["content"] += [deepcopy(message["content"][-1]) for _ in range(2)]
    original = deepcopy(message)
    provider = OpenAICompatProvider(api_key="test-only", model=model,
                                    context_window=131_072, max_output_tokens=8192)
    body = provider._body([message], [], False)
    assert body["messages"] == [original]
    assert message == original
    assert 3 * image_tokens_for_model(model) < estimate_message_tokens(message, model=model) < 26_000


def test_large_image_does_not_evict_affordable_history(monkeypatch):
    monkeypatch.delenv("CODE_AGENT_HISTORY_BUDGET", raising=False)
    history = [{"role": "user", "content": "Keep the earlier implementation evidence."}]
    history += [{"role": "assistant", "content": "original evidence " * 2000}]
    history += [image_message()]
    original = deepcopy(history)
    budget = RequestContextBudget(131_072, max_output_tokens=8192, model="deepseek-flash")
    assert not budget.under_pressure(history)
    assert compact_messages(history, budget.history_char_limit(history)) == original
    assert history == original
    assert message_size_chars(history[-1]) < 20_000


@pytest.mark.parametrize("shape", ["plain", "text-block", "quoted-json"])
def test_real_long_text_including_data_urls_still_triggers_capacity(shape):
    data_url = "data:image/png;base64," + "A" * 400_000
    content = data_url if shape == "plain" else (
        [{"type": "text", "text": data_url}] if shape == "text-block" else
        json.dumps({"type": "image_url", "image_url": {"url": data_url}})
    )
    messages = [{"role": "user", "content": content}]
    provider = OpenAICompatProvider(api_key="test-only", model="deepseek-flash", context_window=131_072)
    with pytest.raises(LLMError, match="上下文预算"):
        provider._body(messages, [], False)
    assert RequestContextBudget(131_072, model="deepseek-flash").under_pressure(messages)


def test_image_shaped_tool_schema_is_priced_as_text():
    tools = [{"name": "example", "parameters": {"default": image_message()["content"]}}]
    provider = OpenAICompatProvider(api_key="test-only", model="deepseek-flash", context_window=131_072)
    with pytest.raises(LLMError, match="上下文预算"):
        provider._body([{"role": "user", "content": "hello"}], tools, False)


def test_same_length_different_image_invalidates_usage_anchor_without_retaining_bytes():
    original = [image_message()]
    later = original + [{"role": "assistant", "content": "I see the image."}]
    budget = RequestContextBudget(131_072, model="deepseek-flash")
    raw_original, raw_later = budget.estimate_input_tokens(original), budget.estimate_input_tokens(later)
    assert budget.observe_usage(original, 37)
    assert budget.estimate_input_tokens(later) == 37 + raw_later - raw_original
    changed = [image_message(value="B"), later[-1]]
    assert budget.estimate_input_tokens(changed) == raw_later
    assert "data:image" not in repr(vars(budget))
    assert "A" * 100 not in repr(vars(budget))


def test_estimate_fingerprints_image_bytes_only_when_needed_for_usage_anchor(monkeypatch):
    image = image_message(size=10)
    image_url = image["content"][-1]["image_url"]["url"]
    original_json = budget_module._canonical_json
    serialized_images = []

    def record_images(value):
        serialized = original_json(value)
        if image_url in serialized:
            serialized_images.append(serialized)
        return serialized

    monkeypatch.setattr(budget_module, "_canonical_json", record_images)
    budget = RequestContextBudget(131_072, model="deepseek-flash")
    user = {"role": "user", "content": "Review the attachment."}
    messages = [user, image]
    budget.estimate_input_tokens(messages)
    assert budget.observe_usage([user], 500)
    budget.estimate_input_tokens(messages)
    assert serialized_images == []
    assert budget.observe_usage(messages, 700)
    assert budget.estimate_input_tokens(messages) == 700
    assert len(serialized_images) == 2


def test_compaction_keeps_multimodal_blocks_atomic_and_does_not_mutate_sources():
    image = image_message(role="tool")
    image["tool_call_id"] = "image"
    group = [image, {"role": "tool", "tool_call_id": "text", "content": "evidence " * 4000}]
    original = deepcopy(group)
    fitted = _fit_latest_group(group, message_size_chars(image) + 1000)
    assert fitted[0] == image
    assert fitted[0]["content"] is image["content"]
    assert len(fitted[1]["content"]) < len(group[1]["content"])
    assert prune_old_tool_results(group, max_keep_chars=20)[0] == image
    assert _fit_latest_group([image], message_size_chars(image) - 1) == []
    assert group == original


def test_compaction_never_quotes_image_bytes_into_history_summary():
    old_image = image_message(role="assistant")
    messages = [{"role": "user", "content": "task"}, old_image,
                {"role": "assistant", "content": "recent text evidence"}]
    fitted = compact_messages(messages, 2000)
    assert old_image not in fitted
    assert any("历史压缩摘录" in message.get("content", "") for message in fitted)
    assert "data:image" not in json.dumps(fitted)
    assert "A" * 50 not in json.dumps(fitted)


def test_pinned_multimodal_user_input_is_preserved_even_over_soft_limit():
    message = image_message()
    assert compact_messages([message], 10) == [message]


def test_image_cost_is_independent_of_encoding_length_and_remote_url():
    small, large, remote = image_message(size=4), image_message(), image_message()
    remote["content"][-1]["image_url"]["url"] = "https://example.invalid/image.png"
    for model, expected in (("deepseek-flash", 1024), ("deepseek-v4-flash", 1024), ("custom", 8192)):
        assert image_tokens_for_model(model) == expected
        assert estimate_message_tokens(small, model=model) == estimate_message_tokens(large, model=model)
        assert estimate_message_tokens(small, model=model) == estimate_message_tokens(remote, model=model)
