from __future__ import annotations

import asyncio
import logging

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import Evidence, QCIssue, QCReport, RepairOutput, WriterOutput
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.QC_RepairAgent")

_QC_SYSTEM_PROMPT = """\
Bạn là Biên tập viên cao cấp (QC Agent).
Nhiệm vụ của bạn là nhận một chuỗi các frame (gồm Evidence và TTS Script) và kiểm tra lỗi logic, mạch truyện.

=== LỖI CẦN BẮT ===
1. Thiếu thoại OCR bắt buộc (nếu Evidence có thoại nhưng TTS Script không có).
2. Xưng hô không nhất quán (đổi đại từ vô lý).
3. Sai tên nhân vật (Evidence báo người khác nhưng TTS gọi sai tên).
4. Câu quá ngắn hoặc cụt lủn, ngắt mạch truyện.
5. Lặp từ mở đầu (ví dụ: 2 frame liên tiếp dùng "Lúc này,").

=== OUTPUT JSON BẮT BUỘC ===
{
  "status": "pass|fail",
  "issues": [
    {
      "type": "missing_ocr|character_mismatch|repetition|flow_break",
      "frame_index": 1,
      "severity": "high|medium|low",
      "description": "Giải thích lỗi",
      "suggested_fix": "Gợi ý cách sửa"
    }
  ],
  "repair_instruction": "Tóm tắt yêu cầu sửa chữa (nếu fail)"
}
Lưu ý: Chỉ trả về JSON.
"""

_REPAIR_SYSTEM_PROMPT = """\
Bạn là Biên kịch chuyên sửa lỗi (Repair Agent).
Nhiệm vụ của bạn là nhận các kịch bản cũ, báo cáo lỗi từ QC Agent, và sửa lại các frame bị lỗi.

=== NGUYÊN TẮC ===
1. Chỉ sửa các frame có lỗi, KHÔNG sửa các frame đã pass.
2. Sửa lỗi dựa trên `suggested_fix` của QC.
3. Giữ nguyên nghĩa thoại và văn phong.

=== OUTPUT JSON BẮT BUỘC ===
{
  "repaired_scripts": {
    "1": "Script mới cho frame 1",
    "2": "Script mới cho frame 2"
  },
  "changes_made": ["Đã sửa đại từ cho frame 1", "Đã thêm câu thoại bị thiếu"],
  "remaining_risks": []
}
Lưu ý: Key của `repaired_scripts` là `frame_index` dưới dạng string. Chỉ trả về JSON.
"""


class QCRepairAgent:
    """Trạm 4 (QC) và Trạm 5 (Repair)."""

    def __init__(
        self,
        router: ChatRouter,
        qc_profile: CallProfile | None = None,
        repair_profile: CallProfile | None = None,
    ):
        self._router = router
        self._qc_profile = qc_profile
        self._repair_profile = repair_profile

    async def review_batch(self, batch: list[tuple[Evidence, WriterOutput]]) -> QCReport:
        if not batch:
            return QCReport(status="pass")

        messages = self._build_qc_messages(batch)
        profile = self._qc_profile or CallProfile(call_site="critic")
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"qc_agent.error err={exc}")
            return QCReport(status="fail", issues=[QCIssue(type="error", description=str(exc))])
        except asyncio.TimeoutError:
            logger.warning("qc_agent.timeout")
            return QCReport(status="pass")

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning("qc_agent.parse_failed")
            return QCReport(status="pass")

        issues = []
        for i in data.get("issues", []):
            issues.append(
                QCIssue(
                    type=i.get("type", "unknown"),
                    frame_index=int(i.get("frame_index", -1)),
                    severity=i.get("severity", "medium"),
                    description=i.get("description", ""),
                    suggested_fix=i.get("suggested_fix", ""),
                )
            )

        return QCReport(
            status=data.get("status", "pass"),
            issues=issues,
            repair_instruction=data.get("repair_instruction", ""),
        )

    def _build_qc_messages(self, batch: list[tuple[Evidence, WriterOutput]]) -> list[ChatMessage]:
        lines = []
        for ev, writer_out in batch:
            lines.append(f"=== FRAME {ev.frame_index} ===")
            lines.append(f"Visual: {ev.visual_event}")
            if ev.characters_visible:
                lines.append(f"Characters visible: {', '.join(ev.characters_visible)}")
            if ev.ocr_typed:
                for ocr in ev.ocr_typed:
                    kind = ocr.get("type", "?")
                    text = ocr.get("text", "")
                    sid = ocr.get("speaker_id", "")
                    extra = f" (speaker: {sid})" if sid else ""
                    lines.append(f'  [{kind}] "{text}"{extra}')
            lines.append(f"CURRENT TTS SCRIPT: {writer_out.tts_script}\n")

        return [
            ChatMessage(role="system", text=_QC_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n".join(lines)),
        ]

    async def repair(
        self, batch: list[tuple[Evidence, WriterOutput]], qc_report: QCReport
    ) -> RepairOutput:
        if qc_report.status == "pass" or not qc_report.issues:
            return RepairOutput()

        messages = self._build_repair_messages(batch, qc_report)
        profile = self._repair_profile or CallProfile(call_site="repair")
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"repair_agent.error err={exc}")
            return RepairOutput()
        except asyncio.TimeoutError:
            logger.warning("repair_agent.timeout")
            return RepairOutput()

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning("repair_agent.parse_failed")
            return RepairOutput()

        repaired_scripts_raw = data.get("repaired_scripts", {})
        repaired_scripts = {}
        for k, v in repaired_scripts_raw.items():
            if str(k).isdigit():
                repaired_scripts[int(k)] = str(v)

        return RepairOutput(
            repaired_scripts=repaired_scripts,
            changes_made=data.get("changes_made", []),
            remaining_risks=data.get("remaining_risks", []),
        )

    def _build_repair_messages(
        self, batch: list[tuple[Evidence, WriterOutput]], qc_report: QCReport
    ) -> list[ChatMessage]:
        lines = ["=== SCRIPTS HIỆN TẠI ==="]
        for ev, writer_out in batch:
            lines.append(f"[Frame {ev.frame_index}] {writer_out.tts_script}")

        lines.append("\n=== LỖI TỪ QC ===")
        for i in qc_report.issues:
            lines.append(f"- Frame {i.frame_index}: {i.description} => Fix: {i.suggested_fix}")
        lines.append(f"\nInstruction: {qc_report.repair_instruction}")

        return [
            ChatMessage(role="system", text=_REPAIR_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n".join(lines)),
        ]
