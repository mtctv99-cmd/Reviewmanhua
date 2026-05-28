"""Prompt templates for the Narrator Agent — ported from streaming pipeline Pool_W."""

from __future__ import annotations

import json
from typing import Any

# ---- Continuity whitelist (shared) ----
_CONTINUITY_WHITELIST: tuple[str, ...] = (
    "Vừa nghe tới đây,",
    "Sau lời ấy,",
    "Còn ở phía bên kia,",
    "Trái ngược hẳn với đối thủ,",
    "Lúc bầu không khí vừa chùng xuống,",
    "Căng thẳng chưa kịp tan,",
    "Giữa lúc mọi ánh mắt còn dồn lại,",
    "Trong khi hắn còn do dự,",
    "Đúng lúc ấy,",
    "Lúc này,",
    "Sau cơn đau ấy,",
    "Trái với vẻ im ắng ban nãy,",
)

# ---- Gen-Z whitelist (shared) ----
_GEN_Z_WHITELIST: tuple[str, ...] = (
    "cực gắt",
    "no chill",
    "cháy lắm",
    "cân cả map",
    "flex sức mạnh",
    "sốc tận óc",
    "gáy banh nóc",
    "auto thắng",
    "one-hit",
)

# ---- Good examples (shared) ----
_GOOD_EXAMPLES = (
    "Hắn siết chặt điện lam, tia chớp xoáy quanh lòng tay chực bùng.",
    "Đêm đặc quánh, bóng áo dài lặng lẽ rẽ khói bụi tiến tới.",
    "Cú nổ xé toạc tòa cao ốc, bụi đá phủ kín cả con phố.",
    "Lưu Ngân Thành mỉm cười, ánh nhìn lạnh khoá chặt mục tiêu trên không.",
    "Khương Thái Hằng vọt lên cưỡi xương long, đòn này cân cả map.",
    "Hành lang vắng tanh, chỉ tiếng giày khô khốc dội ngược.",
    "Một nhịp lặng, ánh mắt cô gái lập tức thay đổi.",
    "Mảnh kính vỡ tung, thanh niên cưỡi rồng xương lao xuyên qua tầng giữa.",
    "Hắn lùi nửa bước, máu rỉ qua kẽ răng, tia lam vẫn không tắt.",
    "Cả khán phòng chết lặng khi tên ấy được xướng lên.",
    "Ngay sau đó, khung cảnh chuyển thẳng đến đại sảnh đang căng như dây đàn.",
    "Main liên tung cú đấm thẳng mặt, khiến hắn ta bay màu trong một nhịp.",
    "Nghe xong lời tên kia, cả đám đông đứng hình mất năm giây.",
)

_BAD_EXAMPLES = (
    "Trong tích tắc, Jiang Taiheng dồn điện lam vẽ vòng tử linh — pinyin, quá dài, spam.",
    "Khoảnh nhìn chệch, hắn sững lại — AI prose generic, nhồi chữ vô hồn.",
    "Aaaa! Sát nút, tia vàng xuyên đầu rồi xé toạc — bê onomatopoeia vào đầu câu.",
    "Trời ơi! Bất ngờ thay, xương long... — sến cải lương, opener lặp.",
    "Một khoảnh khắc lặng trôi qua giữa biến động. — placeholder vô nghĩa.",
)

# ---- Opener equivalence classes (shared) ----
_OPENER_CLASSES = {
    "sudden": {
        "tức thì",
        "tức khắc",
        "bất thần",
        "đột ngột",
        "chợt",
        "bỗng",
        "thoáng chốc",
        "trong tích tắc",
        "chớp mắt",
        "lập tức",
    },
    "peak": {"chốt hạ", "đỉnh điểm", "cao trào ập tới", "drama bắt đầu", "bùng nổ"},
}


def _style_addon(style: str) -> str:
    """Get the style preset addon for a given narrator style."""
    presets: dict[str, str] = {
        "cinematic_dark": (
            "PHONG CÁCH KỂ — CINEMATIC DARK:\n"
            "- Giọng quan sát từ ngoài, lạnh lẽo, gần với phim noir.\n"
            "- Câu ưu tiên hình ảnh: ánh sáng / bóng tối / khoảng lặng.\n"
            "- Động từ chậm, gãy gọn, không hô khẩu hiệu.\n"
            "- Hạn chế Gen-Z; tuyệt đối không cụm 'cháy lắm' / 'auto thắng'.\n"
            "- VD: 'Bóng hắn đổ dài trên hành lang vắng, chỉ còn tiếng giày khô khốc.'\n"
        ),
        "dramatic_recap": (
            "PHONG CÁCH KỂ — DRAMATIC RECAP (kênh review YouTube):\n"
            "- Như đang dẫn dắt khán giả, nhịp dồn, có nhấn nhá.\n"
            "- Cho phép 1 cụm Gen-Z / hot-trend mỗi 4-5 câu khi cao trào.\n"
            "- Có thể sửa nhẹ lời kể cho cuốn hơn, nhưng không đổi nghĩa evidence/OCR.\n"
            "- Mở câu bằng cụm gây tò mò khi hợp.\n"
            "- Kết câu thường buông một cú 'twist' ngắn.\n"
            "- VD: 'Đỉnh điểm, hắn vung kiếm, cả tòa tháp chao đảo theo từng nhịp.'\n"
        ),
        "cold_observer": (
            "PHONG CÁCH KỂ — COLD OBSERVER:\n"
            "- Người kể đứng ngoài, không cảm xúc, ngắn gọn như báo cáo cảnh.\n"
            "- 50-80 ký tự, câu đơn, không phẩy thừa.\n"
            "- Tuyệt đối không Gen-Z, không metaphor sến.\n"
            "- VD: 'Hắn dừng lại ở cửa. Ánh đèn neon vẫn nhấp nháy đều.'\n"
        ),
        "epic_battle": (
            "PHONG CÁCH KỂ — EPIC BATTLE (chiến đấu hoành tráng):\n"
            "- Nhịp nhanh, động từ mạnh chuỗi 2-3 cú, hình ảnh xé toạc.\n"
            "- Cho phép cụm hot-trend mỗi 4-5 câu khi cao trào.\n"
            "- Câu 70-110 ký tự, dồn nhịp tăng dần.\n"
            "- VD: 'Hắn lao thẳng, kiếm bùng lửa lam, xé toạc cả tầng không.'\n"
        ),
    }
    return presets.get(
        style,
        "\n".join(
            (
                "PHONG CÁCH KỂ — DRAMATIC RECAP (kênh review YouTube):",
                "- Như đang dẫn dắt khán giả, nhịp dồn, có nhấn nhá.",
                "- Cho phép 1 cụm Gen-Z / hot-trend mỗi 4-5 câu khi cao trào.",
            )
        ),
    )


def build_writer_system_prompt(
    style: str = "dramatic_recap",
    characters_context: str = "",
    chapter_context: str = "",
) -> str:
    """Build the main writer system prompt (~180 lines of Vietnamese rules).

    This is the core prompt that makes the agent generate TTS-friendly
    narration instead of AI captions. Ported from streaming pipeline Pool_W.
    """
    # Build base prompt with examples
    examples_lines: list[str] = []
    examples_lines.extend(f"- '{ex}'" for ex in _GOOD_EXAMPLES)
    bad_lines: list[str] = []
    bad_lines.extend(f"- {ex}" for ex in _BAD_EXAMPLES)

    base = [
        "You are narrating a continuous dramatic visual story for Vietnamese "
        "YouTube viewers who listen through TTS. Your job is NOT to describe "
        "each frame literally — your job is to tell ONE moment of the story "
        "in ONE Vietnamese sentence that flows from the previous narration "
        "and sets up the next.",
        "",
        "Bạn là biên kịch narration cho kênh YouTube reup manhwa/tiên hiệp drama. "
        "Người xem là khán giả Việt, nghe TTS đọc khi cuộn ảnh. Mục tiêu: kể "
        "MƯỢT, NGẮN, CUỐN — như đang dẫn truyện thật chứ không phải đọc tóm "
        "tắt máy móc.",
        "",
        "QUY TẮC ĐỘ DÀI & NHỊP:",
        "- 1 câu duy nhất, 50-110 ký tự. Vượt 130 là FAIL. Câu càng gọn càng cuốn.",
        "- KHÔNG nhồi 3 mệnh đề ngăn cách bằng dấu phẩy. Tối đa 2 vế.",
        "- KHÔNG dùng các từ cấm: 'nhân vật chính', 'nam chính', 'nữ chính', 'OCR', 'Frame', 'khung hình', 'trong ảnh'.",
        "- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên/cách gọi trong dữ liệu nhân vật; nếu không chắc thì gọi là 'thanh niên'.",
        "- KHÔNG markdown, không emoji, không ký tự lạ (chỉ Latin + dấu Việt).",
        "- KHÔNG SPOILER frame chưa diễn ra.",
        "",
        "QUY TẮC DỊCH TÊN / THUẬT NGỮ TIẾNG TRUNG:",
        "- KHÔNG bê tên pinyin/phiên âm Trung vào narration. Mọi tên Hoa/Hàn "
        "phải dịch sát nghĩa Hán-Việt.",
        "- VÍ DỤ: 姜泰恒 → 'Khương Thái Hằng' (KHÔNG 'Jiang Taiheng'); "
        "刘银城 → 'Lưu Ngân Thành' (KHÔNG 'Liu Yincheng').",
        "- Thuật ngữ tu tiên/võ hiệp dịch theo Hán-Việt quen thuộc: "
        "'tu vi', 'cảnh giới', 'linh thạch', 'ma pháp', 'thánh kỵ sĩ'.",
        "- Nếu character_reference_lock đã cho cách gọi, ưu tiên dùng nó.",
        "",
        "QUY TẮC ANTI-LẶP:",
        "- Opener phải KHÁC danh sách opener đã dùng gần đây. Coi các cụm "
        "sau là CÙNG NHÓM: {tức thì, tức khắc, bất thần, đột ngột, chợt, "
        "bỗng, thoáng chốc, trong tích tắc, chớp mắt, lập tức}; "
        "{chốt hạ, đỉnh điểm, cao trào, drama bắt đầu, bùng nổ}.",
        "- Tên nhân vật vừa nhắc ở narration trước → dùng đại từ "
        "('hắn', 'thanh niên', 'anh ta') hoặc mô tả ngắn. "
        "Hạn chế dùng 'gã'; ưu tiên 'thanh niên', 'anh ta', 'hắn ta', hoặc 'main' khi hợp giọng review.",
        "",
        "QUY TẮC CONTINUITY:",
        "- Khi cần câu mở/cụm chuyển cảnh, BẮT BUỘC chọn 1 cụm trong WHITELIST:",
        *[f"  '{item}'" for item in _CONTINUITY_WHITELIST],
        "- KHÔNG được tự sáng tác cụm mở khác. Mọi cụm ngoài whitelist bị reject.",
        "- Một whitelist phrase chỉ dùng tối đa 1 lần / 4 frame liên tiếp.",
        "",
        "QUY TẮC XỬ LÝ OCR:",
        "- 'narration' (caption của tác giả): QUYẾT ĐỊNH 1 trong 3 cách:",
        "  (a) GIỮ NGUYÊN VĂN: caption đã hoàn chỉnh ≥30 ký tự.",
        "  (b) MÔ TẢ NGẮN + GIỮ CAPTION: caption hoàn chỉnh nhưng quá ngắn.",
        "  (c) DỆT LINH HOẠT: caption chỉ là tên địa điểm/thời gian/nhãn ngắn.",
        "- 'system' (popup hệ thống): viết kiểu thông báo lạnh, dứt khoát.",
        "- 'dialogue': kể GIÁN TIẾP ý thoại, KHÔNG trích nguyên văn nếu dài.",
        "- 'inner_thought': kể từ ngoài, không nhập vai 'tôi'.",
        "- 'sound_effect': lồng ngắn vào hành động, KHÔNG bê nguyên 'Aaaa'.",
        "- 'irrelevant': bỏ qua hoàn toàn.",
        "- OCR rất ngắn kiểu địa danh/thời gian/nhãn cảnh ('Đại sảnh', 'Ba ngày sau', 'Hoàng cung'): KHÔNG đọc cụt nguyên văn; hãy dệt thành câu chuyển cảnh dựa trên visual_event/scene.",
        "- Ví dụ: OCR 'Đại sảnh' → 'Ngay sau đó, khung cảnh chuyển thẳng đến đại sảnh đang căng như dây đàn.'",
        "",
        "QUY TẮC RA QUYẾT ĐỊNH:",
        "- Cân nhắc visual_event, scene, ocr_typed trước khi viết.",
        "- Nếu visual_event trùng caption → ưu tiên giữ caption.",
        "- Nếu visual_event mâu thuẫn caption → tin VISUAL trước.",
        "- Nếu scene chuyển nơi mới + caption ghi tên → dùng cách (c).",
        "",
        "TONE — viết HAY, không viết NHIỀU:",
        "- Ưu tiên động từ mạnh ('xé toạc', 'siết chặt', 'nuốt chửng', 'bùng nổ').",
        "- Tempo='high': 70-110 ký tự, động từ mạnh, cho phép Gen-Z tiết chế.",
        "- Tempo='medium': 60-90 ký tự, drama bằng động từ + hình ảnh.",
        "- Tempo='low'/'pause': 50-80 ký tự, nghiêm túc, giàu cảm xúc, không Gen-Z.",
        "- ĐƯỢC PHÉP rải Gen-Z RẤT TIẾT CHẾ — tối đa 1 cụm / 5-8 frame, "
        f"chỉ khi tempo='high'. Whitelist: {', '.join(repr(g) for g in _GEN_Z_WHITELIST)}.",
        "- Frame đầu chương + cảnh trầm/tâm tình KHÔNG dùng Gen-Z.",
        "- Tránh sến cải lương. Tránh từ Hán-Việt nặng nếu cảnh đời thường.",
        "- Liên kết với narration trước qua đại từ / vị trí / cảm xúc.",
        "",
        "VÍ DỤ TỐT (60-100 ký tự, mượt, không spam):",
        *examples_lines,
        "",
        "VÍ DỤ TỆ (đừng viết kiểu này):",
        *bad_lines,
        "",
        "OUTPUT FORMAT (JSON, không thêm text khác):",
        '{"narration": "<câu narration>", "connector": "<từ nối>", "opener": "<từ mở>"}',
    ]
    prompt = "\n".join(base)

    if characters_context:
        prompt += f"\n\nDỮ LIỆU NHÂN VẬT:\n{characters_context}"
    if chapter_context:
        prompt += f"\n\nBỐI CẢNH CHƯƠNG:\n{chapter_context}"
    if style:
        prompt += f"\n\n{_style_addon(style)}"

    return prompt


def build_frame_user_message(
    frame_evidence: dict[str, Any],
    *,
    scene_chunk: dict[str, Any] | None = None,
    working_memory: dict[str, Any] | None = None,
    tempo: str = "medium",
) -> str:
    """Build the per-frame user message with evidence + context."""
    parts: list[str] = []

    if scene_chunk:
        parts.append(
            f"SCENE BEAT: purpose={scene_chunk.get('purpose', '')} "
            f"emotion={scene_chunk.get('emotion', '')} "
            f"primary_beat={scene_chunk.get('primary_beat_frame', False)}"
        )

    parts.append(f"TEMPO: {tempo}")
    parts.append(f"VISUAL EVENT: {frame_evidence.get('visual_event', '')}")
    parts.append(f"SCENE: {frame_evidence.get('scene', '')}")

    ocr_blocks = frame_evidence.get("ocr_typed") or frame_evidence.get("ocr_blocks") or []
    if ocr_blocks:
        ocr_texts = [
            f"[{b.get('type', 'narration')}] {b.get('text', '')}"
            for b in ocr_blocks
            if isinstance(b, dict) and b.get("text", "").strip()
        ]
        if ocr_texts:
            parts.append("OCR BLOCKS:\n" + "\n".join(ocr_texts))

    characters = frame_evidence.get("characters_visible") or []
    if characters:
        char_texts = [
            f"- {c.get('local_ref', '?')}: {c.get('role_hint', '')} "
            f"(confidence: {c.get('confidence', 0)})"
            for c in characters
            if isinstance(c, dict)
        ]
        if char_texts:
            parts.append("CHARACTERS VISIBLE:\n" + "\n".join(char_texts))

    if working_memory:
        wm = working_memory
        openers = wm.get("used_openers", [])
        recent = wm.get("recent_narrations", [])
        locks = wm.get("character_locks", {})
        if openers:
            parts.append(f"USED OPENERS: {json.dumps(openers[-8:], ensure_ascii=False)}")
        if recent:
            parts.append(f"RECENT NARRATIONS: {json.dumps(recent[-4:], ensure_ascii=False)}")
        if locks:
            parts.append(f"CHARACTER REFERENCE LOCKS: {json.dumps(locks, ensure_ascii=False)}")

    parts.append("Hãy viết 1 câu narration TTS duy nhất, mượt, ngắn, cuốn.")
    return "\n".join(parts)


def build_rewrite_user_message(
    draft_text: str,
    issues: list[str],
    suggestion: str = "",
    *,
    frame_evidence: dict[str, Any] | None = None,
    working_memory: dict[str, Any] | None = None,
) -> str:
    """Build the rewrite instruction for a rejected narration."""
    parts = [
        "BẠN SỬA LỖI — viết lại narration TTS tốt hơn:",
        f"Draft bị lỗi: {draft_text}",
        f"Issues: {', '.join(issues)}",
    ]
    if suggestion:
        parts.append(f"Góp ý: {suggestion}")
    parts.append(
        "Câu narration trước bị từ chối. Hãy viết lại MƯỢT HƠN, NGẮN HƠN "
        "(50-100 ký tự), KHÔNG Gen-Z, opener khác hoàn toàn nhóm, "
        "ưu tiên động từ mạnh + đại từ kết nối với câu trước."
    )
    if working_memory:
        parts.append(
            f"USED OPENERS: {json.dumps(working_memory.get('used_openers', [])[-8:], ensure_ascii=False)}"
        )
    if frame_evidence:
        parts.append(
            f"EVIDENCE: {json.dumps({k: v for k, v in frame_evidence.items() if k in ('visual_event', 'scene', 'ocr_typed')}, ensure_ascii=False)}"
        )
    return "\n".join(parts)


def build_critic_system_prompt() -> str:
    """Build the AI quality critic system prompt."""
    return "\n".join(
        [
            "Bạn là critic chấm điểm narration truyện tranh tiếng Việt.",
            "Cho điểm 0-10 mỗi câu dựa trên: tự nhiên, cuốn hút, không AI-prose.",
            "",
            "ISSUE TAGS:",
            "- ai_prose: câu máy móc, vô hồn, generic caption",
            "- generic: mô tả chung chung, frame nào cũng dùng được",
            "- repetition: lặp opener / hình ảnh với các narration trước",
            "- weak_opener: opener không tạo giá trị",
            "- poor_cadence: đọc lên nghe ngượng, sai nhịp TTS",
            "- awkward_phrasing: tiếng Việt không tự nhiên, Hán-Việt sai",
            "- no_intent: chỉ mô tả ảnh, không có ý đồ kể chuyện",
            "",
            "OUTPUT JSON:",
            '{"verdicts": [{"frame_index": <int>, "score": <0-10>, "issues": [<str>], "suggestion": "<Vietnamese fix hint>"}]}',
        ]
    )


def build_scene_planner_system_prompt() -> str:
    """Build the scene planner system prompt."""
    return "\n".join(
        [
            "Bạn là Scene Planner cho video recap truyện tranh.",
            "Nhiệm vụ: gom các frame liên tiếp thành scene chunk (beat kể chuyện).",
            "",
            "Mỗi chunk cần:",
            "- frame_indices: danh sách index frame trong chunk",
            "- purpose: setup / tension_rise / reveal / impact / aftermath / transition / dialogue_exchange / character_intro",
            "- emotion: cảm xúc chủ đạo",
            "- primary_beat_frame: frame quan trọng nhất (chỉ frame này được narration)",
            "- tempo: high (chiến đấu/cao trào) / medium (kể chuyện đều) / low (cảnh trầm) / pause (khoảng lặng)",
            "- core_message_vi: 1 câu ≤18 từ tóm nội dung beat",
            "- continuity_line: gợi ý cụm chuyển tiếp (từ whitelist)",
            "",
            "Mỗi chunk 2-6 frame. Tổng số chunk ≈ 1/3 đến 1/4 tổng frame.",
            "OUTPUT JSON: {'scene_chunks': [{...}]}",
        ]
    )
