from app_backend.services.story_agent._narration_postprocess import postprocess_narration


def test_postprocess_removes_repeated_opening():
    result = postprocess_narration(
        text='Dương Trần siết chặt tay, Dương Trần siết chặt tay rồi hỏi: "Bây giờ ta nên làm gì?"',
        summary_payload={"speaker": "Dương Trần", "speech_type": "quote"},
        context_packet={},
        recent_narrations=[],
        known_names=["Dương Trần"],
        max_chars=180,
    )
    assert result["text_tts"].count("Dương Trần siết chặt tay") == 1
    assert "dedupe" in result["fixes"]


def test_postprocess_does_not_break_quotes():
    result = postprocess_narration(
        text='Dương Trần sốt ruột hỏi: "Sư thúc tổ, bây giờ ta nên làm gì?"',
        summary_payload={"speaker": "Dương Trần", "speech_type": "quote"},
        context_packet={},
        recent_narrations=[],
        known_names=["Dương Trần"],
        max_chars=80,
    )
    assert result["text_tts"].endswith('?"')
    assert result["text_tts"].count('"') == 2


def test_postprocess_removes_recent_repeated_opener():
    result = postprocess_narration(
        text="Dương Trần siết chặt tay rồi phóng về phía cổng đá.",
        summary_payload={"speaker": "Dương Trần", "speech_type": "action"},
        context_packet={},
        recent_narrations=["Dương Trần siết chặt tay khi linh lực bùng lên."],
        known_names=["Dương Trần"],
        max_chars=180,
    )
    assert not result["text_tts"].startswith("Dương Trần siết chặt tay")
    assert "recent_opener" in result["fixes"]


def test_postprocess_removes_technical_tokens():
    result = postprocess_narration(
        text="Trong ảnh OCR cho thấy Dương Trần đang lùi lại.",
        summary_payload={"speaker": "Dương Trần", "speech_type": "action"},
        context_packet={},
        recent_narrations=[],
        known_names=["Dương Trần"],
        max_chars=180,
    )
    assert "OCR" not in result["text_tts"]
    assert "trong ảnh" not in result["text_tts"].lower()
    assert "technical_token" in result["fixes"]


def test_postprocess_removes_provider_prefix():
    result = postprocess_narration(
        text="Generating response\nDòng năng lượng dồn tụ trong tay hắn bùng lên dữ dội.",
        summary_payload={"speech_type": "action"},
        context_packet={},
        recent_narrations=[],
        known_names=[],
        max_chars=180,
    )
    assert result["text_tts"] == "Dòng năng lượng dồn tụ trong tay hắn bùng lên dữ dội."
    assert "provider_prefix" in result["fixes"]


def test_postprocess_restores_required_ocr_quote():
    result = postprocess_narration(
        text='Gã canh giữ gầm lên đe dọa: "Im đi! Ngươi con yêu nữ này!"',
        summary_payload={"speech_type": "quote"},
        context_packet={
            "ocr_blocks": [
                {
                    "type": "dialogue",
                    "importance": "high",
                    "translated_text": "Im miệng! Đồ yêu nữ!",
                }
            ]
        },
        recent_narrations=[],
        known_names=[],
        max_chars=180,
    )

    assert result["text_tts"] == 'Gã canh giữ gầm lên đe dọa: "Im miệng! Đồ yêu nữ!"'
    assert "restored_required_ocr_quote" in result["fixes"]
