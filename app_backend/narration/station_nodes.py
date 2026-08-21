"""Implementation of the 6 Station Nodes and Routing for the Narration Engine.

Stations:
1. vision_station: Multimodal vision + CV OCR fallback & character auto-unlocking.
2. logic_station: Text reasoning, speaker binding, OCR translation & WriterGuidance.
3. writer_station: Sequential chained batch writer with lookahead preview & 3 modes.
4. qc_station: Multi-frame batch inspector (missing mandatory OCR, repetition, flow break).
5. repair_station: Surgical patcher for defective frames (MAX_RETRIES = 2).
6. memory_manager: Rolling summary compactor (<=5000 chars) & transient state reset.
Router:
- qc_router: Conditional edge routing between repair_station and memory_manager.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.graph_state import (
    FrameEvidence,
    NarrationGraphState,
    QCIssue,
    QCReport,
    WriterGuidance,
)
from app_backend.narration.models import LogicOutput, WriterOutput
from app_backend.narration.reviewer import sanitize_narration_script

logger = logging.getLogger("MKStudio.Narration.StationNodes")

# Stopwords that should never trigger auto-unlock
_PRONOUN_STOPWORDS = {
    "y",
    "ta",
    "han",
    "nó",
    "ai",
    "gi",
    "anh",
    "co",
    "ong",
    "ba",
    "me",
    "cha",
    "con",
    "chi",
    "em",
    "chu",
    "bac",
    "thim",
    "mo",
    "cau",
    "to",
    "minh",
    "chung",
    "toi",
    "tao",
    "may",
    "ho",
    "do",
    "day",
    "nao",
    "sao",
    "the",
    "nay",
    "kia",
    "ay",
    "hắn",
    "cô",
    "gì",
    "chị",
    "bố",
    "mẹ",
    "hắn ta",
    "cậu ta",
    "cô ta",
    "gã",
    "cậu",
    "y ta",
    "cô ấy",
    "anh ta",
    "chị ta",
}


# ── Station 1: Vision Station ───────────────────────────────────────────────


async def vision_station_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 1: Multimodal Vision + CV OCR extraction, LookaheadBuffer population & character auto-unlocking."""
    current_frame_ids = state.get("current_frame_ids", [])
    images_paths = state.get("images_paths", {})
    bible = state.get("character_bible")
    unlocked_characters = set(state.get("unlocked_characters", set()))
    evidences: dict[int, FrameEvidence] = dict(state.get("evidences", {}))
    lookahead_evidences: dict[int, FrameEvidence] = dict(
        state.get("lookahead_evidences", {})
    )

    analyzer = None
    lookahead_buf = None
    if isinstance(config, dict):
        analyzer = config.get("vision_analyzer")
        lookahead_buf = config.get("lookahead_buffer")

    if analyzer and hasattr(analyzer, "lookahead_buffer") and not lookahead_buf:
        lookahead_buf = analyzer.lookahead_buffer

    # Missing frames needing analysis
    missing_ids = [fid for fid in current_frame_ids if fid not in evidences]

    if missing_ids and analyzer and hasattr(analyzer, "analyze_batch"):
        try:
            from app_backend.narration.models import FrameRef

            refs = [
                FrameRef(index=fid, image_path=images_paths.get(fid, ""))
                for fid in missing_ids
            ]
            results = await analyzer.analyze_batch(refs)
            for ref, ev in zip(refs, results):
                if ev is not None:
                    evidences[ref.index] = ev
                    if lookahead_buf and hasattr(lookahead_buf, "add_evidence"):
                        lookahead_buf.add_evidence(ev)
        except Exception as exc:
            logger.warning("vision_station analyzer failed: %s", exc)

    # Ensure all frames have an evidence object (fallback if missing)
    for fid in current_frame_ids:
        if fid not in evidences:
            evidences[fid] = FrameEvidence(
                frame_index=fid,
                frame_type="action",
                visual_event="",
                extraction_failed=True,
                confidence=0.0,
            )

    # Populate lookahead preview window for downstream planner & writer
    last_fid = max(current_frame_ids) if current_frame_ids else 0
    if lookahead_buf and hasattr(lookahead_buf, "get_lookahead_evidences"):
        preview_map = lookahead_buf.get_lookahead_evidences(last_fid, window_size=5)
        lookahead_evidences.update(preview_map)

    # Auto-unlock characters from OCR
    for fid in current_frame_ids:
        ev = evidences.get(fid)
        if not ev or ev.extraction_failed or not ev.ocr_typed:
            continue

        ocr_texts = [
            str(t.get("text", "")).strip() for t in ev.ocr_typed if t.get("text")
        ]
        if not ocr_texts:
            continue

        # If bible has try_unlock_from_ocr method
        if (
            bible
            and hasattr(bible, "try_unlock_from_ocr")
            and callable(bible.try_unlock_from_ocr)
        ):
            newly_unlocked = bible.try_unlock_from_ocr(ocr_texts, fid)
            unlocked_characters.update(newly_unlocked)
        # If bible has entries dict or all_entries
        elif bible:
            entries = []
            if hasattr(bible, "all_entries") and callable(bible.all_entries):
                entries = bible.all_entries()
            elif isinstance(bible, dict):
                entries = list(bible.values())

            for entry in entries:
                if getattr(entry, "unlocked", False):
                    unlocked_characters.add(getattr(entry, "canonical_name", ""))
                    continue

                can_name = getattr(entry, "canonical_name", "")
                aliases = getattr(entry, "aliases", []) or []
                names_to_check = [
                    n
                    for n in [can_name] + aliases
                    if n and n.strip().lower() not in _PRONOUN_STOPWORDS
                ]

                for ocr in ocr_texts:
                    ocr_lower = ocr.lower()
                    for name in names_to_check:
                        pattern = r"\b" + re.escape(name.lower()) + r"\b"
                        if re.search(pattern, ocr_lower):
                            setattr(entry, "unlocked", True)
                            setattr(entry, "unlock_frame", fid)
                            unlocked_characters.add(can_name)
                            break

    return {
        "evidences": evidences,
        "lookahead_evidences": lookahead_evidences,
        "unlocked_characters": unlocked_characters,
        "character_bible": bible,
    }


# ── Station 2: Logic Station ───────────────────────────────────────────────


async def logic_station_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 2 (Tier 3 Story Planner): Reasoning, speaker binding, OCR translation & Plan/WriterGuidance generation."""
    current_frame_ids = state.get("current_frame_ids", [])
    evidences = state.get("evidences", {})
    images_paths = state.get("images_paths", {})
    lookahead_evidences = state.get("lookahead_evidences", {})
    global_memory = state.get("global_memory")
    chapter_memory = state.get("chapter_memory")
    scene_memory = state.get("scene_memory")
    bible = state.get("character_bible")
    unlocked_characters = state.get("unlocked_characters", set())

    logic_guidance: dict[int, WriterGuidance] = dict(state.get("logic_guidance", {}))
    plan_guidance: dict[int, Any] = dict(state.get("plan_guidance", {}))

    planner = None
    if isinstance(config, dict):
        planner = config.get("story_planner") or config.get("logic_agent")

    from app_backend.narration.logic_agent import StoryPlanner

    if planner is None:
        planner = StoryPlanner(
            character_bible=bible,
            global_memory=global_memory,
        )

    for fid in current_frame_ids:
        ev = evidences.get(fid)
        if not ev:
            continue

        if fid in logic_guidance and fid in plan_guidance:
            continue

        # Collect lookahead frames for this specific frame
        lookahead_list: list[FrameEvidence] = []
        for nxt_id in sorted(evidences.keys()):
            if nxt_id > fid:
                lookahead_list.append(evidences[nxt_id])
        if lookahead_evidences:
            for nxt_id in sorted(lookahead_evidences.keys()):
                if nxt_id > fid and nxt_id not in [x.frame_index for x in lookahead_list]:
                    lookahead_list.append(lookahead_evidences[nxt_id])

        logic_out: LogicOutput | None = None
        img_path = images_paths.get(fid, "")

        if hasattr(planner, "plan_frame"):
            try:
                logic_out = await planner.plan_frame(
                    evidence=ev,
                    image_path=img_path,
                    lookahead_evidences=lookahead_list,
                    global_memory=global_memory,
                    chapter_memory=chapter_memory,
                    scene_memory=scene_memory,
                    unlocked_characters=unlocked_characters,
                )
            except Exception as exc:
                logger.warning("logic_station planner failed on frame %d: %s", fid, exc)
        elif hasattr(planner, "analyze"):
            try:
                logic_out = await planner.analyze(
                    evidence=ev,
                    image_path=img_path,
                    lookahead_evidences=lookahead_list,
                    global_memory=global_memory,
                    chapter_memory=chapter_memory,
                    scene_memory=scene_memory,
                    unlocked_characters=unlocked_characters,
                )
            except Exception as exc:
                logger.warning("logic_station agent failed on frame %d: %s", fid, exc)

        # Fallback deterministic planning if planner returned None or failed
        if logic_out is None or not logic_out.writer_guidance or not logic_out.plan_guidance:
            det_planner = StoryPlanner(character_bible=bible, global_memory=global_memory)
            fallback_out = det_planner.plan_deterministic(
                evidence=ev,
                lookahead_evidences=lookahead_list,
                global_memory=global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )
            if logic_out is None:
                logic_out = fallback_out
            else:
                if not logic_out.writer_guidance:
                    logic_out.writer_guidance = fallback_out.writer_guidance
                if not logic_out.plan_guidance:
                    logic_out.plan_guidance = fallback_out.plan_guidance

        if logic_out.writer_guidance:
            logic_guidance[fid] = logic_out.writer_guidance
        if logic_out.plan_guidance:
            plan_guidance[fid] = logic_out.plan_guidance

    return {
        "logic_guidance": logic_guidance,
        "plan_guidance": plan_guidance,
    }


# ── Station 3: Writer Station ───────────────────────────────────────────────


async def writer_station_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 3: Sequential chained batch writer with lookahead preview & 3 frame modes.

    INVARIABLE: Always initializes final_scripts = draft_scripts.copy().
    """
    current_frame_ids = sorted(state.get("current_frame_ids", []))
    evidences = state.get("evidences", {})
    logic_guidance = state.get("logic_guidance", {})
    plan_guidance = state.get("plan_guidance", {})
    bible = state.get("character_bible")
    unlocked_characters = state.get("unlocked_characters", set())

    draft_scripts: dict[int, str] = dict(state.get("draft_scripts", {}))

    writer_agent = None
    if isinstance(config, dict):
        writer_agent = config.get("writer_agent")

    prev_narration = ""
    # Seed prev_narration from the end of rolling summary if available
    summary = state.get("rolling_summary", "").strip()
    if summary:
        prev_narration = summary.split("\n")[-1]

    for i, fid in enumerate(current_frame_ids):
        ev = evidences.get(fid)
        if not ev:
            continue

        guidance = logic_guidance.get(fid, WriterGuidance())

        # Preview lookahead of upcoming 1-2 frames in the batch
        preview_evs = [
            evidences[nxt] for nxt in current_frame_ids[i + 1 : i + 3] if nxt in evidences
        ]

        script_text = ""

        if writer_agent and hasattr(writer_agent, "write"):
            try:
                logic_out = LogicOutput(
                    writer_guidance=guidance,
                    plan_guidance=plan_guidance.get(fid),
                )
                writer_out: WriterOutput = await writer_agent.write(
                    evidence=ev,
                    logic_output=logic_out,
                    prev_narration=prev_narration,
                    preview_evidences=preview_evs,
                    bible=bible,
                )
                if writer_out and writer_out.tts_script:
                    script_text = writer_out.tts_script
            except Exception as exc:
                logger.warning("writer_station agent failed on frame %d: %s", fid, exc)

        # Fallback generation according to 3 frame modes
        if not script_text:
            if guidance.must_include_lines:
                # Mode 1: Dialogue / Inner Thought -> MUST include in quotes
                dialogue_parts = []
                for line in guidance.must_include_lines:
                    txt = line.get("text", "").strip()
                    if txt:
                        dialogue_parts.append(f'"{txt}"')

                visual_lead = ev.visual_event.strip() if ev.visual_event else ""
                if visual_lead and dialogue_parts:
                    script_text = f"{visual_lead}, {' '.join(dialogue_parts)}"
                elif dialogue_parts:
                    script_text = " ".join(dialogue_parts)
                else:
                    script_text = visual_lead
            elif ev.frame_type == "action" or ev.scene_tension > 0.6:
                # Mode 2: Action / Battle -> 1 punchy sentence
                script_text = ev.visual_event or "Hắn lập tức ra tay quyết đoán."
            else:
                # Mode 3: System / Background / Transition
                script_text = ev.visual_event or "Không gian tĩnh lặng bao trùm."

        # Self-review regex sanitization
        cleaned_text = sanitize_narration_script(
            text=script_text,
            bible=bible,
            characters_visible=ev.characters_visible if ev else None,
            unlocked_characters=unlocked_characters,
        )

        draft_scripts[fid] = cleaned_text
        prev_narration = cleaned_text

    # INVARIABLE: final_scripts is ALWAYS initialized as a copy of draft_scripts
    final_scripts = draft_scripts.copy()

    return {
        "draft_scripts": draft_scripts,
        "final_scripts": final_scripts,
    }


# ── Station 4: QC Station ───────────────────────────────────────────────────


async def qc_station_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 4: Multi-frame batch inspector detecting missing mandatory OCR, character mismatch, repetition, flow break."""
    current_frame_ids = sorted(state.get("current_frame_ids", []))
    evidences = state.get("evidences", {})
    logic_guidance = state.get("logic_guidance", {})
    draft_scripts = state.get("draft_scripts", {})
    final_scripts = state.get("final_scripts", draft_scripts)

    qc_agent = None
    if isinstance(config, dict):
        qc_agent = config.get("qc_agent") or config.get("qc_repair_agent")

    issues: list[QCIssue] = []

    # Try agent-based QC if available
    if qc_agent and hasattr(qc_agent, "review_batch"):
        try:
            batch_tuples = []
            for fid in current_frame_ids:
                if fid in evidences:
                    txt = final_scripts.get(fid, draft_scripts.get(fid, ""))
                    batch_tuples.append((evidences[fid], WriterOutput(tts_script=txt)))
            report = await qc_agent.review_batch(batch_tuples)
            if report and report.issues:
                issues.extend(report.issues)
        except Exception as exc:
            logger.warning("qc_station agent failed: %s", exc)

    # Deterministic inspections
    prev_prefix = ""
    for fid in current_frame_ids:
        script = final_scripts.get(fid, draft_scripts.get(fid, "")).strip()
        guidance = logic_guidance.get(fid, WriterGuidance())

        # 1. Flow break / empty script
        if not script:
            issues.append(
                QCIssue(
                    type="flow_break",
                    frame_index=fid,
                    severity="high",
                    description=f"Frame {fid} kịch bản rỗng",
                    suggested_fix="Sinh lại kịch bản cho frame này",
                )
            )
            continue

        # 2. Missing mandatory OCR
        if guidance.must_include_lines:
            for line in guidance.must_include_lines:
                req_text = str(line.get("text", "")).strip()
                if req_text and req_text.lower() not in script.lower():
                    issues.append(
                        QCIssue(
                            type="missing_ocr",
                            frame_index=fid,
                            severity="high",
                            description=f"Frame {fid} thiếu thoại bắt buộc: '{req_text}'",
                            suggested_fix=f'Thêm thoại "{req_text}" vào kịch bản',
                        )
                    )

        # 3. Repetition check (2 consecutive frames starting with the exact same 3 words)
        words = script.split()
        prefix = " ".join(words[:3]).lower() if len(words) >= 3 else script.lower()
        if prefix and prefix == prev_prefix and len(words) >= 3:
            issues.append(
                QCIssue(
                    type="repetition",
                    frame_index=fid,
                    severity="medium",
                    description=f"Frame {fid} lặp từ mở đầu với frame trước ('{prefix}')",
                    suggested_fix="Đổi cấu trúc câu mở đầu",
                )
            )
        prev_prefix = prefix

    status = "fail" if issues else "pass"
    report = QCReport(
        status=status,
        issues=issues,
        repair_instruction="Sửa các frame lỗi theo suggested_fix" if issues else "",
    )

    return {"qc_report": report}


# ── Station 5: Repair Station ───────────────────────────────────────────────


async def repair_station_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 5: Targeted surgical patcher updating only defective frames and incrementing repair_count."""
    qc_report = state.get("qc_report")
    repair_count = state.get("repair_count", 0)
    draft_scripts = dict(state.get("draft_scripts", {}))
    final_scripts = dict(state.get("final_scripts", draft_scripts))
    evidences = state.get("evidences", {})
    logic_guidance = state.get("logic_guidance", {})
    bible = state.get("character_bible")
    unlocked_characters = state.get("unlocked_characters", set())

    repair_agent = None
    if isinstance(config, dict):
        repair_agent = config.get("repair_agent") or config.get("qc_repair_agent")

    if qc_report and qc_report.status == "fail" and qc_report.issues:
        defective_frames = {
            issue.frame_index for issue in qc_report.issues if issue.frame_index >= 0
        }

        # Try agent repair
        if repair_agent and hasattr(repair_agent, "repair"):
            try:
                batch_tuples = []
                for fid in sorted(defective_frames):
                    if fid in evidences:
                        txt = final_scripts.get(fid, draft_scripts.get(fid, ""))
                        batch_tuples.append((evidences[fid], WriterOutput(tts_script=txt)))
                repair_out = await repair_agent.repair(batch_tuples, qc_report)
                if repair_out and repair_out.repaired_scripts:
                    for fid, new_script in repair_out.repaired_scripts.items():
                        cleaned = sanitize_narration_script(
                            text=new_script,
                            bible=bible,
                            characters_visible=(
                                evidences[fid].characters_visible if fid in evidences else None
                            ),
                            unlocked_characters=unlocked_characters,
                        )
                        draft_scripts[fid] = cleaned
                        final_scripts[fid] = cleaned
            except Exception as exc:
                logger.warning("repair_station agent failed: %s", exc)

        # Deterministic surgical fallback repair
        for issue in qc_report.issues:
            fid = issue.frame_index
            if fid < 0:
                continue

            current_script = final_scripts.get(fid, draft_scripts.get(fid, "")).strip()
            ev = evidences.get(fid)
            guidance = logic_guidance.get(fid, WriterGuidance())

            if issue.type == "missing_ocr" or not current_script:
                # Add missing quotes
                missing_quotes = []
                for line in guidance.must_include_lines:
                    txt = line.get("text", "").strip()
                    if txt and txt.lower() not in current_script.lower():
                        missing_quotes.append(f'"{txt}"')

                if missing_quotes:
                    if current_script:
                        repaired = f"{current_script} {' '.join(missing_quotes)}"
                    else:
                        lead = (
                            ev.visual_event if ev and ev.visual_event else "Hắn lạnh lùng thốt lên:"
                        )
                        repaired = f"{lead} {' '.join(missing_quotes)}"
                else:
                    repaired = current_script or (ev.visual_event if ev else "Diễn biến tiếp diễn.")
            elif issue.type == "repetition":
                # Strip leading repeated word
                parts = current_script.split(maxsplit=1)
                repaired = (
                    f"Ngay lập tức, {parts[1]}" if len(parts) > 1 else f"Lập tức, {current_script}"
                )
            else:
                repaired = current_script

            cleaned = sanitize_narration_script(
                text=repaired,
                bible=bible,
                characters_visible=ev.characters_visible if ev else None,
                unlocked_characters=unlocked_characters,
            )
            draft_scripts[fid] = cleaned
            final_scripts[fid] = cleaned

    return {
        "final_scripts": final_scripts,
        "draft_scripts": draft_scripts,
        "repair_count": repair_count + 1,
    }


# ── Station 6: Memory Manager ───────────────────────────────────────────────


async def memory_manager_node(
    state: NarrationGraphState,
    config: Any = None,
) -> dict[str, Any]:
    """Station 6: Compacts rolling_summary (<4000 tokens, <=5000 chars) and resets transient batch state."""
    from app_backend.narration.chapter_context import SlidingCompactor

    current_frame_ids = sorted(state.get("current_frame_ids", []))
    final_scripts = state.get("final_scripts", {})
    evidences = state.get("evidences", {})
    rolling_summary = state.get("rolling_summary", "")
    chapter_memory = state.get("chapter_memory")
    scene_memory = state.get("scene_memory")

    # Build summary lines for this batch
    new_events = []
    new_narrations = []
    for fid in current_frame_ids:
        script = final_scripts.get(fid, "")
        if script:
            new_narrations.append(script)
            ev = evidences.get(fid)
            vis = f" ({ev.visual_event[:50]})" if ev and ev.visual_event else ""
            new_events.append(f"F{fid}{vis}: {script}")

    milestones = chapter_memory.key_milestones if chapter_memory else None

    # Sliding compaction using SlidingCompactor (<4000 tokens, <=5000 chars)
    if new_events:
        updated_summary = SlidingCompactor.compact(
            rolling_summary=rolling_summary,
            new_events=new_events,
            max_chars=5000,
            max_tokens=3800,
            milestones=milestones,
        )
    else:
        updated_summary = rolling_summary

    # Update 4-Tier Memory structures if present
    if chapter_memory is not None:
        chapter_memory.rolling_summary = updated_summary

    if scene_memory is not None and new_narrations:
        scene_memory.recent_narrations.extend(new_narrations)
        if len(scene_memory.recent_narrations) > 10:
            scene_memory.recent_narrations = scene_memory.recent_narrations[-10:]

    # Reset transient batch state
    res: dict[str, Any] = {
        "rolling_summary": updated_summary,
        "qc_report": None,
        "repair_count": 0,
    }
    if chapter_memory is not None:
        res["chapter_memory"] = chapter_memory
    if scene_memory is not None:
        res["scene_memory"] = scene_memory

    return res


# ── Conditional Edge Router ─────────────────────────────────────────────────


def qc_router(state: NarrationGraphState) -> str:
    """Conditional Edge Router controlling the repair loop.

    Routes to repair_station if qc_report is fail and repair_count < 2.
    Routes to memory_manager otherwise.
    """
    qc_report = state.get("qc_report")
    repair_count = state.get("repair_count", 0)

    if qc_report and qc_report.status == "fail" and repair_count < 2:
        return "repair_station"
    return "memory_manager"
