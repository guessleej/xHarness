import json

import pytest

from xharness.llm import make_adapter
from xharness.llm_anthropic import FALLBACK_BETA, REFUSAL_NOTE, AnthropicAdapter


class Stream:
    def __init__(self, events):
        self.lines = [f"data: {json.dumps(event)}\n".encode() for event in events]

    def __iter__(self):
        return iter(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def adapter(model="claude-opus-5-5", **extra):
    return make_adapter({"api": "anthropic", "base_url": "https://api.anthropic.com/v1", "model": model,
                         "api_key": "canary", **extra})


def capture(chat, *responses):
    sent = []

    def fake_open(request):
        sent.append(request)
        answer = responses[len(sent) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    chat._open = fake_open
    return sent


TEXT_REPLY = [
    {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "想一下"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "SIG"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "你"}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "好"}},
    {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_file"}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"path":'}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '"a.txt"}'}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 42}},
    {"type": "message_stop"},
]


def test_make_adapter_picks_the_native_api():
    assert isinstance(adapter(), AnthropicAdapter)
    with pytest.raises(ValueError):
        make_adapter({"api": "bedrock", "base_url": "https://x/v1", "model": "m"})


def test_wire_format():
    system, wire = adapter().wire([
        {"role": "system", "content": "你是助理"},
        {"role": "assistant", "content": "先前的回覆"},
        {"role": "user", "content": "讀 a 和 b"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "name": "read_file", "arguments": '{"path": "a"}'},
            {"id": "t2", "name": "read_file", "arguments": "not json"}]},
        {"role": "tool", "tool_call_id": "t1", "content": "A"},
        {"role": "tool", "tool_call_id": "t2", "content": "B"},
        {"role": "system", "content": "對話已整理"},
    ])
    assert system == "你是助理"
    assert wire[0] == {"role": "user", "content": "(continue)"}
    assert wire[3]["content"][0] == {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "a"}}
    assert wire[3]["content"][1]["input"] == {}
    assert [b["tool_use_id"] for b in wire[4]["content"]] == ["t1", "t2"]
    assert wire[5] == {"role": "user", "content": "System note: 對話已整理"}


def test_stream_parses_text_tools_thinking_and_usage():
    chat = adapter()
    sent = capture(chat, Stream(TEXT_REPLY))
    shown = []
    turn = chat.stream([{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}],
                       [{"name": "read_file", "description": "d", "parameters": {"type": "object"}}], shown.append)
    assert turn.content == "你好" and "".join(shown) == "你好"
    assert turn.tool_calls == [{"id": "toolu_1", "name": "read_file", "arguments": '{"path":"a.txt"}'}]
    assert (turn.usage.prompt_tokens, turn.usage.completion_tokens) == (100, 42)
    assert turn.blocks[0] == {"type": "thinking", "thinking": "想一下", "signature": "SIG"}
    assert turn.blocks[2] == {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.txt"}}
    request = sent[0]
    body = json.loads(request.data)
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "canary" and request.get_header("Authorization") is None
    assert FALLBACK_BETA in request.get_header("Anthropic-beta")
    assert body["system"] == "S" and body["cache_control"] == {"type": "ephemeral"} and body["fallbacks"] == "default"
    assert "temperature" not in body and body["tools"][0]["input_schema"] == {"type": "object"}


def test_models_without_fallback_do_not_send_it():
    chat = adapter("claude-haiku-5-5")
    sent = capture(chat, Stream(TEXT_REPLY))
    chat.stream([{"role": "user", "content": "hi"}], [])
    assert "fallbacks" not in json.loads(sent[0].data) and sent[0].get_header("Anthropic-beta") is None


def test_replayed_thinking_is_dropped_once_when_its_signature_no_longer_matches():
    chat = adapter()
    sent = capture(chat, RuntimeError("LLM request failed: 400 invalid signature in thinking block"), Stream(TEXT_REPLY))
    history = [{"role": "user", "content": "hi"},
               {"role": "assistant", "content": "x", "blocks": [{"type": "thinking", "thinking": "t", "signature": "S"},
                                                                {"type": "text", "text": "x"}]},
               {"role": "user", "content": "again"}]
    chat.stream(history, [])
    first, second = (json.loads(r.data)["messages"][1]["content"] for r in sent)
    assert [b["type"] for b in first] == ["thinking", "text"] and [b["type"] for b in second] == ["text"]


def test_other_errors_are_not_retried():
    chat = adapter()
    capture(chat, RuntimeError("LLM request failed: 401 Unauthorized"))
    with pytest.raises(RuntimeError, match="401"):
        chat.stream([{"role": "user", "content": "hi"}], [])


def test_refusal_and_fallback():
    chat = adapter()
    capture(chat, Stream([
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "r", "signature": "S"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "fallback", "model": "claude-opus-5"}},
        {"type": "content_block_start", "index": 2, "content_block": {"type": "text", "text": "部分"}},
        {"type": "message_delta", "delta": {"stop_reason": "refusal"}},
    ]))
    turn = chat.stream([{"role": "user", "content": "hi"}], [])
    assert turn.content == f"部分\n{REFUSAL_NOTE}"
    assert [b["type"] for b in turn.blocks] == ["text"]


def test_a_stream_error_event_raises():
    chat = adapter()
    capture(chat, Stream([{"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}]))
    with pytest.raises(RuntimeError, match="overloaded"):
        chat.stream([{"role": "user", "content": "hi"}], [])
