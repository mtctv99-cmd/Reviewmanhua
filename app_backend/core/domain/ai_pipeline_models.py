from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator

# ==========================================
# PHẦN 1: BƯỚC 1 - VISION ANALYZER (Mắt Nhìn)
# ==========================================


class FrameStyle(BaseModel):
    background: Literal["dark", "light", "colored", "transparent", "unknown"]
    border: Literal["solid", "double", "dashed", "none", "unknown"]
    has_tail: bool
    tail_direction: Optional[str] = None


class RawTextBlock(BaseModel):
    block_id: str
    raw_text: str = Field(..., description="Nguyên văn text trong ảnh (CHƯA DỊCH, KHÔNG SUY DIỄN)")
    position: str = Field(
        ..., description="Vị trí trong ảnh: top/middle/bottom + left/center/right"
    )
    frame_shape: Literal[
        "rectangular_box", "speech_bubble", "thought_bubble", "no_frame", "special_frame", "unknown"
    ]
    frame_style: FrameStyle
    font_style: Literal["bold", "italic", "decorative", "normal", "unknown"]


class VisualEntity(BaseModel):
    entity_id: str
    label: str
    entity_type: Literal["human", "monster", "object", "effect", "unknown"]
    action: str
    role_in_frame: Literal[
        "protagonist", "antagonist", "bystander", "threat", "environment", "unknown"
    ]
    is_human_character: bool
    is_main_candidate: bool
    char_id_match: Optional[str] = None
    confidence: float


class VisionOutput(BaseModel):
    """Output của Bước 1 - Chỉ đọc thô và mô tả cảnh, tuyệt đối không dịch thoại"""

    visual_reading: str = Field(..., description="Mô tả bối cảnh, nhân vật, hành động trong frame")
    visual_entities: List[VisualEntity] = Field(default_factory=list)
    raw_text_blocks: List[RawTextBlock] = Field(default_factory=list)


# ==========================================
# PHẦN 2: BƯỚC 2 - TEXT CLASSIFIER (Não Phân Tích & Dịch)
# ==========================================


class ClassifiedTextBlock(BaseModel):
    block_id: str = Field(..., description="ID map đúng với block_id từ VisionOutput")
    translated_text: str = Field(
        ..., description="Text dịch chuẩn sang tiếng Việt văn nói tự nhiên"
    )
    block_type: Literal[
        "narrative_box",
        "system_box",
        "speech_bubble",
        "thought_bubble",
        "sfx",
        "watermark",
        "ambiguous",
    ]
    narration_directive: Literal[
        "use_directly", "embed_as_quote", "read_as_system", "skip", "describe_only"
    ]
    speaker_entity_id: Optional[str] = Field(
        None, description="ID của entity đang phát ngôn (nếu có)"
    )
    classification_basis: Literal["visual", "text", "both"] = Field(
        "both", description="Cơ sở ra quyết định (luôn tin 'text' nếu xung đột)"
    )


class ClassifierOutput(BaseModel):
    """Output của Bước 2 - Các block đã được dịch và gán hướng dẫn (directive) xử lý"""

    classified_text_blocks: List[ClassifiedTextBlock] = Field(default_factory=list)


# ==========================================
# PHẦN 3: BƯỚC 3 - NARRATION WRITER (MC Recap)
# ==========================================


class NarrationOutput(BaseModel):
    """Output cuối cùng cho TTS - Mượt mà, liền mạch, có ngữ cảnh"""

    narration_text: str = Field(
        ..., description="Đoạn văn recap cuối cùng (max 280 ký tự), dùng thẳng cho máy đọc TTS"
    )
    composition_mode: str = Field(
        ..., description="Phương thức trộn: mixed, text_only, visual_only"
    )
    dominant_block_id: Optional[str] = Field(
        None, description="Block_id được dùng làm xương sống (nếu có)"
    )
    chapter_line: str = Field(
        ..., description="Một câu ngắn tóm tắt ý chính của trang (dùng làm summary sau này)"
    )
    tts_risk_flags: List[str] = Field(
        default_factory=list,
        description="Cảnh báo nếu có chữ nước ngoài chưa dịch hoặc dấu câu khó đọc",
    )


ALLOWED_SUMMARY_SPEECH_TYPES = {"quote", "thought", "reaction", "silence", "action"}


class SummaryPayload(BaseModel):
    """Structured summary contract emitted before narration writing."""

    speaker: str = ""
    speech_type: str = "action"
    emotion: str = ""
    continuity_line: str = ""
    core_message_vi: str = ""
    tone_hint: str = ""
    character_refs: list[str] = Field(default_factory=list)
    source_ocr_quotes: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    flags: list[str] = Field(default_factory=list)

    @field_validator("speech_type", mode="before")
    @classmethod
    def normalize_speech_type(cls, value: object) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in ALLOWED_SUMMARY_SPEECH_TYPES:
            return normalized
        return "action"


class WriterOutputPayload(BaseModel):
    """Structured contract for narration writer output."""

    text_tts: str = ""
    used_character_refs: list[str] = Field(default_factory=list)
    composition_mode: str = ""
    writer_confidence: float = 0.0
    reasoning_short: str = ""
    flags: list[str] = Field(default_factory=list)


class NarrationPostProcessResult(BaseModel):
    """Result returned after narration post-processing."""

    text_tts: str = ""
    changed: bool = False
    fixes: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
