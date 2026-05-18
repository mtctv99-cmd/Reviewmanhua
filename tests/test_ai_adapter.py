"""
Tests for OpenAI compatible adapter functionality.

Tests AI adapter initialization and API calls.
"""

import json
from unittest.mock import MagicMock

import pytest


def test_vision_context_hint_is_rendered_as_json_fence():
    from app_backend.adapters.ai.openai_compatible_adapter import _format_context_hint_for_prompt

    rendered = _format_context_hint_for_prompt(
        json.dumps({"story_name": "test", "locked": True}, ensure_ascii=False)
    )

    assert rendered.startswith("```json\n")
    assert '"story_name": "test"' in rendered
    assert '"locked": true' in rendered
    assert "'locked': True" not in rendered


def test_writer_json_salvage_handles_unescaped_ocr_quote():
    from app_backend.services.story_agent._ai_client import _salvage_writer_json

    raw = 'Generating response {"text_tts":"Cô ta run lên khi tiếng quát vang tới: "Im miệng! Con yêu nữ này!"","used_character_refs":{},"composition_mode":"narration_plus_quote","writer_confidence":"high","reasoning_short":"ok","flags":[]}'

    data = _salvage_writer_json(raw, "writer-m")

    assert data["text_tts"] == 'Cô ta run lên khi tiếng quát vang tới: "Im miệng! Con yêu nữ này!"'
    assert data["composition_mode"] == "narration_plus_quote"
    assert data["writer_confidence"] == "high"
    assert data["_model"] == "writer-m"


def test_repair_chat_json_salvages_unescaped_ocr_quote():
    from app_backend.services.story_agent._ai_client import _chat_json

    class FakeClient:
        def post_json(self, endpoint, payload):
            return {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"text_tts":"Một hộ vệ quát lớn: "Im miệng! Đồ yêu nữ!"","used_character_refs":{},"composition_mode":"narration_plus_quote","writer_confidence":"high","reasoning_short":"ok","flags":[]}'
                        },
                    }
                ]
            }

    logger = MagicMock()
    data = _chat_json(
        runtime={"models": {"repair": "writer-m"}},
        client=FakeClient(),
        logger=logger,
        safe_runtime_int=lambda value, default, min_value, max_value: default,
        tool_name="repair",
        system="return json",
        user_payload={"text": "x"},
    )

    assert data["text_tts"] == 'Một hộ vệ quát lớn: "Im miệng! Đồ yêu nữ!"'
    assert data["_model"] == "writer-m"


def test_unified_vision_stage_pool_metadata_routes_to_copilot():
    from app_backend.services.story_agent._ai_client import _stage_pool_metadata

    runtime = {
        "models": {"unified_vision_analyzer": "vision-m"},
        "narration_pipeline": {
            "browser_visible": True,
            "stage_pools": {
                "vision": {"model": "vision-m", "provider": "copilot"},
            },
        },
    }

    metadata = _stage_pool_metadata(runtime, "unified_vision_analyzer")

    assert metadata == {
        "stage": "vision",
        "pool_key": "narration:vision",
        "provider": "copilot",
        "browser_visible": True,
    }


def test_repair_stage_inherits_copilot_provider_from_writer_model():
    from app_backend.services.story_agent._ai_client import _stage_pool_metadata

    runtime = {
        "models": {"repair": "writer-m"},
        "narration_pipeline": {
            "browser_visible": True,
            "stage_pools": {
                "writer": {"model": "writer-m", "provider": "copilot"},
                "repair": {"model": "", "provider": ""},
            },
        },
    }

    metadata = _stage_pool_metadata(runtime, "repair")

    assert metadata["stage"] == "repair"
    assert metadata["provider"] == "copilot"


def test_openai_client_init():
    """Test OpenAI client initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1", api_key="test-key", timeout_sec=30
    )

    assert client.base_url == "https://api.openai.com/v1"
    assert client.api_key == "test-key"
    assert client.timeout_sec == 30


def test_openai_client_headers():
    """Test OpenAI client headers generation."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="test-key")

    headers = client._headers()
    assert "Authorization" in headers
    assert headers["Authorization"] == "Bearer test-key"
    assert headers["Content-Type"] == "application/json"


def test_endpoint_candidates():
    """Test endpoint candidate generation."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(base_url="https://api.openai.com", api_key="test-key")

    # Test with /v1/ prefix
    candidates = client._endpoint_candidates("/v1/chat/completions")
    assert "/v1/chat/completions" in candidates

    # Test without /v1/ prefix
    candidates = client._endpoint_candidates("/chat/completions")
    assert "/v1/chat/completions" in candidates or "/chat/completions" in candidates


def test_base_has_v1_prefix():
    """Test checking if base URL has /v1 prefix."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    # With /v1
    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="test-key")
    assert client._base_has_v1_prefix() is True

    # Without /v1
    client = OpenAICompatibleClient(base_url="https://api.openai.com", api_key="test-key")
    assert client._base_has_v1_prefix() is False


def test_infer_transport_profile():
    from app_backend.adapters.ai.openai_compatible_adapter import (
        TRANSPORT_PROFILE_GEMINI,
        TRANSPORT_PROFILE_OLLAMA,
        TRANSPORT_PROFILE_OPENAI,
        infer_transport_profile,
    )

    assert (
        infer_transport_profile("https://generativelanguage.googleapis.com")
        == TRANSPORT_PROFILE_GEMINI
    )
    assert (
        infer_transport_profile("https://generativelanguage.googleapis.com/v1beta/openai")
        == TRANSPORT_PROFILE_OPENAI
    )
    assert infer_transport_profile("http://127.0.0.1:11434") == TRANSPORT_PROFILE_OLLAMA
    assert infer_transport_profile("https://openrouter.ai/api/v1") == TRANSPORT_PROFILE_OPENAI


def test_auto_transport_uses_single_inferred_profile():
    from app_backend.adapters.ai.openai_compatible_adapter import (
        TRANSPORT_PROFILE_GEMINI,
        TRANSPORT_PROFILE_OPENAI,
        OpenAICompatibleClient,
    )

    router_client = OpenAICompatibleClient(
        base_url="https://models.inference.ai.azure.com",
        api_key="test-key",
        transport_profile="auto",
    )
    gemini_client = OpenAICompatibleClient(
        base_url="https://generativelanguage.googleapis.com",
        api_key="test-key",
        transport_profile="auto",
    )

    assert router_client._transport_candidates() == [TRANSPORT_PROFILE_OPENAI]
    assert gemini_client._transport_candidates() == [TRANSPORT_PROFILE_GEMINI]


def test_strip_model_prefix_handles_gemini_alias_prefix():
    from app_backend.adapters.ai.openai_compatible_adapter import _strip_model_prefix

    assert _strip_model_prefix("models/gemini-3-flash") == "gemini-3-flash"
    assert _strip_model_prefix("ag/gemini-3-flash") == "gemini-3-flash"
    assert _strip_model_prefix("gemini-3-flash") == "gemini-3-flash"


def test_gemini_generate_content_endpoint_strips_ag_prefix():
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(
        base_url="https://generativelanguage.googleapis.com",
        api_key="test-key",
    )

    assert (
        client._gemini_generate_content_endpoint("ag/gemini-3-flash")
        == "/v1beta/models/gemini-3-flash:generateContent"
    )


def test_gemini_native_maps_json_object_response_format_to_mime_type(monkeypatch):
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    captured = {}
    client = OpenAICompatibleClient(
        base_url="https://generativelanguage.googleapis.com",
        api_key="test-key",
        transport_profile="gemini_native",
    )

    def fake_request_json_with_variants(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": '{"ok": true}'}}]}

    monkeypatch.setattr(client, "_request_json_with_variants", fake_request_json_with_variants)

    client.post_json(
        "/chat/completions",
        {
            "model": "ag/gemini-3-flash",
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": "return json"}],
        },
    )

    assert captured["payload"]["generationConfig"]["responseMimeType"] == "application/json"


def test_json_object_response_format_adds_json_word_hint(monkeypatch):
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    captured = {}
    client = OpenAICompatibleClient(
        base_url="https://router.example/api",
        api_key="test-key",
        transport_profile="openai_compatible",
    )

    def fake_request_json_with_variants(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": '{"ok": true}'}}]}

    monkeypatch.setattr(client, "_request_json_with_variants", fake_request_json_with_variants)

    client.post_json(
        "/chat/completions",
        {
            "model": "gh/gpt-5-mini",
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Bạn là bộ phân tích ảnh."},
                {"role": "user", "content": "Trả về object hợp lệ."},
            ],
        },
    )

    messages = captured["payload"]["messages"]
    assert "JSON object" in messages[0]["content"]


def test_post_json_sends_stage_pool_headers_and_strips_internal_payload(monkeypatch):
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    captured = {}
    client = OpenAICompatibleClient(
        base_url="https://router.example/api",
        api_key="test-key",
        transport_profile="openai_compatible",
    )

    def fake_request_json_with_variants(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": '{"ok": true}'}}]}

    monkeypatch.setattr(client, "_request_json_with_variants", fake_request_json_with_variants)

    client.post_json(
        "/chat/completions",
        {
            "model": "n1",
            "_mk_stage_pool": {
                "stage": "writer",
                "pool_key": "narration:writer",
                "provider": "copilot",
                "browser_visible": False,
            },
            "messages": [{"role": "user", "content": "return json"}],
        },
    )

    assert "_mk_stage_pool" not in captured["payload"]
    assert captured["extra_headers"] == {
        "X-MK-Studio-Stage": "writer",
        "X-MK-Studio-Pool-Key": "narration:writer",
        "X-MK-Studio-Browser-Visible": "0",
        "X-MK-Studio-Stage-Provider": "copilot",
    }


def test_auto_transport_does_not_switch_after_invalid_model_json(monkeypatch):
    import app_backend.adapters.ai.openai_compatible_adapter as adapter
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
    from app_backend.core.ports.ai_ports import AIProviderError

    calls = []

    class _Response:
        status_code = 200
        headers = {"content-type": "text/plain"}
        content = b"model ignored json mode"
        encoding = "utf-8"

    def fake_post(url, **_kwargs):
        calls.append(url)
        return _Response()

    monkeypatch.setattr(adapter.requests, "post", fake_post)
    client = OpenAICompatibleClient(
        base_url="https://router.example/api",
        api_key="test-key",
        transport_profile="auto",
        max_retries=1,
    )

    with pytest.raises(AIProviderError) as exc:
        client.post_json(
            "/chat/completions",
            {
                "model": "ag/gemini-3-flash",
                "messages": [{"role": "user", "content": "return json"}],
            },
        )

    assert exc.value.error_code == "invalid_json"
    assert len(calls) == 1
    assert calls[0].endswith("/v1/chat/completions")


def test_auto_transport_does_not_switch_after_non_retryable_http_error(monkeypatch):
    import app_backend.adapters.ai.openai_compatible_adapter as adapter
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
    from app_backend.core.ports.ai_ports import AIProviderError

    calls = []

    class _Response:
        status_code = 413
        headers = {"content-type": "application/json"}
        content = b'{"error":{"message":"Request Entity Too Large"}}'
        encoding = "utf-8"

    def fake_post(url, **_kwargs):
        calls.append(url)
        return _Response()

    monkeypatch.setattr(adapter.requests, "post", fake_post)
    client = OpenAICompatibleClient(
        base_url="https://router.example/api",
        api_key="test-key",
        transport_profile="auto",
        max_retries=1,
    )

    with pytest.raises(AIProviderError) as exc:
        client.post_json(
            "/chat/completions",
            {
                "model": "gh/gpt-5-mini",
                "messages": [{"role": "user", "content": "return json"}],
            },
        )

    assert exc.value.error_code == "http_413"
    assert len(calls) == 1
    assert calls[0].endswith("/v1/chat/completions")


def test_auto_transport_does_not_switch_after_retryable_http_error(monkeypatch):
    import app_backend.adapters.ai.openai_compatible_adapter as adapter
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
    from app_backend.core.ports.ai_ports import AIProviderError

    calls = []

    class _Response:
        status_code = 429
        headers = {"content-type": "application/json"}
        content = b'{"error":{"message":"Rate limit"}}'
        encoding = "utf-8"

    def fake_post(url, **_kwargs):
        calls.append(url)
        return _Response()

    monkeypatch.setattr(adapter.requests, "post", fake_post)
    client = OpenAICompatibleClient(
        base_url="https://router.example/api",
        api_key="test-key",
        transport_profile="auto",
        max_retries=5,
    )

    with pytest.raises(AIProviderError) as exc:
        client.post_json(
            "/chat/completions",
            {
                "model": "gh/gpt-5-mini",
                "messages": [{"role": "user", "content": "return json"}],
            },
        )

    assert exc.value.error_code == "http_429"
    assert len(calls) == 1
    assert calls[0].endswith("/v1/chat/completions")


def test_endpoint_candidates_for_ollama_models():
    from app_backend.adapters.ai.openai_compatible_adapter import (
        TRANSPORT_PROFILE_OLLAMA,
        OpenAICompatibleClient,
    )

    client = OpenAICompatibleClient(
        base_url="http://127.0.0.1:11434",
        api_key="",
        transport_profile=TRANSPORT_PROFILE_OLLAMA,
    )

    assert client._endpoint_candidates("/models", TRANSPORT_PROFILE_OLLAMA)[0] == "/api/tags"


def test_messages_to_ollama_payload_extracts_inline_images():
    from app_backend.adapters.ai.openai_compatible_adapter import _message_content_to_ollama_payload

    text, images = _message_content_to_ollama_payload(
        [
            {"type": "text", "text": "Xin chao"},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/png;base64,abc123",
                },
            },
        ]
    )

    assert text == "Xin chao"
    assert images == ["abc123"]


def test_text_lang_hint():
    """Test language detection."""
    from app_backend.adapters.ai.openai_compatible_adapter import _text_lang_hint

    # Chinese
    assert _text_lang_hint("你好") == "zh"

    # Japanese
    assert _text_lang_hint("こんにちは") == "ja"

    # Korean
    assert _text_lang_hint("안녕하세요") == "ko"

    # Latin
    assert _text_lang_hint("hello") == "latin"

    # Unknown
    assert _text_lang_hint("123") == "unknown"


def test_normalize_spaces():
    """Test space normalization."""
    from app_backend.adapters.ai.openai_compatible_adapter import _normalize_spaces

    assert _normalize_spaces("hello   world") == "hello world"
    assert _normalize_spaces("  hello  ") == "hello"
    assert _normalize_spaces("hello\nworld") == "hello world"


def test_safe_block_type():
    """Test block type normalization."""
    from app_backend.adapters.ai.openai_compatible_adapter import _safe_block_type

    assert _safe_block_type("speech_bubble") == "speech_bubble"
    assert _safe_block_type("speech-bubble") == "speech_bubble"
    assert _safe_block_type("invalid_type") == "unknown"
    # "Speech Bubble" with space becomes "speech bubble" which is not in allowed set
    assert _safe_block_type("Speech Bubble") == "unknown"


def test_parse_first_json_value_tolerates_extra_data():
    """Model sometimes returns one JSON object then more text — avoid Extra data error."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        _parse_first_json_value,
        _parse_json_object_from_model_text,
    )

    payload = '{"caption": "ok", "needs_human_review": false}\n\n(Giải thích thêm không phải JSON.)'
    obj = _parse_json_object_from_model_text(payload)
    assert obj["caption"] == "ok"
    assert _parse_first_json_value(payload) == obj

    two = '{"a": 1}\n{"b": 2}'
    assert _parse_first_json_value(two) == {"a": 1}


def test_take_max_sentences():
    """Test sentence truncation."""
    from app_backend.adapters.ai.openai_compatible_adapter import _take_max_sentences

    text = "First sentence. Second sentence. Third sentence."
    result = _take_max_sentences(text, max_sentences=2)
    assert "First sentence" in result
    assert "Second sentence" in result
    assert "Third sentence" not in result


def test_normalize_intermediate_scaffold_prefers_context_name_and_cleans_noise():
    from app_backend.adapters.ai.openai_compatible_adapter import (
        _normalize_intermediate_scaffold,
    )
    from app_backend.core.ports.ai_models import (
        ContextPacket,
        ResolvedEntity,
        SummaryInput,
        VisionOutput,
    )

    payload = SummaryInput(
        vision=VisionOutput(
            characters=["thanh niên áo đen"],
            actions=[],
            scene="",
            ocr_text="",
            emotion="",
            objects=[],
            confidence=0.0,
            uncertainty_notes="",
        ),
        session_window=["Dương Trần vẫn giữ im lặng."],
        chapter_rolling_summary="",
        retrieved_docs=[],
        context_packet=ContextPacket(
            panel_id="p1",
            resolved_entities=[
                ResolvedEntity(
                    local_ref="char_1",
                    entity_id="e1",
                    reference_level="proper_name",
                    preferred_ref="Dương Trần",
                )
            ],
        ),
    )

    scaffold = _normalize_intermediate_scaffold(
        payload,
        {
            "speaker_anchor": "hihi Dương Trần",
            "continuity_line": "Haha vừa nghe tới đây,",
            "core_message_vi": "Tiểu tử này còn mạnh hơn Thiên Bá năm đó thật sự quá đáng",
            "speech_type": "quote",
            "carry_name_next": "Dương Trần",
            "tone_hint": "ừm lạnh",
        },
    )

    assert scaffold["speaker_anchor"] == "Dương Trần"
    assert scaffold["continuity_line"].startswith("vừa nghe tới đây")
    assert "haha" not in scaffold["continuity_line"].lower()
    assert len(scaffold["core_message_vi"].split()) <= 18


def test_compose_scaffold_caption_uses_continuity_and_core_message():
    from app_backend.adapters.ai.openai_compatible_adapter import _compose_scaffold_caption

    caption = _compose_scaffold_caption(
        scaffold={
            "speaker_anchor": "Tiêu Huyền",
            "continuity_line": "Vừa nghe tới đây,",
            "core_message_vi": "hắn càng lúc càng dữ dằn",
            "speech_type": "reaction",
            "carry_name_next": "Tiêu Huyền",
            "tone_hint": "",
            "emotion": "lạnh tanh",
        },
        description_text="",
        extracted_text="",
        has_previous_context=True,
    )

    assert "Vừa nghe tới đây" in caption
    assert "Tiêu Huyền" in caption
    assert "hắn càng lúc càng dữ dằn" in caption


def test_vision_adapter_init():
    """Test vision adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleVisionAdapter,
    )

    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="test-key")

    adapter = OpenAICompatibleVisionAdapter(
        client=client, model="gpt-4o-mini", instruction_prompt="Test prompt"
    )

    assert adapter.client == client
    assert adapter.model == "gpt-4o-mini"
    assert adapter.instruction_prompt == "Test prompt"


def test_summary_adapter_init():
    """Test summary adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleSummaryAdapter,
    )

    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="test-key")

    adapter = OpenAICompatibleSummaryAdapter(
        client=client, model="gpt-4o-mini", instruction_prompt="Test prompt"
    )

    assert adapter.client == client
    assert adapter.model == "gpt-4o-mini"
    assert adapter.instruction_prompt == "Test prompt"


def test_summary_adapter_preserves_intermediate_scaffold_metadata():
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleSummaryAdapter
    from app_backend.core.ports.ai_models import SummaryInput, VisionOutput

    class _FakeClient:
        base_url = "https://fake.local/v1"

        def post_json(self, *_args, **_kwargs):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "speaker_anchor": "Tiêu Huyền",
                                    "continuity_line": "Vừa nghe tới đây,",
                                    "core_message_vi": "hắn vẫn lạnh giọng đáp trả",
                                    "speech_type": "quote",
                                    "caption": "Vừa nghe tới đây, Tiêu Huyền lạnh giọng đáp trả.",
                                    "reasoning_short": "ok",
                                    "needs_human_review": False,
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
                "usage": {},
            }

    adapter = OpenAICompatibleSummaryAdapter(
        client=_FakeClient(),
        model="gpt-4o-mini",
    )
    summary, _meta = adapter.summarize(
        SummaryInput(
            vision=VisionOutput(
                characters=[],
                actions=[],
                scene="",
                ocr_text="Ta sẽ không lùi bước.",
                speech_and_narration="Ta sẽ không lùi bước.",
                emotion="",
                objects=[],
                confidence=1.0,
                uncertainty_notes="",
            ),
            session_window=["Khung trước vừa chùng xuống."],
            chapter_rolling_summary="",
            retrieved_docs=[],
        )
    )

    assert summary.caption_packet is not None
    assert (
        summary.caption_packet.metadata["intermediate_scaffold"]["speaker_anchor"] == "Tiêu Huyền"
    )
    assert summary.caption_packet.metadata["intermediate_scaffold"]["speech_type"] == "quote"


def test_embedding_adapter_init():
    """Test embedding adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleEmbeddingAdapter,
    )

    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="test-key")

    adapter = OpenAICompatibleEmbeddingAdapter(client=client, model="text-embedding-3-small")

    assert adapter.client == client
    assert adapter.model == "text-embedding-3-small"


def test_parse_first_json_value_two_objects():
    """Model đôi khi trả hai JSON nối nhau — chỉ lấy object đầu."""
    from app_backend.adapters.ai.openai_compatible_adapter import _parse_first_json_value

    assert _parse_first_json_value('{"a": 1}\n{"b": 2}') == {"a": 1}
    assert _parse_first_json_value('{"x": true} {"y": false}') == {"x": True}


def test_parse_first_json_value_extra_data_json_loads_style():
    """Chuỗi khiến json.loads báo Extra data — vẫn parse được object đầu."""
    from app_backend.adapters.ai.openai_compatible_adapter import _parse_first_json_value

    blob = '{"scene": "ok", "confidence": 0.9}\n{"duplicate": true}'
    with pytest.raises(json.JSONDecodeError):
        json.loads(blob)
    assert _parse_first_json_value(blob)["scene"] == "ok"


def test_parse_http_response_json_dict_extra_data():
    """Body HTTP giống resp.json() báo Extra data — vẫn lấy object OpenAI đầu tiên."""
    from app_backend.adapters.ai.openai_compatible_adapter import _parse_http_response_json_dict

    resp = MagicMock()
    resp.text = '{"choices": [], "id": "x"}\n{"garbage": true}'
    resp.content = resp.text.encode("utf-8")
    assert _parse_http_response_json_dict(resp) == {"choices": [], "id": "x"}


def test_parse_http_response_keeps_fenced_json_inside_message_content():
    """Fence markdown trong content của OpenAI response không phải fence của HTTP body."""
    from app_backend.adapters.ai.openai_compatible_adapter import _parse_http_response_json_dict

    resp = MagicMock()
    resp.headers = {"content-type": "application/json"}
    resp.text = json.dumps(
        {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": '```json\n{"ok": true}\n```',
                    }
                }
            ],
        }
    )
    resp.content = resp.text.encode("utf-8")

    parsed = _parse_http_response_json_dict(resp)

    assert parsed["id"] == "chatcmpl-test"
    assert parsed["choices"][0]["message"]["content"].startswith("```json")


def test_response_text_utf8_decodes_from_content_not_latin1():
    """UTF-8 bytes phải ra đúng tiếng Việt; không phụ thuộc resp.text (Latin-1 fallback)."""
    from app_backend.adapters.ai.openai_compatible_adapter import _response_text_utf8

    resp = MagicMock()
    resp.encoding = "ISO-8859-1"
    resp.content = "Thế giới đã diệt vong.".encode("utf-8")
    resp.text = resp.content.decode("latin-1")  # sai như requests khi không set charset
    assert _response_text_utf8(resp) == "Thế giới đã diệt vong."
