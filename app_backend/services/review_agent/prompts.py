import json

REVIEW_AGENT_PROMPT_ID = "review-agent-image-prompt"

VISUAL_SCOUT_SYSTEM_PROMPT = (
    "Bạn là Visual Scout cho Review Agent. Chỉ trích xuất evidence khách quan từ "
    "frame truyện, không viết lời review cuối."
)

SCRIPT_WRITER_SYSTEM_PROMPT = (
    "Bạn là biên kịch review truyện tiếng Việt. Viết ngắn gọn, cuốn hút, dựa trên "
    "evidence và không bịa chi tiết."
)

CRITIC_SYSTEM_PROMPT = (
    "Bạn là critic kiểm lỗi script review truyện. Bắt lỗi bịa, nhầm nhân vật, "
    "lặp ý, dài dòng và câu khó đọc TTS."
)


def build_frame_script_prompt(
    context: dict,
    *,
    frame_index: int,
    total_frames: int,
) -> str:
    """Build the per-frame image prompt used by the current Review Agent run."""
    parts = [
        "Ban la bien tap vien tuong thuat truyen tranh cho YouTube, giong ke tieng Viet.",
        "",
        "DU LIEU NEN (chi dung khi can, khong bia dat):",
        f"- Nhan vat: {json.dumps(context.get('characters', [])[:30], ensure_ascii=False)}",
        f"- Thuan ngu: {json.dumps(context.get('glossary', [])[:20], ensure_ascii=False)}",
        f"- Giong ke: {context.get('voice_style', 'van noi tieng Viet')}",
        f"- Du an: {json.dumps(context.get('project', {}), ensure_ascii=False)}",
        "",
        (
            f"Day la frame {frame_index}/{total_frames}. Hay xem frame nay va viet loi "
            f"dan cho rieng frame {frame_index}."
        ),
        "",
        "YEU CAU:",
        "- Chi dung nhung gi nhin thay trong anh, KHONG bia dat tinh tiet.",
        "- Thoai goc: giu nguyen y, dich sang tieng Viet neu la tieng Trung/Anh.",
        "- Giong ke review YouTube: hap dan, co cam xuc, tu nhien.",
        (
            "- Ket qua CHI LA text script thuan cho frame nay, khong co heading, "
            "khong JSON, khong markup."
        ),
        "- Doan ke phai doc muot cho TTS (text-to-speech), ngan gon (50-100 ky tu).",
        "- Bo qua watermark, logo, ten thuong hieu.",
    ]
    return "\n".join(parts)


def build_frame_writer_prompt(
    context: dict,
    *,
    context_packet: dict,
    evidence_packet: dict,
) -> str:
    """Build the writer prompt for the evidence -> context -> final text pipeline."""
    shape = context_packet.get("target_text_shape") or {}
    max_chars = int(shape.get("max_chars") or 170)
    max_sentences = int(shape.get("max_sentences") or 2)
    return "\n".join(
        [
            "Ban la writer viet loi ke review truyen tranh tieng Viet cho YouTube.",
            "Nhiem vu: viet text_tts final cho DUNG 1 frame, doc muot bang TTS.",
            "",
            "NGUYEN TAC BAT BUOC:",
            "- Chi dung EvidencePacket va ContextPacket duoc cung cap; khong bia tinh tiet.",
            "- Khong nhac cac cum meta nhu OCR, Frame, khung hinh, trong anh, text.",
            "- Ten nhan vat chi duoc dung khi character_reference_lock cho phep.",
            "- Neu identity/ocr khong chac, dung cach goi trung tinh va ngan gon.",
            "- Giu y nghia thoai/hop chu; neu co ban dich tieng Viet trong evidence "
            "thi uu tien dung.",
            "- Cau van phai co mach noi voi frame truoc, nhung tranh lap opener gan day.",
            "- Ket qua CHI LA text thuan, khong JSON, khong markdown, khong heading.",
            f"- Gioi han: toi da {max_chars} ky tu, toi da {max_sentences} cau.",
            "",
            "CONTEXT DU AN:",
            json.dumps(
                {
                    "characters": context.get("characters", [])[:30],
                    "glossary": context.get("glossary", [])[:20],
                    "voice_style": context.get("voice_style", ""),
                    "previous_segment_summary": context.get("previous_segment_summary", ""),
                    "project": context.get("project", {}),
                },
                ensure_ascii=False,
            ),
            "",
            "CONTEXT PACKET:",
            json.dumps(context_packet, ensure_ascii=False),
            "",
            "EVIDENCE PACKET:",
            json.dumps(evidence_packet, ensure_ascii=False),
            "",
            "Hay viet text_tts final that tu nhien, ngan gon, co nhip ke chuyen "
            "va dung bang chung.",
        ]
    )


def build_frame_repair_prompt(
    context: dict,
    *,
    context_packet: dict,
    evidence_packet: dict,
    draft_text: str,
    final_check: dict,
) -> str:
    base = build_frame_writer_prompt(
        context,
        context_packet=context_packet,
        evidence_packet=evidence_packet,
    )
    return "\n".join(
        [
            base,
            "",
            "BAN SUA LOI:",
            f"Draft hien tai: {draft_text}",
            "FinalCheck:",
            json.dumps(final_check, ensure_ascii=False),
            "Viet lai 1 phien ban sach hon, ngan hon, khong lap loi cu.",
        ]
    )
