from app_backend.services.story_agent._text_utils import (
    _assistant_content_to_text,
    _clean_narration_text,
    _clean_story_text_value,
    _humanize_character_alias,
    _json_loads_safe,
    _json_text_looks_truncated,
    _naturalize_character_reference,
    _salvage_partial_json_object,
)


def test_json_loads_safe_accepts_router_style_json() -> None:
    assert _json_loads_safe('```json\n{"ok": true}\n```', None)["ok"] is True
    assert _json_loads_safe('{"ok": true}\n\nGhi chú ngoài JSON.', None)["ok"] is True
    assert _json_loads_safe('{"text": "dòng một\ndòng hai"}', None)["text"] == (
        "dòng một\ndòng hai"
    )


def test_salvage_partial_json_object_extracts_narration() -> None:
    result = _salvage_partial_json_object(
        '{"narration_text": "Main nhà ta bật dậy", "chapter_line": "Main nhà ta bật dậy"'
    )

    assert result is not None
    assert result["narration_text"] == "Main nhà ta bật dậy"
    assert result["_partial_json_salvage"] is True


def test_json_text_looks_truncated_detects_max_tokens() -> None:
    assert _json_text_looks_truncated('{"a": 1', "max_tokens") is True
    assert _json_text_looks_truncated('{"a": 1}', "stop") is False


def test_clean_story_text_value_strips_labels() -> None:
    assert _clean_story_text_value("Text truyện:  Xin chào  ") == "Xin chào"


def test_clean_narration_text_normalizes_and_strips_meta_labels() -> None:
    assert _clean_narration_text("Khung thoại gợi thanh niên lao tới") == "thanh niên lao tới."


def test_clean_narration_text_avoids_generic_character_reference() -> None:
    assert _clean_narration_text("Nhân vật vừa nhận ra đối phương còn sống") == (
        "Thanh niên vừa nhận ra đối phương còn sống."
    )
    assert _clean_narration_text("Nhân vật nữ lập tức lùi lại") == "Cô ta lập tức lùi lại."
    assert _clean_narration_text("Nhân vật già vẫn đứng chắn trước cửa") == (
        "Ông lão vẫn đứng chắn trước cửa."
    )


def test_clean_narration_text_naturalizes_bare_middle_aged_label() -> None:
    assert _naturalize_character_reference("trung niên mặc áo xám") == ("người đàn ông mặc áo xám")
    assert _clean_narration_text("Trung niên mặc áo xám run rẩy.") == (
        "Người đàn ông mặc áo xám run rẩy."
    )
    assert _clean_narration_text("Người đàn ông trung niên đứng dậy.") == (
        "Người đàn ông đứng dậy."
    )


def test_humanize_character_alias_uses_thanh_nien_for_unknown_colored_human() -> None:
    assert _humanize_character_alias("người tóc xanh") == "thanh niên tóc xanh"


def test_assistant_content_to_text_flattens_nested_content() -> None:
    content = [{"content": {"output_text": "Xin chào"}}, {"text": "thế giới"}]

    assert _assistant_content_to_text(content) == "Xin chào\nthế giới"
