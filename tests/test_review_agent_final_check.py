from app_backend.services.review_agent.final_check import (
    ReviewFinalChecker,
    final_check_to_critic_report,
)


def test_final_check_blocks_must_avoid_and_meta_tokens():
    checker = ReviewFinalChecker()
    result = checker.check(
        text_tts="Trong frame này Lâm Phong đang nhìn OCR rất rõ.",
        context_packet={
            "must_avoid": ["Lâm Phong"],
            "target_text_shape": {"max_chars": 140, "max_sentences": 2},
            "tempo": "medium",
            "frame_role": "action",
        },
    )

    assert result.valid is False
    assert any(code.startswith("must_avoid:Lâm Phong") for code in result.errors)
    assert any(code.startswith("technical_token:") for code in result.errors)
    assert result.repairable is True


def test_final_check_detects_repeated_opener_as_repairable_warning():
    checker = ReviewFinalChecker()
    result = checker.check(
        text_tts="Ngay sau đó, trận chiến bắt đầu căng hơn.",
        context_packet={
            "must_avoid": [],
            "target_text_shape": {"max_chars": 140, "max_sentences": 2},
            "tempo": "medium",
            "frame_role": "action",
        },
        opener_history=["ngay sau đó, trận"],
    )

    assert result.valid is True
    assert result.repairable is True
    assert any(code.startswith("repeated_opener:") for code in result.warnings)
    report = final_check_to_critic_report(result)
    assert report["passed"] is True
    assert report["issues"][0]["type"] == "repeated_opener"


def test_final_check_uses_word_boundary_for_short_must_avoid_names():
    checker = ReviewFinalChecker()
    clean = checker.check(
        text_tts="Anh ta đang bước vào đại sảnh.",
        context_packet={
            "must_avoid": ["An"],
            "target_text_shape": {"max_chars": 140, "max_sentences": 2},
            "tempo": "medium",
            "frame_role": "action",
        },
    )
    blocked = checker.check(
        text_tts="An vừa bước vào đại sảnh.",
        context_packet={
            "must_avoid": ["An"],
            "target_text_shape": {"max_chars": 140, "max_sentences": 2},
            "tempo": "medium",
            "frame_role": "action",
        },
    )

    assert clean.valid is True
    assert not any(code.startswith("must_avoid:") for code in clean.errors)
    assert blocked.valid is False
    assert any(code.startswith("must_avoid:An") for code in blocked.errors)
