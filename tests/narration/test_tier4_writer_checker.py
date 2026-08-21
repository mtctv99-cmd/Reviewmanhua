"""Tests for Tier 4 Narration Writer & 4-Way QC Checker data models and repair loop.

Validates:
- WriterGuidance and WriterOutput structures
- 4-Way QC inspection dimensions: Fact Check, Continuity, Narrative Hook, TTS Flow
- QCIssue severity levels and suggested fixes
- QCReport aggregation, dimension scores, and repair instructions
- RepairOutput and targeted surgical patch data structures
"""

from __future__ import annotations

from app_backend.narration.models import (
    QCIssue,
    QCReport,
    RepairOutput,
    WriterGuidance,
    WriterOutput,
)


def test_writer_guidance_fields_and_naming_directive():
    """Verify WriterGuidance holds tone, quotes, avoid list, and naming directives."""
    wg = WriterGuidance(
        focus="Tập trung vào sự quyết đoán và phản xạ nhanh của Main",
        must_include_lines=[
            {"speaker": "Khương Thái Hằng", "text": "Ngươi nghĩ mình chạy thoát được sao?"}
        ],
        ocr_plan=[
            {"type": "dialogue", "action": "quote", "text": "Ngươi nghĩ mình chạy thoát được sao?"}
        ],
        avoid=["trong ảnh", "khung hình", "char_001"],
        tone="hào hùng, dồn dập",
        naming_directive="Luân chuyển: Khương Thái Hằng -> main -> thanh niên -> hắn",
    )
    assert wg.focus.startswith("Tập trung")
    assert len(wg.must_include_lines) == 1
    assert len(wg.avoid) == 3
    assert wg.naming_directive == "Luân chuyển: Khương Thái Hằng -> main -> thanh niên -> hắn"


def test_writer_output_dataclass():
    """Verify WriterOutput stores script, quoted OCR, and prosody notes."""
    wo = WriterOutput(
        tts_script='Khương Thái Hằng lạnh lùng rút kiếm, "Ngươi nghĩ mình chạy thoát được sao?".',
        included_ocr=["Ngươi nghĩ mình chạy thoát được sao?"],
        style_notes="Câu ngắn, ngắt nhịp dứt khoát trước câu thoại",
        warnings=[],
    )
    assert "Khương Thái Hằng" in wo.tts_script
    assert len(wo.included_ocr) == 1
    assert wo.warnings == []


def test_qc_issue_4_dimensions_and_severity():
    """Verify QCIssue supports all 4 dimensions (Fact Check, Continuity, Narrative Hook, TTS Flow)."""
    dimensions = ["Fact Check", "Continuity", "Narrative Hook", "TTS Flow"]
    issues = [
        QCIssue(
            type="hallucination",
            frame_index=1,
            severity="high",
            dimension="Fact Check",
            description="Tự bịa cảnh giới của nhân vật chưa từng xuất hiện trong Story Memory",
            suggested_fix="Chỉ nhắc đến chiêu thức nhìn thấy trên tranh",
        ),
        QCIssue(
            type="continuity_break",
            frame_index=2,
            severity="medium",
            dimension="Continuity",
            description="Nhân vật nhảy cóc từ phòng luyện đan ra quảng trường không có chuyển cảnh",
            suggested_fix="Bổ sung câu nối bối cảnh",
        ),
        QCIssue(
            type="flat_hook",
            frame_index=3,
            severity="low",
            dimension="Narrative Hook",
            description="Đoạn cao trào nhưng câu dẫn thiếu kịch tính, kết bài cụt",
            suggested_fix="Thêm câu hỏi tu từ tạo suspense",
        ),
        QCIssue(
            type="tts_sentence_too_long",
            frame_index=4,
            severity="medium",
            dimension="TTS Flow",
            description="Câu văn dài 35 từ không có dấu phẩy ngắt nghỉ cho TTS",
            suggested_fix="Tách thành 2 câu ngắn 12-15 từ",
        ),
    ]

    for issue in issues:
        assert issue.dimension in dimensions
        assert issue.severity in {"low", "medium", "high", "critical"}
        assert issue.frame_index > 0
        assert len(issue.suggested_fix) > 0


def test_qc_report_status_pass_and_fail():
    """Verify QCReport creation, issue aggregation, and dimension scoring."""
    # 1. Pass Report
    pass_report = QCReport(
        status="pass",
        issues=[],
        repair_instruction="",
        dimension_scores={
            "Fact Check": 1.0,
            "Continuity": 1.0,
            "Narrative Hook": 0.95,
            "TTS Flow": 0.98,
        },
    )
    assert pass_report.status == "pass"
    assert len(pass_report.issues) == 0
    assert pass_report.dimension_scores["Fact Check"] == 1.0

    # 2. Fail Report with targeted instructions
    issue = QCIssue(
        type="missing_dialogue",
        frame_index=5,
        severity="high",
        dimension="Fact Check",
        description='Thiếu thoại bắt buộc "Giao bảo kiếm ra đây!"',
        suggested_fix='Chèn câu thoại "Giao bảo kiếm ra đây!" vào kịch bản',
    )
    fail_report = QCReport(
        status="fail",
        issues=[issue],
        repair_instruction="Sửa Frame 5 bổ sung thoại bắt buộc",
        repair_instructions={5: 'Chèn "Giao bảo kiếm ra đây!"'},
        dimension_scores={
            "Fact Check": 0.60,
            "Continuity": 0.95,
            "Narrative Hook": 0.90,
            "TTS Flow": 0.85,
        },
    )
    assert fail_report.status == "fail"
    assert len(fail_report.issues) == 1
    assert 5 in fail_report.repair_instructions


def test_repair_output_targeted_patches():
    """Verify RepairOutput maps repaired scripts by frame index."""
    repair_out = RepairOutput(
        repaired_scripts={
            5: 'Tên cầm đầu quát lớn, "Giao bảo kiếm ra đây!". Khương Thái Hằng chỉ mỉm cười khinh bỉ.'
        },
        changes_made=["Bổ sung câu thoại bắt buộc vào ngoặc kép cho Frame 5"],
        remaining_risks=[],
    )
    assert 5 in repair_out.repaired_scripts
    assert "Giao bảo kiếm ra đây!" in repair_out.repaired_scripts[5]
    assert len(repair_out.changes_made) == 1
