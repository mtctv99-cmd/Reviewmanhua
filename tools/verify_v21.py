#!/usr/bin/env python3
"""verify_v21.py — deterministic P0/P1 acceptance gates cho Narration V2.1.

Nguồn yêu cầu:
  - test_output/v21_spec.md §26 (benchmark order), §27 (metrics), §28 (acceptance gates)
  - trace contract do `src-tauri/src/bin/threecall_bench.rs` ghi ra:
    manifest.json / context.json / timing.json / final_output.json / audit.{json,txt} /
    batches/batch_XXX/{input,observer_*,planner_*,writer_*,renderer_output,state_*,warnings}.json

Nguyên tắc:
  - Chỉ đọc artifact thật, không hardcode kết quả.
  - Thiếu dữ liệu -> FAIL (hoặc metric ghi rõ UNVERIFIED), không bao giờ PASS.
  - Lỗi đọc/parse file (hoặc run dir không tồn tại) -> exit 2 + traceback.
  - PASS exit 0, FAIL exit 1.
  - Dòng cuối: `VERIFY_JSON {"pass":bool,"limit":N,"failures":[...],"metrics":{...}}`

Cách dùng:
  python tools/verify_v21.py --limit 50
  python tools/verify_v21.py --limit 6 --run-dir test_output/runs/<run_id>
  python tools/verify_v21.py --self-test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections import Counter, defaultdict
from pathlib import Path

VERIFY_SCHEMA = "verify_v21/v1"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LATEST = REPO_ROOT / "test_output" / "latest_run.txt"
BASELINE_NAMED_FILE = REPO_ROOT / "test_output" / "threecall_audit_50.txt"
# SPEC §28 P1: "Khôi phục named-frame coverage ít nhất tương đương baseline 26/50".
# Chỉ dùng khi không đọc được file baseline thật (threecall_audit_50.txt).
BASELINE_NAMED_SPEC = 26

STAGES = (
    "observer",
    "planner_parse",
    "planner_resolve",
    "writer",
    "writer_validator",
    "renderer",
    "state_commit",
)

# Batch dirs created by bench (SPEC §6). report.md không nằm trong đây:
# report do agent khác viết (deviation đã ghi trong báo cáo pipeline).
BATCH_FILES = (
    "input.json",
    "observer_raw.json",
    "observer_parsed.json",
    "planner_raw.json",
    "planner_parsed.json",
    "planner_resolved.json",
    "writer_input.json",
    "writer_raw.json",
    "writer_parsed.json",
    "writer_validated.json",
    "renderer_output.json",
    "state_before.json",
    "state_after.json",
    "warnings.json",
)

RUN_FILES_JSON = (
    "manifest.json",
    "context.json",
    "timing.json",
    "final_output.json",
    "audit.json",
    "comparison.json",
)
RUN_FILES_TEXT = ("final_narration.txt", "audit.txt")
RUN_FILES = RUN_FILES_JSON + RUN_FILES_TEXT

# Warning code được chấp nhận là "có giải thích" cho frame biến mất khỏi output.
FRAME_MISSING_EXPLAIN = {
    "WRITER_FRAME_MISSING",
    "WRITER_PARSE_FAILED",
    "WRITER_FRAME_MALFORMED",
    "PLANNER_FRAME_MISSING",
    "PLANNER_PARSE_FAILED",
    "OBSERVER_FRAME_MISSING",
    "OBSERVER_PARSE_FAILED",
}

# Warning code được chấp nhận là "có giải thích" cho prose bắt buộc bị thiếu.
PROSE_MISSING_EXPLAIN = {
    "RENDERER_PROSE_DROPPED",
    "WRITER_FRAME_NEEDS_PROSE",
    "CONTINUATION_AUTO_SILENT",
    "NARRATION_MODE_DROPS_NEW_INFO",
    "SILENT_WITH_SPEECH",
}

# Fallback/emergency mà batch vẫn SUCCESS = hidden fallback (SPEC §6.2/§28).
FALLBACK_CODES = {
    "RENDERER_QUOTE_BACKFILL",
    "RENDERER_PROSE_DROPPED",
    "PLANNER_CORE_FALLBACK",
    "PLANNER_EVENT_ID_DEFAULT",
    "PLANNER_DIALOGUE_ADDED",
    "PLANNER_DIALOGUE_DROPPED",
    "OBSERVER_FRAME_REINDEXED",
    "STATE_SCENE_MISSING",
    "STATE_EVENT_MISSING",
}

P0_GATES = (
    "source",
    "frames",
    "calls",
    "parse",
    "prose",
    "refs",
    "confirmed_speakers",
    "scene_archive",
    "ocr",
    "dialogue_duplication",
    "trace",
    "stages",
    "hidden_fallback",
)
P1_GATES = (
    "named_frames",
    "attribution",
    "metadata",
    "unresolved_reason",
)

SECRET_KEYS = {"api_key", "apikey", "access_token", "authorization", "secret", "token"}


class InputError(RuntimeError):
    """Lỗi đọc/parse artifact -> exit 2 (không phải FAIL nghiệp vụ)."""


# ───────────────────────────── helpers ─────────────────────────────


def load_json(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"không đọc được {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"JSON hỏng {path}: {exc}") from exc


def maybe_json(path: Path):
    """None nếu thiếu file (gate FAIL), InputError nếu file hỏng/không đọc được."""
    if not path.is_file():
        return None
    return load_json(path)


def as_list(value):
    return value if isinstance(value, list) else []


def as_dict(value):
    return value if isinstance(value, dict) else {}


def as_int(value, default=None):
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


def norm_ws(text: str) -> str:
    return " ".join(text.split())


def alnum_key(text: str) -> str:
    """Giống `audit_key` của bench: chỉ chữ/số, lowercase, giữ dấu tiếng Việt."""
    return "".join(ch.lower() for ch in text if ch.isalnum())


def has_alnum(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def has_foreign_script(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if 0x3040 <= cp <= 0x9FFF or 0xF900 <= cp <= 0xFAFF or 0x0400 <= cp <= 0x04FF:
            return True
    return False


def preferred_text(item: dict) -> str:
    translated = item.get("translated_vi") or ""
    if translated.strip() and not has_foreign_script(translated):
        return translated
    return item.get("text") or ""


def extract_quotes(text: str):
    """Giống `audit_quotes`: tách lời trong ngoặc kép ASCII, chuẩn hoá whitespace."""
    out = []
    current = []
    inside = False
    for ch in text:
        if ch == '"':
            if inside:
                quote = norm_ws("".join(current))
                if quote:
                    out.append(quote)
                current = []
                inside = False
            else:
                inside = True
                current = []
        elif inside:
            current.append(ch)
    return out


def name_tokens(text: str):
    return [tok.lower() for tok in re.split(r"[^\w]+", text or "") if tok]


def stage_rank(value: str) -> int:
    if value == "success":
        return 0
    if value == "degraded":
        return 1
    return 2  # failed + missing/unknown đều là nặng nhất


def worst_stage(stages, keys=None) -> str:
    keys = tuple(keys) if keys is not None else STAGES
    ranks = [stage_rank(str(stages.get(s))) for s in keys]
    worst = max(ranks) if ranks else 2
    return ("success", "degraded", "failed")[worst]


def norm_path(value: str) -> str:
    text = str(value or "").replace("\\", "/")
    if text.startswith("//?/"):
        text = text[4:]
    return text.rstrip("/").lower()


def parse_frame_from_id(value: str):
    match = re.match(r"^F?(\d+)(?::|$)", str(value or "").strip())
    return int(match.group(1)) if match else None


def parse_ocr_ref(frame_id: str, ocr_id: str):
    """Trả (frame_index, ocr_index) từ `F6:0` hoặc từ frame_id `F6`."""
    match = re.match(r"^[Ff](\d+):(\d+)$", str(ocr_id or "").strip())
    if match:
        return int(match.group(1)), int(match.group(2))
    return parse_frame_from_id(frame_id), None


def frame_dialogues(frame: dict):
    """Contract cuối nằm ở frame.dialogues; resolved_plan chỉ là fallback."""
    values = as_list(frame.get("dialogues"))
    if not values:
        values = as_list(as_dict(frame.get("resolved_plan")).get("dialogues"))
    return [as_dict(value) for value in values]


def frame_characters(frame: dict):
    values = as_list(frame.get("characters"))
    if not values:
        values = as_list(as_dict(frame.get("resolved_plan")).get("characters"))
    return [as_dict(value) for value in values]


def find_secret_keys(obj, path=""):
    hits = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            lowered = str(key).lower()
            if lowered in SECRET_KEYS and isinstance(value, str) and value.strip():
                hits.append(f"{path}/{key}")
            hits.extend(find_secret_keys(value, f"{path}/{key}"))
    elif isinstance(obj, list):
        for pos, value in enumerate(obj):
            hits.extend(find_secret_keys(value, f"{path}[{pos}]"))
    return hits


class Result:
    def __init__(self, run_dir: Path, limit: int):
        self.run_dir = run_dir
        self.limit = limit
        self.failures = []
        self.by_gate = defaultdict(list)
        self.metrics = {}

    def fail(self, kind: str, gate: str, message: str):
        line = f"{kind} {gate}: {message}"
        self.failures.append(line)
        self.by_gate[(kind, gate)].append(message)

    def p0(self, gate: str, message: str):
        self.fail("P0", gate, message)

    def p1(self, gate: str, message: str):
        self.fail("P1", gate, message)

    def payload(self):
        p0_pass = not any(f.startswith("P0 ") for f in self.failures)
        p1_pass = not any(f.startswith("P1 ") for f in self.failures)
        metrics = dict(self.metrics)
        metrics["p0_pass"] = p0_pass
        metrics["p1_pass"] = p1_pass
        metrics["run_dir"] = str(self.run_dir)
        metrics["schema"] = VERIFY_SCHEMA
        metrics["audit_source_mismatches"] = len(self.by_gate.get(("P0", "source"), []))
        metrics["gate_failures"] = {
            f"{kind}:{gate}": len(messages)
            for (kind, gate), messages in sorted(self.by_gate.items())
        }
        return {
            "pass": p0_pass and p1_pass,
            "limit": self.limit,
            "failures": self.failures,
            "metrics": metrics,
        }


class Batch:
    def __init__(self, path: Path):
        self.path = path
        self.id = path.name
        match = re.match(r"^batch_(\d+)$", path.name)
        self.index = int(match.group(1)) if match else -1
        self.data = {}
        self.present = set()
        self.missing = []
        for name in BATCH_FILES:
            file_path = path / name
            if file_path.is_file():
                self.present.add(name)
                self.data[name] = maybe_json(file_path)
            else:
                self.missing.append(name)

    def get(self, name, default=None):
        return self.data.get(name, default)


# ───────────────────────────── analysis ─────────────────────────────


def analyze(run_dir: Path, limit: int) -> Result:
    run_dir = Path(run_dir)
    res = Result(run_dir, limit)
    if not run_dir.is_dir():
        raise InputError(f"run dir không tồn tại hoặc không phải thư mục: {run_dir}")

    res.metrics["run_id"] = run_dir.name
    res.metrics["verify_schema"] = VERIFY_SCHEMA

    run_data = {}
    for name in RUN_FILES_JSON:
        path = run_dir / name
        if not path.is_file():
            res.p0("trace", f"thiếu file run-level {name}")
            run_data[name] = None
        else:
            run_data[name] = load_json(path)
    run_text = {}
    for name in RUN_FILES_TEXT:
        path = run_dir / name
        if not path.is_file() or path.stat().st_size == 0:
            res.p0("trace", f"thiếu/rỗng file run-level {name}")
            run_text[name] = None
        else:
            try:
                run_text[name] = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise InputError(f"không đọc được {path}: {exc}") from exc

    manifest = run_data["manifest.json"]
    context = run_data["context.json"]
    timing = run_data["timing.json"]
    final = run_data["final_output.json"]
    audit = run_data["audit.json"]

    batch_root = run_dir / "batches"
    batch_dirs = (
        sorted([p for p in batch_root.iterdir() if p.is_dir() and p.name.startswith("batch_")],
               key=lambda p: p.name)
        if batch_root.is_dir()
        else []
    )
    batches = [Batch(path) for path in batch_dirs]
    res.metrics["batch_dirs_found"] = len(batches)

    expected = compute_expected(res, manifest, limit, batches)
    processed_chunks, expected_frames, expected_batch_indices = expected

    check_source(res, manifest, context, audit, final, timing, run_dir, limit, batches)
    check_batches(res, batches, expected_batch_indices)
    check_trace(res, run_dir, batches, expected_batch_indices, timing)
    check_timing(res, timing, batches, expected_batch_indices)
    check_calls(res, timing, final, batches, processed_chunks)
    check_parse(res, batches, processed_chunks, expected_batch_indices)
    frames = check_frames(res, final, expected_frames, batches, run_text.get("final_narration.txt"))
    ocr_by_frame = collect_ocr(res, batches, expected_frames)
    check_ocr(res, frames, ocr_by_frame, audit, batches)
    check_prose(res, frames, batches, expected_frames)
    check_refs(res, frames, batches)
    check_confirmed(res, frames)
    check_scene_archive(res, frames, batches, expected_batch_indices, final)
    check_stages(res, batches, audit, timing)
    check_hidden_fallback(res, batches, timing, final)
    collect_renderer_metrics(res, batches)
    check_p1(res, frames, limit, manifest, audit)

    res.metrics["failures_total"] = len(res.failures)
    return res


def compute_expected(res: Result, manifest, limit: int, batches):
    if not isinstance(manifest, dict):
        res.p0("source", "manifest.json thiếu/không phải object — không xác định được expected")
        return [], [], []
    frames_meta = as_dict(manifest.get("frames"))
    frame_count = as_int(frames_meta.get("frame_count"))
    scene_total = as_int(frames_meta.get("scene_count_total"))
    chunk_size = as_int(frames_meta.get("chunk_size"), 6) or 6
    res.metrics["frame_count_manifest"] = frame_count
    res.metrics["chunk_size"] = chunk_size
    if frame_count is None or frame_count < 0:
        res.p0("source", "manifest.frames.frame_count thiếu/không hợp lệ")
        return [], [], []
    if frame_count > limit:
        res.p0("source", f"manifest frame_count {frame_count} > --limit {limit}")
    if scene_total is not None and frame_count != min(limit, scene_total):
        res.p0(
            "source",
            f"manifest frame_count {frame_count} != min(limit {limit}, scene_count_total {scene_total})",
        )

    resumed = bool(manifest.get("resumed"))
    cursor = 0
    if resumed:
        cursor = None
        for batch in sorted(batches, key=lambda b: b.index):
            state_before = as_dict(batch.get("state_before.json"))
            state = as_dict(state_before.get("state"))
            if state.get("cursor") is not None:
                cursor = as_int(state.get("cursor"))
                break
        if cursor is None:
            res.p0(
                "source",
                "manifest.resumed=true nhưng không đọc được cursor từ state_before của lô đầu",
            )
            cursor = 0
    res.metrics["resume_cursor"] = cursor

    chunks = []
    for start in range(0, frame_count, chunk_size):
        end = min(start + chunk_size, frame_count)
        chunks.append((start, end))
    processed = [chunk for chunk in chunks if not all(frame < cursor for frame in range(*chunk))]
    expected_frames = sorted(frame for chunk in processed for frame in range(*chunk))
    expected_batch_indices = [pos for pos, chunk in enumerate(chunks) if chunk in processed]
    res.metrics["chunks_total"] = len(chunks)
    res.metrics["chunks_processed"] = len(processed)
    res.metrics["frames_expected_by_chunks"] = len(expected_frames)
    res.metrics["resumed"] = resumed
    res.metrics["calls_expected_full_run"] = 3 * len(chunks)
    res.metrics["expected_batch_ids"] = [f"batch_{i:03d}" for i in expected_batch_indices]
    return processed, expected_frames, expected_batch_indices


def check_source(res, manifest, context, audit, final, timing, run_dir, limit, batches):
    if not isinstance(manifest, dict):
        return
    frames_meta = as_dict(manifest.get("frames"))
    run_id = manifest.get("run_id")
    res.metrics["manifest_run_id"] = run_id

    if frames_meta.get("limit") != limit:
        res.p0(
            "source",
            f"manifest.frames.limit={frames_meta.get('limit')!r} != --limit {limit}",
        )
    if not run_id:
        res.p0("source", "manifest.run_id thiếu")
    elif run_id != run_dir.name:
        res.p0("source", f"manifest.run_id={run_id!r} != run dir {run_dir.name!r}")

    for label, data in (("final_output", final), ("audit", audit), ("timing", timing)):
        if isinstance(data, dict) and data.get("run_id") != run_id:
            res.p0("source", f"{label}.run_id={data.get('run_id')!r} != manifest.run_id {run_id!r}")

    if isinstance(final, dict):
        meta = as_dict(final.get("meta"))
        if meta.get("schema") != "resolved_plan/v1":
            res.p0("source", f"final_output.meta.schema={meta.get('schema')!r} != resolved_plan/v1")
        run_dir_value = meta.get("run_dir")
        if run_dir_value:
            if Path(str(run_dir_value).replace("\\\\?\\", "")).name != run_dir.name:
                res.p0(
                    "source",
                    f"final_output.meta.run_dir={run_dir_value!r} không khớp run dir {run_dir.name!r}",
                )
        else:
            res.p0("source", "final_output.meta.run_dir thiếu")

    frame_order = as_list(frames_meta.get("frame_order"))
    frame_count = as_int(frames_meta.get("frame_count"))
    if frame_count is not None:
        expected_order = list(range(frame_count))
        if frame_order != expected_order:
            res.p0(
                "source",
                f"manifest.frames.frame_order không phải 0..{frame_count - 1} (nhận {len(frame_order)} mục)",
            )
        sha = frames_meta.get("frame_order_sha256")
        calc = hashlib.sha256(
            ",".join(str(i) for i in frame_order).encode("utf-8")
        ).hexdigest()
        if not sha:
            res.p0("source", "manifest.frames.frame_order_sha256 thiếu")
        elif sha != calc:
            res.p0("source", "manifest.frames.frame_order_sha256 không khớp frame_order")

    provider = as_dict(manifest.get("provider"))
    if provider.get("api_key_recorded") is not False:
        res.p0("source", "manifest.provider.api_key_recorded phải là false")
    leaks = find_secret_keys(manifest, "manifest") + find_secret_keys(context, "context")
    if leaks:
        res.p0("trace", f"trace chứa field credential: {', '.join(leaks[:5])}")

    if isinstance(audit, dict):
        fingerprint = as_dict(audit.get("fingerprint"))
        pairs = (
            ("mk_sha256", "source", "mk_sha256"),
            ("story_id", "source", "story_id"),
            ("project_id", "source", "project_id"),
            ("chapter_index", "source", "chapter_index"),
            ("frame_count", "frames", "frame_count"),
            ("frame_order_sha256", "frames", "frame_order_sha256"),
        )
        for audit_key, section, key in pairs:
            expected_value = as_dict(manifest.get(section)).get(key)
            if expected_value is None:
                res.p0("source", f"manifest.{section}.{key} thiếu")
            elif fingerprint.get(audit_key) != expected_value:
                res.p0(
                    "source",
                    f"audit.fingerprint.{audit_key}={fingerprint.get(audit_key)!r} != "
                    f"manifest.{section}.{key}={expected_value!r}",
                )
        for key in ("mk_path",):
            if not fingerprint.get(key):
                res.p0("source", f"audit.fingerprint.{key} thiếu")
        final_metrics = as_dict(final.get("metrics")) if isinstance(final, dict) else {}
        audit_metrics = as_dict(audit.get("metrics"))
        if final_metrics and audit_metrics and final_metrics != audit_metrics:
            res.p0("source", "final_output.metrics != audit.metrics")
    else:
        res.p0("source", "audit.json thiếu — không kiểm được fingerprint")

    for batch in batches:
        input_data = as_dict(batch.get("input.json"))
        frames_value = as_list(input_data.get("frames"))
        scene_ids = as_list(input_data.get("scene_ids"))
        if not frames_value:
            res.p0("source", f"{batch.id}: input.json thiếu frames")
        if len(scene_ids) != len(frames_value):
            res.p0(
                "source",
                f"{batch.id}: input.scene_ids {len(scene_ids)} != frames {len(frames_value)}",
            )


def check_batches(res, batches, expected_batch_indices):
    actual = {batch.index for batch in batches if batch.index >= 0}
    expected = set(expected_batch_indices)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        res.p0(
            "source",
            f"tập batch dir không khớp expected (thiếu {missing}, thừa {extra})",
        )
    res.metrics["batches_expected"] = len(expected)
    res.metrics["batches_present"] = len(actual)


def check_trace(res, run_dir, batches, expected_batch_indices, timing):
    required = len(RUN_FILES) + len(BATCH_FILES) * len(expected_batch_indices)
    present = 0
    for name in RUN_FILES:
        path = run_dir / name
        if path.is_file():
            if name in RUN_FILES_TEXT:
                if path.stat().st_size > 0:
                    present += 1
            else:
                present += 1
    batch_by_index = {batch.index: batch for batch in batches}
    for index in expected_batch_indices:
        batch = batch_by_index.get(index)
        if batch:
            present += len(batch.present)
    res.metrics["trace_files_required"] = required
    res.metrics["trace_files_present"] = present
    pct = 100.0 if required == 0 else round(present * 100.0 / required, 2)
    res.metrics["trace_completeness_pct"] = pct
    if required == 0:
        res.p0("trace", "không có file trace nào để kiểm")
    elif present != required:
        missing = []
        for index in expected_batch_indices:
            batch = batch_by_index.get(index)
            if not batch:
                missing.append(f"batch_{index:03d}/*")
            elif batch.missing:
                missing.append(f"{batch.id}: {','.join(batch.missing)}")
        res.p0(
            "trace",
            f"trace completeness {pct}% ({present}/{required}); thiếu: {missing[:8]}",
        )
    res.metrics["report_md_required"] = False
    res.metrics["report_md_note"] = "bench không ghi report.md (report do agent khác viết)"


def check_timing(res, timing, batches, expected_batch_indices):
    if not isinstance(timing, dict):
        res.p0("trace", "timing.json thiếu/không phải object")
        return
    run_timing = as_dict(timing.get("run"))
    required_keys = (
        "context_init_ms",
        "observer_ms",
        "planner_ms",
        "writer_ms",
        "parse_ms",
        "resolve_ms",
        "validate_ms",
        "render_ms",
        "state_commit_ms",
        "batch_total_ms",
        "run_total_ms",
        "ai_calls_logic",
        "provider_fallback_events",
        "provider_requests_lower_bound",
        "provider_requests_exact",
    )
    missing = [key for key in required_keys if key not in run_timing]
    if missing:
        res.p0("trace", f"timing.run thiếu: {missing}")
    if run_timing.get("provider_requests_exact") is not False:
        res.metrics["provider_requests_exact_flag"] = run_timing.get("provider_requests_exact")
    res.metrics["provider_fallback_events"] = run_timing.get("provider_fallback_events")
    res.metrics["provider_requests_lower_bound"] = run_timing.get("provider_requests_lower_bound")
    res.metrics["provider_requests_exact"] = run_timing.get("provider_requests_exact")
    res.metrics["run_total_ms"] = run_timing.get("run_total_ms")

    stages = as_dict(timing.get("stages"))
    missing_stages = [stage for stage in STAGES if stage not in stages]
    if missing_stages:
        res.p0("trace", f"timing.stages thiếu: {missing_stages}")

    entries = as_list(timing.get("batches"))
    if len(entries) != len(expected_batch_indices):
        res.p0(
            "trace",
            f"timing.batches có {len(entries)} mục, expected {len(expected_batch_indices)}",
        )
    for pos, entry in enumerate(entries):
        entry = as_dict(entry)
        if not entry.get("batch_id"):
            res.p0("trace", f"timing.batches[{pos}] thiếu batch_id")
        entry_stages = as_dict(entry.get("stages"))
        missing_entry = [stage for stage in STAGES if stage not in entry_stages]
        if missing_entry:
            res.p0("trace", f"timing.batches[{pos}].stages thiếu: {missing_entry}")

    frames_rendered = None
    for batch in batches:
        if batch.get("renderer_output.json") is not None:
            frames_rendered = (frames_rendered or 0) + len(
                as_list(as_dict(batch.get("renderer_output.json")).get("frames"))
            )
    res.metrics["frames_rendered_by_renderer"] = frames_rendered
    if run_timing.get("run_total_ms") is not None and frames_rendered:
        res.metrics["seconds_per_frame"] = round(
            float(run_timing["run_total_ms"]) / 1000.0 / frames_rendered, 3
        )
    if entries and run_timing.get("run_total_ms") is not None:
        res.metrics["seconds_per_batch"] = round(
            float(run_timing["run_total_ms"]) / 1000.0 / len(entries), 3
        )


def check_calls(res, timing, final, batches, processed_chunks):
    expected_calls = 3 * len(processed_chunks)
    res.metrics["calls_expected"] = expected_calls
    actual = None
    if isinstance(timing, dict):
        actual = as_int(as_dict(timing.get("run")).get("ai_calls_logic"))
    if actual is None:
        res.p0("calls", "timing.run.ai_calls_logic thiếu/không phải số")
    elif actual != expected_calls:
        res.p0("calls", f"ai_calls_logic={actual} != 3×{len(processed_chunks)} lô = {expected_calls}")
    res.metrics["calls_logic"] = actual

    if isinstance(final, dict):
        meta_calls = as_int(as_dict(final.get("meta")).get("calls"))
        if meta_calls is None:
            res.p0("calls", "final_output.meta.calls thiếu")
        elif meta_calls != expected_calls:
            res.p0("calls", f"final_output.meta.calls={meta_calls} != expected {expected_calls}")
    else:
        res.p0("calls", "final_output.json thiếu — không kiểm được calls")

    per_batch = 0
    if isinstance(timing, dict):
        for entry in as_list(timing.get("batches")):
            value = as_int(as_dict(entry).get("ai_calls_logic"))
            if value is None:
                res.p0("calls", f"timing.batches[{per_batch}].ai_calls_logic thiếu")
            else:
                per_batch += value
        if per_batch != expected_calls:
            res.p0("calls", f"tổng ai_calls_logic các lô={per_batch} != expected {expected_calls}")
    if len(batches) != len(processed_chunks):
        res.p0("calls", f"số batch dir {len(batches)} != số lô cần chạy {len(processed_chunks)}")


def _raw_model_text(batch, filename):
    wrapper = as_dict(batch.get(filename))
    raw = wrapper.get("raw")
    return raw if isinstance(raw, str) else ""


def check_parse(res, batches, processed_chunks, expected_batch_indices):
    errors = 0
    chunks_by_index = dict(zip(expected_batch_indices, processed_chunks))
    for batch in batches:
        chunk = chunks_by_index.get(batch.index)
        expected_count = chunk[1] - chunk[0] if chunk is not None else 0
        observer = as_dict(batch.get("observer_parsed.json"))
        report = as_dict(observer.get("report"))
        if not report:
            res.p0("parse", f"{batch.id}: observer_parsed.report thiếu")
            errors += 1
        elif report.get("parse_failed"):
            res.p0("parse", f"{batch.id}: Observer parse_failed")
            errors += 1
        # Nguồn sự thật: đếm object frame trong raw model, không tin report tự khai.
        obs_raw = _raw_model_text(batch, "observer_raw.json")
        if obs_raw:
            raw_count = obs_raw.count('"frame_index"')
            kept = len(as_list(observer.get("frames")))
            malformed_n = len(as_list(report.get("malformed_frames")))
            reported_in_raw = as_int(report.get("frames_in_raw"))
            if raw_count != reported_in_raw:
                res.p0(
                    "parse",
                    f"{batch.id}: frames_in_raw={reported_in_raw} != {raw_count} object frame trong raw",
                )
                errors += 1
            lost = raw_count - kept - malformed_n
            if lost > 0:
                res.p0(
                    "parse",
                    f"{batch.id}: {lost} frame bị bỏ im lặng (raw {raw_count}, kept {kept}, malformed {malformed_n})",
                )
                errors += lost
            if expected_count and kept < expected_count:
                res.p0(
                    "parse",
                    f"{batch.id}: Observer giữ {kept}/{expected_count} frame của lô",
                )
                errors += expected_count - kept
        for key in ("malformed_frames",):
            if as_list(report.get(key)):
                errors += len(as_list(report.get(key)))
                res.p0("parse", f"{batch.id}: Observer {key}={len(as_list(report.get(key)))}")

        planner = as_dict(batch.get("planner_parsed.json"))
        report = as_dict(planner.get("report"))
        if not report:
            res.p0("parse", f"{batch.id}: planner_parsed.report thiếu")
            errors += 1
        else:
            if report.get("parse_failed"):
                res.p0("parse", f"{batch.id}: Planner parse_failed")
                errors += 1
            planner_errors = as_list(report.get("errors"))
            if planner_errors:
                # Lỗi schema được report rõ (vd model trả lặp frame_index) không
                # phải silent loss; frame vẫn có thể đủ. Chỉ fail khi thiếu frame.
                res.metrics["planner_parse_errors"] = len(planner_errors)
            plan_raw = _raw_model_text(batch, "planner_raw.json")
            if plan_raw:
                raw_count = plan_raw.count('"frame_index"')
                kept = len(as_list(planner.get("frames")))
                reported_in_raw = as_int(report.get("frames_in_raw"))
                if raw_count != reported_in_raw:
                    res.p0(
                        "parse",
                        f"{batch.id}: planner frames_in_raw={reported_in_raw} != {raw_count} object frame trong raw",
                    )
                    errors += 1
                if expected_count and kept < expected_count:
                    res.p0(
                        "parse",
                        f"{batch.id}: Planner giữ {kept}/{expected_count} frame của lô",
                    )
                    errors += expected_count - kept
                lost = raw_count - kept - len(planner_errors)
                if lost > 0:
                    res.p0(
                        "parse",
                        f"{batch.id}: Planner bỏ im lặng {lost} frame (raw {raw_count}, kept {kept})",
                    )
                    errors += lost

        writer = as_dict(batch.get("writer_parsed.json"))
        report = as_dict(writer.get("report"))
        if not report:
            res.p0("parse", f"{batch.id}: writer_parsed.report thiếu")
            errors += 1
        else:
            if report.get("parse_failed"):
                res.p0("parse", f"{batch.id}: Writer parse_failed")
                errors += 1
            for key in ("malformed_frames",):
                if as_list(report.get(key)):
                    errors += len(as_list(report.get(key)))
                    res.p0("parse", f"{batch.id}: Writer {key}={len(as_list(report.get(key)))}")
            # `empty_frames` là frame rỗng hợp lệ (SILENT/CONTINUATION); prose bắt
            # buộc do writer_validator + gate prose xử lý, không phải parse error.
            res.metrics.setdefault("writer_empty_frames", []).extend(as_list(report.get("empty_frames")))

        warning_codes = [w.get("code") for w in as_list(as_dict(batch.get("warnings.json")).get("warnings"))]
        parse_codes = [code for code in warning_codes if str(code).endswith("_PARSE_FAILED")]
        if parse_codes:
            errors += len(parse_codes)
            res.p0("parse", f"{batch.id}: parse error code {parse_codes}")
    res.metrics["silent_parse_errors"] = errors


def check_frames(res, final, expected_frames, batches, narration_text):
    if not isinstance(final, dict):
        res.p0("frames", "final_output.json thiếu/không phải object")
        return {}
    frames = [f for f in as_list(final.get("frames")) if isinstance(f, dict)]
    res.metrics["frames_output"] = len(frames)
    res.metrics["frames_expected"] = len(expected_frames)

    indices = []
    invalid = 0
    for frame in frames:
        idx = as_int(frame.get("frame_index"))
        if idx is None:
            invalid += 1
            continue
        indices.append(idx)
        if not isinstance(frame.get("text"), str):
            res.p0("frames", f"F{idx}: thiếu field text")
        if not isinstance(frame.get("resolved_plan"), dict):
            res.p0("frames", f"F{idx}: thiếu resolved_plan (schema resolved_plan/v1)")
        else:
            resolved = frame["resolved_plan"]
            if as_int(resolved.get("frame_index")) != idx:
                res.p0("frames", f"F{idx}: resolved_plan.frame_index không khớp")
            for key in ("dialogues", "characters", "warnings"):
                if not isinstance(resolved.get(key), list):
                    res.p0("frames", f"F{idx}: resolved_plan.{key} thiếu/không phải list")
        for key in ("dialogues", "characters", "speakers", "warning_codes"):
            if not isinstance(frame.get(key), list):
                res.p0("frames", f"F{idx}: field {key} thiếu/không phải list")
        if not isinstance(frame.get("prose"), str):
            res.p0("frames", f"F{idx}: thiếu field prose")
        if frame.get("stage") not in ("success", "degraded", "failed"):
            res.p0("frames", f"F{idx}: stage thiếu/không hợp lệ ({frame.get('stage')!r})")
    if invalid:
        res.p0("frames", f"{invalid} frame thiếu frame_index")
    duplicates = [idx for idx, count in Counter(indices).items() if count > 1]
    if duplicates:
        res.p0("frames", f"frame_index trùng: {sorted(duplicates)[:10]}")
    res.metrics["frames_parsed"] = len(set(indices))

    expected = list(expected_frames)
    missing = sorted(set(expected) - set(indices))
    unexpected = sorted(set(indices) - set(expected))
    if len(frames) != len(expected) or set(indices) != set(expected):
        res.p0(
            "frames",
            f"frames rendered {len(frames)} (unique {len(set(indices))}) != expected {len(expected)}",
        )
    if unexpected:
        res.p0("frames", f"frame ngoài expected: {unexpected[:10]}")

    # Missing frame chỉ được chấp nhận khi batch chứa nó có warning giải thích.
    explained = []
    unexplained = []
    for idx in missing:
        batch = next(
            (b for b in batches if idx in set(as_int(x) for x in as_list(as_dict(b.get("input.json")).get("frames")))),
            None,
        )
        if batch is not None and batch_explains_frame(batch, idx):
            explained.append(idx)
        else:
            unexplained.append(idx)
    res.metrics["frames_missing"] = len(missing)
    res.metrics["frames_missing_explained"] = explained
    res.metrics["unexplained_missing_frames"] = len(unexplained)
    if unexplained:
        res.p0("frames", f"missing frame không có giải thích: {unexplained[:10]}")

    # Writer parse: mỗi frame trong input phải có entry, trừ khi có warning.
    for batch in batches:
        parsed = as_dict(batch.get("writer_parsed.json"))
        input_data = as_dict(batch.get("input.json"))
        input_frames = [as_int(x) for x in as_list(input_data.get("frames")) if as_int(x) is not None]
        parsed_indices = [
            as_int(f.get("frame_index"))
            for f in as_list(parsed.get("frames"))
            if isinstance(f, dict) and as_int(f.get("frame_index")) is not None
        ]
        dup = [idx for idx, count in Counter(parsed_indices).items() if count > 1]
        if dup:
            res.p0("frames", f"{batch.id}: Writer trả frame trùng {dup}")
        unknown = sorted(set(parsed_indices) - set(input_frames))
        if unknown:
            res.p0("frames", f"{batch.id}: Writer trả frame ngoài lô {unknown}")
        for idx in sorted(set(input_frames) - set(parsed_indices)):
            if not batch_explains_frame(batch, idx, {"WRITER_FRAME_MISSING"}):
                res.p0("frames", f"{batch.id}: Writer thiếu frame F{idx} không warning")

    # final_narration.txt phải có đủ dòng F0..F(N-1) và frame expected không bị
    # đánh dấu "không có trong run này".
    if narration_text:
        line_indices = []
        for line in narration_text.splitlines():
            match = re.match(r"^F(\d+):", line.strip())
            if match:
                line_indices.append(int(match.group(1)))
        # bench luôn ghi đủ F0..F(N-1), kể cả frame không render.
        total_needed = (max(expected_frames) + 1) if expected_frames else 0
        if total_needed and set(line_indices) != set(range(total_needed)):
            res.p0(
                "trace",
                f"final_narration.txt thiếu/có dòng lạ (cần F0..F{total_needed - 1}, "
                f"nhận {len(line_indices)} dòng)",
            )
        for line in narration_text.splitlines():
            match = re.match(r"^F(\d+):\s*(.*)$", line.strip())
            if not match:
                continue
            idx = int(match.group(1))
            content = match.group(2)
            if idx in set(expected_frames) and "không có trong run này" in content:
                res.p0("frames", f"F{idx} expected nhưng final_narration ghi không có trong run")
        res.metrics["final_narration_missing_doc_note"] = bool(
            narration_text and "không có trong run này" in narration_text
        )

    return {as_int(frame.get("frame_index")): frame for frame in frames if as_int(frame.get("frame_index")) is not None}


def batch_explains_frame(batch: Batch, idx: int, codes=FRAME_MISSING_EXPLAIN) -> bool:
    warnings = as_list(as_dict(batch.get("warnings.json")).get("warnings"))
    for warning in warnings:
        warning = as_dict(warning)
        if warning.get("code") not in codes:
            continue
        frame_index = as_int(warning.get("frame_index"))
        if frame_index is None or frame_index == idx:
            return True
    return False


def collect_ocr(res, batches, expected_frames):
    ocr_by_frame = {}
    for batch in batches:
        input_data = as_dict(batch.get("input.json"))
        for evidence in as_list(input_data.get("evidence")):
            evidence = as_dict(evidence)
            idx = as_int(evidence.get("frame_index"))
            if idx is None:
                continue
            if idx in ocr_by_frame:
                res.p0("source", f"F{idx}: OCR xuất hiện ở nhiều batch")
            items = []
            for pos, item in enumerate(as_list(evidence.get("ocr"))):
                item = as_dict(item)
                item_index = as_int(item.get("index"), pos)
                items.append(
                    {
                        "index": item_index,
                        "kind": item.get("kind") or "",
                        "text": item.get("text") or "",
                        "translated_vi": item.get("translated_vi") or "",
                        "ocr_id": item.get("ocr_id") or f"F{idx}:{item_index}",
                    }
                )
            ocr_by_frame[idx] = items
    missing = [idx for idx in expected_frames if idx not in ocr_by_frame]
    if missing:
        res.p0("trace", f"thiếu OCR gốc cho frame {missing[:10]}")
    res.metrics["ocr_frames_found"] = len(ocr_by_frame)
    return ocr_by_frame


def audit_match(quotes, expected):
    """Bản Python của AuditAccum::observe_frame (quote/OCR matching)."""
    used = [False] * len(expected)
    keys = [alnum_key(text) for _, text in expected]
    positions = []
    missing = 0
    duplicate = 0
    unmatched_quotes = []
    for quote in quotes:
        key = alnum_key(quote)
        found = None
        for pos, candidate in enumerate(keys):
            if not used[pos] and candidate == key:
                found = pos
                break
        if found is not None:
            used[found] = True
            positions.append(expected[found][0])
        elif any(candidate == key for candidate in keys):
            duplicate += 1
        else:
            missing += 1
            unmatched_quotes.append(quote)
    for pos, _ in enumerate(expected):
        if not used[pos]:
            missing += 1
    sorted_positions = sorted(positions)
    order_bad = positions != sorted_positions
    return {
        "quotes": len(quotes),
        "missing": missing,
        "duplicate": duplicate,
        "order_bad": order_bad,
        "positions": positions,
        "unmatched_quotes": unmatched_quotes,
        "unrendered": [expected[pos][0] for pos, flag in enumerate(used) if not flag],
    }


def check_ocr(res, frames, ocr_by_frame, audit, batches=()):
    total_quotes = 0
    total_missing = 0
    total_duplicate = 0
    total_modified = 0
    total_expected = 0
    total_unmatched = 0
    order_bad_frames = []
    unexplained_missing = []
    dialogue_id_dups = 0
    per_frame = {}

    for idx, frame in frames.items():
        text = frame.get("text") or ""
        quotes = extract_quotes(text)
        items = ocr_by_frame.get(idx, [])
        expected = []
        for item in items:
            if item["kind"] in ("dialogue", "inner_thought") and has_alnum(preferred_text(item)):
                expected.append((item["index"], preferred_text(item)))
        result = audit_match(quotes, expected)
        per_frame[idx] = result
        total_quotes += result["quotes"]
        total_missing += result["missing"]
        total_duplicate += result["duplicate"]
        total_expected += len(expected)
        if result["order_bad"]:
            order_bad_frames.append(idx)

        # Quote không khớp bất kỳ OCR nào trong frame = bị sửa/bịa.
        all_keys = {alnum_key(preferred_text(item)) for item in items if has_alnum(preferred_text(item))}
        modified = [quote for quote in quotes if alnum_key(quote) not in all_keys]
        total_modified += len(modified)
        total_unmatched += len(result["unmatched_quotes"])
        if modified:
            res.metrics.setdefault("ocr_modified_frames", []).append(idx)
            res.p0(
                "ocr",
                f"F{idx}: quote không khớp OCR gốc (modified/added): {modified[:3]}",
            )

        # Unrendered speech chỉ được chấp nhận khi có warning giải thích.
        if result["unrendered"]:
            codes = set(as_list(frame.get("warning_codes")))
            resolved = as_dict(frame.get("resolved_plan"))
            for warning in as_list(resolved.get("warnings")):
                code = as_dict(warning).get("code")
                if code:
                    codes.add(code)
            for batch in batches:
                input_frames = set(
                    as_int(x)
                    for x in as_list(as_dict(batch.get("input.json")).get("frames"))
                    if as_int(x) is not None
                )
                if idx not in input_frames:
                    continue
                for warning in as_list(as_dict(batch.get("warnings.json")).get("warnings")):
                    warning = as_dict(warning)
                    frame_index = as_int(warning.get("frame_index"))
                    if warning.get("code") and (frame_index is None or frame_index == idx):
                        codes.add(warning["code"])
            explained = bool(codes & {"WRITER_QUOTE_MISSING", "PLANNER_DIALOGUE_DROPPED"})
            unexplained_missing.extend(idx for _ in result["unrendered"] if not explained)

        # Duplicate OCR id trong dialogues[].
        dialogues = frame_dialogues(frame)
        ocr_ids = [d.get("ocr_id") for d in dialogues if d.get("ocr_id")]
        for ocr_id, count in Counter(ocr_ids).items():
            if count > 1:
                dialogue_id_dups += count - 1
                res.p0("dialogue_duplication", f"F{idx}: ocr_id {ocr_id!r} xuất hiện {count} lần")

    res.metrics["ocr_items"] = sum(len(items) for items in ocr_by_frame.values())
    res.metrics["speech_expected"] = total_expected
    res.metrics["quotes_rendered"] = total_quotes
    res.metrics["quotes_missing"] = total_missing
    res.metrics["quotes_unmatched_to_ocr"] = total_unmatched
    res.metrics["quotes_modified"] = total_modified
    res.metrics["quotes_duplicate"] = total_duplicate
    res.metrics["quote_order_bad_frames"] = order_bad_frames
    res.metrics["unexplained_missing_dialogue_quotes"] = len(unexplained_missing)
    res.metrics["dialogue_id_duplicates"] = dialogue_id_dups

    if total_duplicate:
        res.p0("dialogue_duplication", f"quote trùng nguồn: {total_duplicate} (hai OCR id khác nhau cùng text được phép)")
    if order_bad_frames:
        res.metrics["quote_order_violation_frames"] = order_bad_frames
    if unexplained_missing:
        res.p0(
            "ocr",
            f"thiếu quote lời nói không warning ở frame {sorted(set(unexplained_missing))[:10]}",
        )

    # Đối chiếu audit.json tự khai (không tin artifact tự chấm).
    recomputed = {
        "frames_expected": res.metrics.get("frames_expected"),
        "frames_output": res.metrics.get("frames_output"),
        "quotes": total_quotes,
        "missing": total_missing,
        "duplicate": total_duplicate,
    }
    if isinstance(audit, dict):
        metrics = as_dict(audit.get("metrics"))
        if not metrics:
            res.p0("source", "audit.metrics thiếu")
        else:
            for key, value in recomputed.items():
                if key not in metrics:
                    res.p0("source", f"audit.metrics.{key} thiếu")
                elif metrics.get(key) != value:
                    res.p0(
                        "source",
                        f"audit.metrics.{key}={metrics.get(key)!r} != recomputed {value!r}",
                    )
            audit_order = as_list(metrics.get("order_bad"))
            if sorted(as_int(x) for x in audit_order if as_int(x) is not None) != sorted(order_bad_frames):
                res.p0(
                    "source",
                    f"audit.metrics.order_bad={audit_order} != recomputed {order_bad_frames}",
                )


def check_prose(res, frames, batches, expected_frames):
    needs = set()
    for batch in batches:
        validated = as_dict(batch.get("writer_validated.json"))
        if not validated:
            res.p0("trace", f"{batch.id}: writer_validated.json thiếu")
            continue
        for idx in as_list(validated.get("needs_prose_frames")):
            value = as_int(idx)
            if value is not None:
                needs.add(value)
    needs &= set(expected_frames)
    missing = []
    unexplained = []
    for idx in sorted(needs):
        frame = frames.get(idx)
        if frame is None:
            continue  # missing frame đã có gate riêng
        prose = frame.get("prose")
        if not isinstance(prose, str):
            missing.append(idx)
            unexplained.append(idx)
            continue
        if prose.strip():
            continue
        missing.append(idx)
        codes = set(as_list(frame.get("warning_codes")))
        resolved = as_dict(frame.get("resolved_plan"))
        for warning in as_list(resolved.get("warnings")):
            code = as_dict(warning).get("code")
            if code:
                codes.add(code)
        batch = next(
            (
                b
                for b in batches
                if idx in set(as_int(x) for x in as_list(as_dict(b.get("input.json")).get("frames")))
            ),
            None,
        )
        batch_codes = set()
        if batch is not None:
            for warning in as_list(as_dict(batch.get("warnings.json")).get("warnings")):
                warning = as_dict(warning)
                frame_index = as_int(warning.get("frame_index"))
                if frame_index is None or frame_index == idx:
                    if warning.get("code"):
                        batch_codes.add(warning["code"])
        codes |= batch_codes
        explained = bool(codes & PROSE_MISSING_EXPLAIN) and frame.get("stage") != "success"
        if not explained:
            unexplained.append(idx)
    res.metrics["required_prose_frames"] = len(needs)
    res.metrics["missing_required_prose_frames"] = missing
    res.metrics["unexplained_missing_required_prose"] = len(unexplained)
    if unexplained:
        res.p0("prose", f"frame cần prose nhưng rỗng/không giải thích: {unexplained[:10]}")

    # frame cần prose phải có ít nhất 1 beat prose theo renderer? (trace-level)
    for batch in batches:
        renderer = as_dict(batch.get("renderer_output.json"))
        for entry in as_list(renderer.get("frames")):
            entry = as_dict(entry)
            idx = as_int(entry.get("frame_index"))
            if idx in needs and not as_list(entry.get("writer_beats")):
                res.p0("prose", f"{batch.id}: F{idx} cần prose nhưng writer_beats rỗng")


def check_refs(res, frames, batches):
    total = 0
    silent = 0
    resolved_refs = 0
    invalid_refs = 0
    for idx, frame in frames.items():
        for dialogue in frame_dialogues(frame):
            ref = dialogue.get("speaker_visual_ref") or ""
            track = dialogue.get("speaker_track_id") or dialogue.get("speaker_entity_id") or ""
            reasons = [r for r in as_list(dialogue.get("reason_codes")) if r]
            if "INVALID_VISUAL_REF" in reasons:
                invalid_refs += 1
            status = dialogue.get("resolution_status") or ""
            if ref:
                total += 1
                if track:
                    resolved_refs += 1
                elif not reasons:
                    silent += 1
                    res.p0(
                        "refs",
                        f"F{idx}: dialogue OCR {dialogue.get('ocr_id')!r} ref {ref!r} chưa resolve "
                        "nhưng không có reason code",
                    )
            if status == "unresolved" and not reasons:
                silent += 1
                res.p0(
                    "refs",
                    f"F{idx}: dialogue OCR {dialogue.get('ocr_id')!r} unresolved nhưng không có reason code",
                )
        for character in frame_characters(frame):
            character = as_dict(character)
            ref = character.get("visual_ref") or ""
            track = character.get("track_id") or ""
            reasons = [r for r in as_list(character.get("reason_codes")) if r]
            if "INVALID_VISUAL_REF" in reasons:
                invalid_refs += 1
            if ref:
                total += 1
                if track:
                    resolved_refs += 1
                elif not reasons:
                    silent += 1
                    res.p0(
                        "refs",
                        f"F{idx}: character ref {ref!r} không có track và không có reason code",
                    )

    # Planner → resolved: dialogue bị bỏ phải có warning PLANNER_DIALOGUE_DROPPED.
    for batch in batches:
        planner = as_dict(batch.get("planner_parsed.json"))
        resolved_plan = as_dict(batch.get("planner_resolved.json"))
        if not planner or not resolved_plan:
            continue
        resolved_by_frame = {
            as_int(frame.get("frame_index")): as_dict(frame)
            for frame in as_list(resolved_plan.get("frames"))
            if as_int(as_dict(frame).get("frame_index")) is not None
        }
        warning_indices = set()
        for warning in as_list(as_dict(batch.get("warnings.json")).get("warnings")):
            warning = as_dict(warning)
            if warning.get("code") == "PLANNER_DIALOGUE_DROPPED":
                frame_index = as_int(warning.get("frame_index"))
                if frame_index is not None:
                    warning_indices.add(frame_index)
        for frame in as_list(planner.get("frames")):
            frame = as_dict(frame)
            idx = as_int(frame.get("frame_index"))
            if idx is None:
                idx = parse_frame_from_id(frame.get("frame_id"))
            if idx is None or idx not in resolved_by_frame:
                continue
            resolved_frame = resolved_by_frame[idx]
            planner_indices = set()
            for dialogue in as_list(frame.get("dialogues")):
                dialogue = as_dict(dialogue)
                ocr_index = as_int(dialogue.get("ocr_index"))
                if ocr_index is None:
                    _, ocr_index = parse_ocr_ref(frame.get("frame_id"), dialogue.get("ocr_id"))
                if ocr_index is not None:
                    planner_indices.add(ocr_index)
            resolved_indices = {
                as_int(dialogue.get("ocr_index"))
                for dialogue in as_list(resolved_frame.get("dialogues"))
                if as_int(as_dict(dialogue).get("ocr_index")) is not None
            }
            for ocr_index in sorted(planner_indices - resolved_indices):
                if idx not in warning_indices:
                    silent += 1
                    res.p0(
                        "refs",
                        f"{batch.id}: F{idx} bỏ dialogue OCR {ocr_index} không warning",
                    )
    res.metrics["visual_refs_total"] = total
    res.metrics["invalid_visual_refs"] = invalid_refs
    res.metrics["invalid_refs_resolved"] = resolved_refs
    res.metrics["invalid_refs_silent"] = silent


def check_confirmed(res, frames):
    total = 0
    preserved = 0
    lost = 0
    for idx, frame in frames.items():
        dialogues = frame_dialogues(frame)
        speakers = as_list(frame.get("speakers"))
        confirmed_notes = [
            as_dict(note)
            for note in speakers
            if as_dict(note).get("status") == "confirmed" and (as_dict(note).get("name") or "").strip()
        ]
        labels = set()
        for dialogue in dialogues:
            dialogue = as_dict(dialogue)
            label = (dialogue.get("speaker_name") or "").strip() or (dialogue.get("speaker_handle") or "").strip()
            if label:
                labels.add(label)
        text = frame.get("text") or ""
        text_tokens = set(name_tokens(text))
        ambiguous = len(labels) >= 2 and bool(text.strip())
        for dialogue in dialogues:
            dialogue = as_dict(dialogue)
            if "speaker_status" not in dialogue and dialogue.get("resolution_status") == "confirmed":
                total += 1
                lost += 1
                res.p0(
                    "confirmed_speakers",
                    f"F{idx}: dialogue {dialogue.get('ocr_id')!r} confirmed nhưng thiếu speaker_status",
                )
                continue
            if dialogue.get("speaker_status") != "confirmed":
                continue
            total += 1
            name = (dialogue.get("speaker_name") or "").strip()
            ocr_index = as_int(dialogue.get("ocr_index"))
            match = any(
                as_int(note.get("index")) == ocr_index
                and (note.get("name") or "").strip() == name
                for note in confirmed_notes
            ) if name else False
            if not name:
                lost += 1
                res.p0("confirmed_speakers", f"F{idx}: speaker confirmed nhưng speaker_name rỗng")
                continue
            if not match:
                lost += 1
                res.p0(
                    "confirmed_speakers",
                    f"F{idx}: dialogue OCR {dialogue.get('ocr_id')!r} confirmed {name!r} "
                    "nhưng speakers[] không giữ metadata",
                )
                continue
            tokens = [tok for tok in name_tokens(name) if len(tok) >= 2]
            # Inner thought có thể chỉ đọc "Thầm nghĩ: …" theo thiết kế; chỉ áp
            # luật text cho lời thoại nói thành tiếng.
            spoken = (dialogue.get("dialogue_type") or dialogue.get("type") or "") != "inner_thought"
            if ambiguous and spoken and tokens and not any(tok in text_tokens for tok in tokens):
                lost += 1
                res.p0(
                    "confirmed_speakers",
                    f"F{idx}: confirmed {name!r} mất khỏi text trong frame có ≥2 người nói",
                )
                continue
            preserved += 1
    res.metrics["confirmed_dialogues"] = total
    res.metrics["confirmed_speakers_preserved"] = preserved
    res.metrics["confirmed_speakers_lost"] = lost


def check_scene_archive(res, frames, batches, expected_batch_indices, final=None):
    used_scenes = sorted(
        {frame.get("scene_id") for frame in frames.values() if (frame.get("scene_id") or "").strip()}
    )
    state_after = None
    for batch in reversed([b for b in batches if b.index in expected_batch_indices]):
        state_after = batch.get("state_after.json")
        if state_after is not None:
            break
    if state_after is None:
        if expected_batch_indices:
            res.p0("scene_archive", "không đọc được state_after của lô cuối")
        res.metrics["scenes_used"] = len(used_scenes)
        res.metrics["scenes_archived"] = None
        return
    state = as_dict(as_dict(state_after).get("state"))
    archived = {
        as_dict(scene).get("scene_id")
        for scene in as_list(state.get("scenes"))
        if as_dict(scene).get("scene_id")
    }
    missing = [scene for scene in used_scenes if scene not in archived]
    res.metrics["scenes_used"] = len(used_scenes)
    res.metrics["scenes_archived"] = len(archived)
    res.metrics["scenes_missing_from_archive"] = missing
    if missing:
        res.p0("scene_archive", f"scene dùng trong run nhưng mất khỏi archive: {missing}")

    # committed_scenes của từng batch (meta.batches) phải nằm trong archive cuối.
    for batch_meta in as_list(as_dict(as_dict(final).get("meta")).get("batches")):
        batch_meta = as_dict(batch_meta)
        lost = [
            scene
            for scene in as_list(batch_meta.get("committed_scenes"))
            if scene and scene not in archived
        ]
        if lost:
            res.p0(
                "scene_archive",
                f"{batch_meta.get('batch_id')}: committed_scenes {lost} không có trong archive cuối",
            )

    # Event archive là P1/informational (spec P0 chỉ nêu scene).
    used_events = {
        frame.get("event_id").strip()
        for frame in frames.values()
        if (frame.get("event_id") or "").strip()
    }
    archived_events = {
        as_dict(event).get("event_id")
        for event in as_list(state.get("event_archive"))
        if as_dict(event).get("event_id")
    }
    res.metrics["events_used"] = len(used_events)
    res.metrics["events_archived"] = len(archived_events)
    res.metrics["events_missing_from_archive"] = sorted(used_events - archived_events)


def check_stages(res, batches, audit, timing):
    all_worst = "success"
    audit_worst = "success"
    batch_stages = {}
    failed_stages = []
    for batch in batches:
        warnings = as_dict(batch.get("warnings.json"))
        stages = as_dict(warnings.get("stages"))
        missing = [stage for stage in STAGES if stage not in stages]
        if missing:
            res.p0("trace", f"{batch.id}: warnings.stages thiếu {missing}")
            continue
        batch_stage = warnings.get("batch_stage")
        # bench tính batch_stage từ observer/planner_parse/writer/writer_validator/
        # renderer; planner_resolve và state_commit được trace riêng (SPEC §6.2).
        batch_keys = ("observer", "planner_parse", "writer", "writer_validator", "renderer")
        expected_batch = worst_stage(stages, batch_keys)
        if batch_stage != expected_batch:
            res.p0(
                "source",
                f"{batch.id}: batch_stage={batch_stage!r} != worst(stages) {expected_batch!r}",
            )
        if batch_stage == "failed":
            # Batch FAILED là dữ liệu chưa hoàn tất: không được coi là run đạt P0,
            # dù mọi mất mát cục bộ đã có warning giải thích.
            res.p0("stages", f"{batch.id}: batch FAILED (stages={stages})")
        for stage in STAGES:
            if stages.get(stage) == "failed":
                failed_stages.append(f"{batch.id}/{stage}")
        audit_worst = max(audit_worst, str(batch_stage), key=stage_rank)
        all_worst = max(all_worst, worst_stage(stages), key=stage_rank)
        batch_stages[batch.id] = {
            "batch_stage": batch_stage,
            **{stage: stages.get(stage) for stage in STAGES},
        }
    res.metrics["batch_stages"] = batch_stages
    res.metrics["stages"] = as_dict(timing.get("stages")) if isinstance(timing, dict) else {}
    res.metrics["worst_stage"] = all_worst
    if failed_stages:
        res.p0("stages", f"stage FAILED trong trace: {failed_stages}")

    if isinstance(audit, dict):
        audit_stage = audit.get("stage")
        res.metrics["audit_stage"] = audit_stage
        # audit_verdict của bench chỉ tính batch_stage (không gồm planner_resolve /
        # state_commit), nên so audit.stage với worst batch_stage, không với all_worst.
        if audit_stage != audit_worst:
            res.p0(
                "source",
                f"audit.stage={audit_stage!r} != worst batch_stage {audit_worst!r}",
            )
        reasons = as_list(audit.get("reasons"))
        if audit_stage == "failed" and not reasons:
            res.p0("source", "audit.stage=failed nhưng audit.reasons rỗng")
    else:
        res.p0("source", "audit.json thiếu — không kiểm được stage")

    if isinstance(timing, dict):
        run_stages = as_dict(timing.get("stages"))
        for stage in STAGES:
            if not batches:
                continue
            expected = "success"
            for batch in batches:
                expected = max(
                    expected,
                    str(as_dict(as_dict(batch.get("warnings.json")).get("stages")).get(stage)),
                    key=stage_rank,
                )
            if run_stages.get(stage) != expected:
                res.p0(
                    "source",
                    f"timing.stages.{stage}={run_stages.get(stage)!r} != worst batch {expected!r}",
                )


def check_hidden_fallback(res, batches, timing, final):
    violations = 0
    timing_batches = {}
    if isinstance(timing, dict):
        for entry in as_list(timing.get("batches")):
            entry = as_dict(entry)
            timing_batches[entry.get("batch_id")] = entry
    for batch in batches:
        warnings = as_dict(batch.get("warnings.json"))
        batch_stage = warnings.get("batch_stage")
        codes = [
            as_dict(warning).get("code")
            for warning in as_list(warnings.get("warnings"))
        ]
        fallback_codes = sorted({code for code in codes if code in FALLBACK_CODES})
        renderer = as_dict(batch.get("renderer_output.json"))
        emergency = len(
            [entry for entry in as_list(renderer.get("frames")) if as_dict(entry).get("emergency")]
        )
        timing_entry = timing_batches.get(batch.id, {})
        provider_fallbacks = as_int(timing_entry.get("provider_fallback_events"), 0) or 0
        if batch_stage == "success" and (fallback_codes or emergency or provider_fallbacks):
            violations += 1
            res.p0(
                "hidden_fallback",
                f"{batch.id}: batch success nhưng có fallback/emergency "
                f"(codes={fallback_codes[:5]}, emergency={emergency}, provider_fallbacks={provider_fallbacks})",
            )
        for entry in as_list(renderer.get("frames")):
            entry = as_dict(entry)
            if entry.get("emergency") and entry.get("stage") == "success":
                violations += 1
                res.p0(
                    "hidden_fallback",
                    f"{batch.id}: F{entry.get('frame_index')} emergency nhưng frame stage success",
                )
            frame_codes = set(as_list(entry.get("warning_codes")))
            warning_texts = [str(w) for w in as_list(entry.get("warnings"))]
            has_backfill = any("thiếu quote index" in text for text in warning_texts)
            if frame_codes & {"RENDERER_QUOTE_BACKFILL", "RENDERER_PROSE_DROPPED"} and entry.get("stage") == "success":
                violations += 1
                res.p0(
                    "hidden_fallback",
                    f"{batch.id}: F{entry.get('frame_index')} có fallback code nhưng stage success",
                )
            if has_backfill and entry.get("stage") == "success":
                violations += 1
                res.p0(
                    "hidden_fallback",
                    f"{batch.id}: F{entry.get('frame_index')} renderer phải bù quote nhưng stage success",
                )
    res.metrics["hidden_fallback_success"] = violations

    # final_output.meta.batches stages phải khớp warnings.json.
    if isinstance(final, dict):
        meta_batches = as_list(as_dict(final.get("meta")).get("batches"))
        if len(meta_batches) != len(batches):
            res.p0(
                "source",
                f"final_output.meta.batches {len(meta_batches)} != batch dirs {len(batches)}",
            )
        for entry in meta_batches:
            entry = as_dict(entry)
            batch = next((b for b in batches if b.id == entry.get("batch_id")), None)
            if batch is None:
                continue
            warnings = as_dict(batch.get("warnings.json"))
            if as_dict(entry.get("stages")) != as_dict(warnings.get("stages")):
                res.p0(
                    "source",
                    f"{batch.id}: meta.batches.stages != warnings.stages",
                )
            meta_stage = entry.get("stage")
            if meta_stage != warnings.get("batch_stage"):
                res.p0(
                    "source",
                    f"{batch.id}: meta.batches.stage={meta_stage!r} != warnings.batch_stage",
                )


def collect_renderer_metrics(res, batches):
    metadata_cov = []
    label_cov = []
    change_cov = []
    unresolved = 0
    for batch in batches:
        renderer = as_dict(batch.get("renderer_output.json"))
        for entry in as_list(renderer.get("frames")):
            entry = as_dict(entry)
            if isinstance(entry.get("speaker_metadata_coverage"), (int, float)):
                metadata_cov.append(float(entry["speaker_metadata_coverage"]))
            if isinstance(entry.get("spoken_label_coverage"), (int, float)):
                label_cov.append(float(entry["spoken_label_coverage"]))
            if isinstance(entry.get("speaker_change_label_coverage"), (int, float)):
                change_cov.append(float(entry["speaker_change_label_coverage"]))
            unresolved += len(as_list(entry.get("unresolved_speakers")))
    res.metrics["speaker_metadata_coverage_min"] = min(metadata_cov) if metadata_cov else None
    res.metrics["spoken_label_coverage_min"] = min(label_cov) if label_cov else None
    res.metrics["speaker_change_label_coverage_min"] = min(change_cov) if change_cov else None
    res.metrics["renderer_unresolved_speakers"] = unresolved


def baseline_named_frames():
    try:
        text = BASELINE_NAMED_FILE.read_text(encoding="utf-8")
        match = re.search(r"frames_named\s+(\d+)\s*/\s*(\d+)", text)
        if match and int(match.group(2)) == 50:
            return int(match.group(1)), str(BASELINE_NAMED_FILE)
    except OSError:
        pass
    return BASELINE_NAMED_SPEC, "SPEC §28 P1 (baseline 26/50)"


def named_gate_failure(named: int, limit: int, frame_count: int):
    """Trả message lỗi P1 hoặc None. Tách hàm để self-test kiểm logic ngưỡng."""
    if limit != 50 or frame_count != 50:
        return None
    baseline, _ = baseline_named_frames()
    if named < baseline:
        return f"named frames {named}/50 < baseline {baseline}/50 (không hạ ngưỡng)"
    return None


def check_p1(res, frames, limit, manifest, audit):
    dialogue_total = 0
    with_record = 0
    with_attribution = 0
    confirmed_total = 0
    confirmed_with_name = 0
    unresolved_total = 0
    unresolved_with_reason = 0
    named = 0
    named_by_entity = 0
    named_by_speaker = 0
    tracked = 0

    for idx, frame in frames.items():
        dialogues = frame_dialogues(frame)
        characters = frame_characters(frame)
        has_entity = any((as_dict(c).get("entity_id") or "").strip() for c in characters)
        has_track = any((as_dict(c).get("track_id") or "").strip() for c in characters)
        has_speaker = any(
            as_dict(d).get("speaker_status") == "confirmed"
            and (as_dict(d).get("speaker_name") or "").strip()
            for d in dialogues
        )
        if has_entity:
            named_by_entity += 1
        if has_speaker:
            named_by_speaker += 1
        if has_entity or has_speaker:
            named += 1
        if has_track:
            tracked += 1

        for dialogue in dialogues:
            dialogue = as_dict(dialogue)
            dialogue_total += 1
            status = (dialogue.get("resolution_status") or "").strip()
            track = (dialogue.get("speaker_track_id") or "").strip()
            entity = (dialogue.get("speaker_entity_id") or "").strip()
            handle = (dialogue.get("speaker_handle") or "").strip()
            reasons = [r for r in as_list(dialogue.get("reason_codes")) if r]
            if status:
                with_record += 1
            else:
                res.p1("attribution", f"F{idx}: dialogue {dialogue.get('ocr_id')!r} thiếu resolution_status")
            if track or entity or handle or reasons:
                with_attribution += 1
            else:
                res.p1(
                    "attribution",
                    f"F{idx}: dialogue {dialogue.get('ocr_id')!r} không có attribution record",
                )
            if status == "unresolved":
                unresolved_total += 1
                if reasons:
                    unresolved_with_reason += 1
                else:
                    res.p1(
                        "unresolved_reason",
                        f"F{idx}: dialogue {dialogue.get('ocr_id')!r} unresolved không có lý do",
                    )
            if dialogue.get("speaker_status") == "confirmed":
                confirmed_total += 1
                if (dialogue.get("speaker_name") or "").strip():
                    confirmed_with_name += 1
                else:
                    res.p1(
                        "metadata",
                        f"F{idx}: dialogue {dialogue.get('ocr_id')!r} confirmed nhưng mất speaker_name",
                    )

    res.metrics["frames_named"] = named
    res.metrics["frames_named_definition"] = (
        "frame có ≥1 character entity_id hoặc ≥1 dialogue speaker_status=confirmed có tên"
    )
    res.metrics["frames_named_by_entity"] = named_by_entity
    res.metrics["frames_named_by_confirmed_speaker"] = named_by_speaker
    res.metrics["frames_tracked"] = tracked
    res.metrics["dialogues"] = dialogue_total
    res.metrics["dialogues_with_attribution_record"] = with_record
    res.metrics["dialogues_with_attribution"] = with_attribution
    res.metrics["speaker_attribution_coverage_pct"] = (
        round(with_attribution * 100.0 / dialogue_total, 2) if dialogue_total else 100.0
    )
    res.metrics["metadata_coverage_confirmed_pct"] = (
        round(confirmed_with_name * 100.0 / confirmed_total, 2) if confirmed_total else 100.0
    )
    res.metrics["unresolved_dialogues"] = unresolved_total
    res.metrics["unresolved_with_reason"] = unresolved_with_reason
    res.metrics["unresolved_with_reason_pct"] = (
        round(unresolved_with_reason * 100.0 / unresolved_total, 2) if unresolved_total else 100.0
    )
    res.metrics["characters_dropped_only_unnamed"] = "UNVERIFIED"
    res.metrics["identity_accuracy"] = "UNVERIFIED (không có ground truth ảnh)"
    res.metrics["confirmed_speaker_loss_definition"] = (
        "mất metadata speakers[] hoặc frame có ≥2 nhãn mà text không chứa tên/token người nói confirmed"
    )
    res.metrics["attribution_definition"] = (
        "dialogue có resolution_status và (track hoặc entity hoặc handle hoặc reason_code)"
    )

    frame_count = as_int(as_dict(as_dict(manifest).get("frames")).get("frame_count"), 0) or 0
    resumed = bool(as_dict(manifest).get("resumed"))
    baseline, source = baseline_named_frames()
    res.metrics["baseline_named_frames"] = baseline
    res.metrics["baseline_named_source"] = source
    message = None if resumed else named_gate_failure(named, limit, frame_count)
    if message:
        res.p1("named_frames", message)
    elif resumed:
        res.metrics["named_gate"] = "n/a (resumed run — chỉ có frame mới trong artifact)"
    elif limit == 50 and frame_count == 50:
        res.metrics["named_gate"] = "pass"
    else:
        res.metrics["named_gate"] = f"n/a (limit={limit}, frame_count={frame_count})"

    if isinstance(audit, dict):
        audit_identity = as_dict(as_dict(audit.get("metrics")).get("identity"))
        if audit_identity and audit_identity.get("frames_with_named") != named_by_entity:
            res.p0(
                "source",
                f"audit.identity.frames_with_named={audit_identity.get('frames_with_named')} "
                f"!= recomputed {named_by_entity}",
            )
        audit_speaker = as_dict(as_dict(audit.get("metrics")).get("speaker"))
        if audit_speaker:
            for key, value in (
                ("dialogues", dialogue_total),
                ("with_track", sum(
                    1
                    for frame in frames.values()
                    for d in frame_dialogues(frame)
                    if (d.get("speaker_track_id") or "").strip()
                )),
            ):
                if audit_speaker.get(key) != value:
                    res.p0(
                        "source",
                        f"audit.metrics.speaker.{key}={audit_speaker.get(key)!r} != recomputed {value!r}",
                    )


# ───────────────────────────── output ─────────────────────────────


def print_report(res: Result):
    payload = res.payload()
    print(f"Run: {res.run_dir}")
    print(f"Limit: {res.limit} | frames expected: {res.metrics.get('frames_expected')} | "
          f"batches: {res.metrics.get('batches_present')} | calls: {res.metrics.get('calls_logic')}")
    for kind, gates in (("P0", P0_GATES), ("P1", P1_GATES)):
        print(f"{kind}:")
        for gate in gates:
            messages = res.by_gate.get((kind, gate), [])
            status = "PASS" if not messages else f"FAIL ({len(messages)})"
            print(f"  [{status}] {gate}")
    print("Metrics:")
    for key in sorted(res.metrics):
        value = res.metrics[key]
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        print(f"  {key} = {value}")
    print("Failures:")
    if not payload["failures"]:
        print("  (none)")
    else:
        for failure in payload["failures"]:
            print(f"  - {failure}")
    print("Result:", "PASS" if payload["pass"] else "FAIL")
    print("VERIFY_JSON " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


# ───────────────────────────── self-test ─────────────────────────────


def write_json_file(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def write_model_fixture(path: Path, parsed):
    raw = json.dumps({"frames": parsed["frames"]}, ensure_ascii=False)
    parsed["report"]["raw_chars"] = len(raw)
    write_json_file(path, parsed)
    write_json_file(path.with_name(path.name.replace("_parsed", "_raw")), {
        "run_id": path.parents[2].name,
        "batch_id": path.parent.name,
        "raw": raw,
    })


def build_fixture(root: Path):
    """Fixture tối thiểu nhưng đủ contract resolved_plan/v1, 3 frame, 1 lô."""
    run_id = "story-ch0-20261125_120000-deadbeef"
    mk_sha = "a" * 64
    frame_order = [0, 1, 2]
    order_sha = hashlib.sha256(",".join(map(str, frame_order)).encode()).hexdigest()
    # Run dir name phải trùng manifest.run_id (verify kiểm tra điều này).
    root = root / run_id
    root.mkdir(parents=True, exist_ok=True)

    ocr_by_frame = {
        0: [{"index": 0, "ocr_id": "F0:0", "kind": "dialogue", "text": "Đứng lại!", "translated_vi": ""}],
        1: [{"index": 0, "ocr_id": "F1:0", "kind": "dialogue", "text": "Đi thôi.", "translated_vi": ""}],
        2: [{"index": 0, "ocr_id": "F2:0", "kind": "inner_thought", "text": "Phải nhanh lên.", "translated_vi": ""}],
    }
    texts = {
        0: 'Quân Thường Tiếu nói: "Đứng lại!"',
        1: '"Đi thôi." Hắn quay lưng.',
        2: '"Phải nhanh lên." Gió thổi mạnh.',
    }
    scenes = {0: "S1", 1: "S1", 2: "S1"}
    events = {0: "EV_S1", 1: "EV_S1", 2: "EV_S1"}
    roles = {0: "DIALOGUE", 1: "DIALOGUE", 2: "SILENT"}
    prose = {0: "Quân chặn đường.", 1: "Hắn quay lưng.", 2: "Gió thổi mạnh."}

    def resolved_dialogue(frame_index, d):
        return {
            "ocr_id": d["ocr_id"],
            "ocr_index": d["index"],
            "dialogue_type": "inner_thought" if d["kind"] == "inner_thought" else "speech",
            "speaker_visual_ref": "",
            "speaker_track_id": "",
            "speaker_entity_id": "",
            "speaker_name": "",
            "speaker_handle": "",
            "attribution_confidence": 0.0,
            "identity_confidence": 0.0,
            "speaker_presence": "unknown",
            "evidence": "none",
            "listener_visual_ref": "",
            "listener_track_id": "",
            "listener_entity_id": "",
            "listener_handle": "",
            "listener": "",
            "resolution_status": "unresolved",
            "evidence_refs": [f"ocr:F{frame_index}:{d['index']}"],
            "reason_codes": ["MISSING_SPEAKER_EVIDENCE"],
        }

    dialogues = {0: [], 1: [], 2: []}
    d0 = resolved_dialogue(0, ocr_by_frame[0][0])
    d0.update(
        {
            "speaker_visual_ref": "F0:v1",
            "speaker_track_id": "ent_quan",
            "speaker_entity_id": "ent_quan",
            "speaker_name": "Quân Thường Tiếu",
            "speaker_handle": "",
            "attribution_confidence": 0.9,
            "identity_confidence": 0.9,
            "speaker_presence": "in_frame",
            "evidence": "explicit_name",
            "resolution_status": "confirmed",
            "reason_codes": [],
        }
    )
    dialogues[0].append(d0)
    d1 = resolved_dialogue(1, ocr_by_frame[1][0])
    d1.update(
        {
            "speaker_visual_ref": "F1:v2",
            "speaker_track_id": "handle:nguoi-toc-cam",
            "speaker_entity_id": "",
            "speaker_name": "",
            "speaker_handle": "người tóc cam",
            "attribution_confidence": 0.4,
            "speaker_presence": "in_frame",
            "evidence": "context",
            "resolution_status": "track_resolved",
            "reason_codes": ["ENTITY_NOT_FOUND"],
        }
    )
    dialogues[1].append(d1)
    dialogues[2].append(resolved_dialogue(2, ocr_by_frame[2][0]))

    def resolved_frame(idx):
        return {
            "frame_id": f"F{idx}",
            "frame_index": idx,
            "scene_id": scenes[idx],
            "event_id": events[idx],
            "frame_role": roles[idx],
            "characters": (
                [
                    {
                        "visual_ref": "F0:v1",
                        "visual_refs": ["F0:v1"],
                        "track_id": "ent_quan",
                        "entity_id": "ent_quan",
                        "display_name": "Quân Thường Tiếu",
                        "handle": "",
                        "identity_status": "confirmed",
                        "identity_confidence": 0.9,
                        "presence": "in_frame",
                        "role_in_frame": "speaker",
                        "reason_codes": [],
                    }
                ]
                if idx == 0
                else (
                    [
                        {
                            "visual_ref": "F1:v2",
                            "visual_refs": ["F1:v2"],
                            "track_id": "handle:nguoi-toc-cam",
                            "entity_id": "",
                            "display_name": "",
                            "handle": "người tóc cam",
                            "identity_status": "unresolved",
                            "identity_confidence": 0.0,
                            "presence": "in_frame",
                            "role_in_frame": "speaker",
                            "reason_codes": ["ENTITY_NOT_FOUND"],
                        }
                    ]
                    if idx == 1
                    else []
                )
            ),
            "dialogues": dialogues[idx],
            "core_message": f"diễn biến F{idx}",
            "new_information": [f"thông tin F{idx}"],
            "intent": "",
            "intent_evidence": [],
            "evidence_refs": [f"ocr:F{idx}:0"] + (["visual:F0:v1"] if idx == 0 else []),
            "action_subject_tracks": ["ent_quan"] if idx == 0 else [],
            "narrative_refs": ["ent_quan"] if idx == 0 else [],
            "narrative_plan": {
                "mode": "NORMAL",
                "focus": "",
                "tempo": "",
                "emotion": "",
                "continuity": "",
                "has_new_information": True,
                "must_include": [],
                "must_avoid": [],
                "silence_reason": None,
            },
            "warnings": [],
        }

    def final_frame(idx):
        speakers = []
        if idx == 0:
            speakers = [{"index": 0, "name": "Quân Thường Tiếu", "handle": "", "status": "confirmed", "source": "explicit_name", "char_id": "ent_quan"}]
        elif idx == 1:
            speakers = [{"index": 0, "name": "", "handle": "người tóc cam", "status": "probable", "source": "context", "char_id": "handle:nguoi-toc-cam"}]
        else:
            speakers = [{"index": 0, "name": "", "handle": "", "status": "unknown", "source": "none", "char_id": ""}]
        return {
            "frame_index": idx,
            "frame_id": f"F{idx}",
            "batch_id": "batch_000",
            "text": texts[idx],
            "raw_text": texts[idx],
            "tts_text": texts[idx],
            "writer_beats": [{"Prose": {"t": prose[idx]}}],
            "tracks": [],
            "speakers": speakers,
            "plan": {"legacy": True},
            "resolved_plan": resolved_frame(idx),
            "stage": "success",
            "silent": False,
            "frame_role": roles[idx],
            "scene_id": scenes[idx],
            "event_id": events[idx],
            "core_message": f"diễn biến F{idx}",
            "new_information": [f"thông tin F{idx}"],
            "narrative_plan": resolved_frame(idx)["narrative_plan"],
            "intent": "",
            "characters": resolved_frame(idx)["characters"],
            "dialogues": [
                {
                    **dialogues[idx][0],
                    "type": "dialogue" if idx < 2 else "inner_thought",
                    "speaker_id": dialogues[idx][0]["speaker_entity_id"],
                    "speaker_status": speakers[0]["status"] if dialogues[idx] else "unknown",
                    "listener_id": "",
                    "listener": "",
                    "confidence": dialogues[idx][0]["attribution_confidence"],
                }
            ] if dialogues[idx] else [],
            "prose": prose[idx],
            "quote_count": len(extract_quotes(texts[idx])),
            "warnings": [],
            "warning_codes": [],
        }

    batch = root / "batches" / "batch_000"
    batch.mkdir(parents=True, exist_ok=True)
    write_json_file(batch / "input.json", {
        "run_id": run_id,
        "batch_id": "batch_000",
        "frames": frame_order,
        "scene_ids": [scenes[i] for i in frame_order],
        "chunk_size": 3,
        "evidence": [
            {
                "frame_index": idx,
                "visual_event": f"diễn biến F{idx}",
                "location": "",
                "emotion": "",
                "scene_transition": "",
                "ocr": ocr_by_frame[idx],
            }
            for idx in frame_order
        ],
    })
    write_model_fixture(batch / "observer_parsed.json", {
        "batch_id": "batch_000",
        "frames": [
            {"frame_index": idx, "characters": [{"ref_id": "v1" if idx == 0 else "v2", "display_name": "x"}]}
            for idx in frame_order
        ],
        "report": {
            "raw_chars": 2,
            "parse_failed": False,
            "frames_in_raw": 3,
            "frames_kept": 3,
            "malformed_frames": [],
            "reindexed_frames": [],
            "missing_frames": [],
            "empty_frames": [],
        },
        "stage": "success",
    })
    write_model_fixture(batch / "planner_parsed.json", {
        "batch_id": "batch_000",
        "frames": [
            {
                "frame_id": f"F{idx}",
                "frame_index": idx,
                "scene_id": scenes[idx],
                "event_id": events[idx],
                "frame_role": roles[idx],
                "core_message": f"diễn biến F{idx}",
                "new_information": [f"thông tin F{idx}"],
                "intent": "",
                "intent_evidence": [],
                "characters": [],
                "dialogues": [
                    {
                        "ocr_id": d["ocr_id"],
                        "ocr_index": d["index"],
                        "type": d["kind"],
                        "speaker_id": "",
                        "listener_id": "",
                        "speaker_ref": "v1" if idx < 2 else "",
                        "listener_ref": "",
                        "speaker_evidence": "explicit_name" if idx == 0 else ("context" if idx == 1 else "none"),
                        "speaker_handle": "Quân Thường Tiếu" if idx == 0 else ("người tóc cam" if idx == 1 else ""),
                        "speaker_presence": "in_frame" if idx < 2 else "unknown",
                        "confidence": 0.9 if idx == 0 else 0.4,
                    }
                    for d in ocr_by_frame[idx]
                ],
                "narrative_plan": resolved_frame(idx)["narrative_plan"],
            }
            for idx in frame_order
        ],
        "report": {"raw_chars": 2, "frames_in_raw": 3, "frames_parsed": 3, "parse_failed": False, "errors": []},
    })
    write_json_file(batch / "planner_resolved.json", {
        "batch_id": "batch_000",
        "frames": [resolved_frame(idx) for idx in frame_order],
        "warnings": [],
        "stage": "success",
        "elapsed_ms": 1,
    })
    write_json_file(batch / "writer_input.json", {"batch_id": "batch_000", "system": "s", "user": "u", "system_chars": 1, "user_chars": 1})
    write_json_file(batch / "writer_raw.json", {"run_id": run_id, "batch_id": "batch_000", "raw": "{}"})
    write_json_file(batch / "writer_parsed.json", {
        "batch_id": "batch_000",
        "frames": [
            {"frame_index": idx, "beats": [{"Prose": {"t": prose[idx]}}]}
            for idx in frame_order
        ],
        "report": {"raw_chars": 2, "parse_failed": False, "empty_frames": [], "malformed_frames": []},
        "elapsed_ms": 1,
    })
    write_json_file(batch / "writer_validated.json", {
        "batch_id": "batch_000",
        "writer_stage": "success",
        "validator_stage": "success",
        "needs_prose_frames": frame_order,
        "problems": [],
        "elapsed_ms": 1,
    })
    write_json_file(batch / "renderer_output.json", {
        "batch_id": "batch_000",
        "frames": [
            {
                "frame_id": f"F{idx}",
                "frame_index": idx,
                "stage": "success",
                "emergency": False,
                "writer_frame_present": True,
                "text": texts[idx],
                "raw_text": texts[idx],
                "tts_text": texts[idx],
                "warnings": [],
                "ocr_dispositions": [],
                "unresolved_speakers": [],
                "speaker_metadata_coverage": 1.0,
                "spoken_label_coverage": 1.0,
                "speaker_change_label_coverage": 1.0,
                "writer_beats": [{"Prose": {"t": prose[idx]}}],
            }
            for idx in frame_order
        ],
        "stage": "success",
        "elapsed_ms": 1,
    })
    state_before = {
        "version": 1,
        "registry": [],
        "redirects": {},
        "state": {
            "version": 1,
            "cursor": 0,
            "scenes": [],
            "event_archive": [],
            "character_tracks": {},
            "dialogue_archive": [],
            "recent_narration": [],
            "frame_status": {},
        },
    }
    state_after = json.loads(json.dumps(state_before))
    state_after["state"].update({
        "cursor": 3,
        "scenes": [{"scene_id": "S1", "location": "", "time_cue": "", "start_frame": 0, "last_frame": 2, "status": "active"}],
        "event_archive": [{"event_id": "EV_S1", "scene_id": "S1", "start_frame": 0, "last_frame": 2, "summary": "", "status": "open"}],
        "frame_status": {"0": "success", "1": "success", "2": "success"},
    })
    write_json_file(batch / "state_before.json", state_before)
    write_json_file(batch / "state_after.json", state_after)

    stages = {stage: "success" for stage in STAGES}
    write_json_file(batch / "warnings.json", {
        "batch_id": "batch_000",
        "warnings": [],
        "stages": stages,
        "batch_stage": "success",
    })

    audit_metrics = {
        "frames_expected": 3,
        "frames_output": 3,
        "quotes": 3,
        "missing": 0,
        "duplicate": 0,
        "order_bad": [],
        "speech_expected": 3,
        "speech_unrendered": 0,
        "silent_with_speech": [],
        "dispositions": {},
        "dialogue_types": {"speech": 2, "inner_thought": 1},
        "identity": {"frames_with_visual": 2, "frames_with_track": 2, "frames_with_named": 1, "tracks": 2, "tracks_unresolved": 1},
        "speaker": {"dialogues": 3, "with_track": 2, "with_entity": 1, "with_handle": 2, "unresolved": 1},
        "renderer": {"silent_frames": 0, "emergency_frames": 0, "backfill_frames": 0, "prose_dropped_frames": 0},
        "stages": {"success": 3},
        "batches": {"failed": 0, "degraded": 0},
    }
    batch_meta = {
        "batch_id": "batch_000",
        "frames": [0, 2],
        "stage": "success",
        "stages": stages,
        "cursor_before": 0,
        "cursor_after": 3,
        "committed_scenes": ["S1"],
        "committed_events": ["EV_S1"],
        "timing": {},
        "warnings": [],
    }
    write_json_file(root / "manifest.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "app_version": "test",
        "git_commit": "test",
        "started_at_utc": "20261125_120000",
        "source": {
            "mk_path": str(root / "project.mk"),
            "mk_bytes": 1,
            "mk_sha256": mk_sha,
            "story_id": "story",
            "project_id": "project",
            "chapter_index": 0,
        },
        "frames": {
            "limit": 3,
            "frame_count": 3,
            "frame_order": frame_order,
            "frame_order_sha256": order_sha,
            "scene_count_total": 3,
            "chunk_size": 6,
        },
        "provider": {
            "provider_id": "mock",
            "models": ["mock-model"],
            "labels": ["mock"],
            "tier_count": 1,
            "api_key_recorded": False,
        },
        "state_in": None,
        "resumed": False,
        "expectation": {},
    })
    write_json_file(root / "context.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "context": {"canon_chars": 1, "bible_chars": 1, "summary_chars": 1, "story_art_cap": 16000},
        "registry": {
            "entities_total": 1,
            "entities_with_alias": 0,
            "glossary_cap_chars": 1200,
            "glossary_text": "",
            "glossary_entity_ids": [],
            "glossary_entities_included": 0,
            "glossary_truncated": False,
            "role_values": ["confirmed"],
            "note": "fixture",
        },
        "rolling_state": {"resumed": False, "cursor": 0, "scenes": 0, "tracks": 0, "events": 0, "unresolved_events": 0},
        "director_inputs": {},
    })
    write_json_file(root / "timing.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "run": {
            "context_init_ms": 1,
            "observer_ms": 1,
            "planner_ms": 1,
            "writer_ms": 1,
            "parse_ms": 3,
            "observer_parse_ms": 1,
            "planner_parse_ms": 1,
            "writer_parse_ms": 1,
            "resolve_ms": 1,
            "validate_ms": 1,
            "render_ms": 1,
            "state_commit_ms": 1,
            "batch_total_ms": 10,
            "run_total_ms": 10,
            "ai_calls_logic": 3,
            "provider_fallback_events": 0,
            "provider_requests_lower_bound": 3,
            "provider_requests_exact": False,
            "provider_requests_note": "fixture",
        },
        "stages": stages,
        "batches": [{
            "batch_id": "batch_000",
            "frames": [0, 2],
            "observer_ms": 1,
            "planner_ms": 1,
            "writer_ms": 1,
            "observer_parse_ms": 1,
            "planner_parse_ms": 1,
            "writer_parse_ms": 1,
            "resolve_ms": 1,
            "validate_ms": 1,
            "render_ms": 1,
            "state_commit_ms": 1,
            "batch_total_ms": 10,
            "trace_and_overhead_ms": 1,
            "ai_calls_logic": 3,
            "provider_fallback_events": 0,
            "provider_requests_lower_bound": 3,
            "stages": stages,
            "batch_stage": "success",
            "emergency_frames": 0,
            "note": "fixture",
        }],
        "notes": {},
    })
    write_json_file(root / "final_output.json", {
        "run_id": run_id,
        "schema": "threecall_final/v1",
        "frames": [final_frame(idx) for idx in frame_order],
        "metrics": audit_metrics,
        "meta": {
            "calls": 3,
            "chunks": 1,
            "batch_count": 1,
            "batches": [batch_meta],
            "schema": "resolved_plan/v1",
            "run_dir": str(root),
        },
    })
    write_json_file(root / "audit.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "generated_at_utc": "20261125_120000",
        "fingerprint": {
            "mk_sha256": mk_sha,
            "mk_path": str(root / "project.mk"),
            "story_id": "story",
            "project_id": "project",
            "chapter_index": 0,
            "frame_count": 3,
            "frame_order_sha256": order_sha,
        },
        "stage": "success",
        "reasons": [],
        "metrics": audit_metrics,
        "ground_truth_note": "fixture",
    })
    (root / "audit.txt").write_text(
        "frames 3 | quotes 3 | missing 0 | dup 0 | order_bad []\n"
        "frames_named 1/3\n"
        "verdict: success []\n",
        encoding="utf-8",
    )
    (root / "final_narration.txt").write_text(
        "\n\n".join(f"F{idx}: {texts[idx]}" for idx in frame_order) + "\n",
        encoding="utf-8",
    )
    write_json_file(root / "comparison.json", {"status": "no_baseline", "baseline_path": None})
    return root


def build_fixture_large(root: Path, frame_total=50, named_every=True):
    """Fixture nhiều lô (mặc định 50 frame / 9 lô) để kiểm calls 3×ceil(N/6)."""
    run_id = f"story-ch0-20261125_130000-{'c' * 8}"
    mk_sha = "c" * 64
    frame_order = list(range(frame_total))
    order_sha = hashlib.sha256(",".join(map(str, frame_order)).encode()).hexdigest()
    root = root / run_id
    root.mkdir(parents=True, exist_ok=True)
    chunk_size = 6
    chunks = [frame_order[pos:pos + chunk_size] for pos in range(0, frame_total, chunk_size)]
    stages = {stage: "success" for stage in STAGES}

    def named(idx):
        return named_every or idx % 2 == 0

    def resolved_frame(idx):
        is_named = named(idx)
        dialogue = {
            "ocr_id": f"F{idx}:0",
            "ocr_index": 0,
            "dialogue_type": "speech",
            "speaker_visual_ref": f"F{idx}:v1",
            "speaker_track_id": f"ent_{idx}" if is_named else "handle:nguoi-la",
            "speaker_entity_id": f"ent_{idx}" if is_named else "",
            "speaker_name": f"Người {idx}" if is_named else "",
            "speaker_handle": "" if is_named else "người lạ",
            "attribution_confidence": 0.9 if is_named else 0.4,
            "identity_confidence": 0.9 if is_named else 0.0,
            "speaker_presence": "in_frame",
            "evidence": "explicit_name" if is_named else "context",
            "listener_visual_ref": "",
            "listener_track_id": "",
            "listener_entity_id": "",
            "listener_handle": "",
            "listener": "",
            "resolution_status": "confirmed" if is_named else "track_resolved",
            "evidence_refs": [f"ocr:F{idx}:0", f"visual:F{idx}:v1"],
            "reason_codes": [] if is_named else ["ENTITY_NOT_FOUND"],
        }
        character = {
            "visual_ref": f"F{idx}:v1",
            "visual_refs": [f"F{idx}:v1"],
            "track_id": f"ent_{idx}" if is_named else "handle:nguoi-la",
            "entity_id": f"ent_{idx}" if is_named else "",
            "display_name": f"Người {idx}" if is_named else "",
            "handle": "" if is_named else "người lạ",
            "identity_status": "confirmed" if is_named else "unresolved",
            "identity_confidence": 0.9 if is_named else 0.0,
            "presence": "in_frame",
            "role_in_frame": "speaker",
            "reason_codes": [] if is_named else ["ENTITY_NOT_FOUND"],
        }
        return {
            "frame_id": f"F{idx}",
            "frame_index": idx,
            "scene_id": "S1",
            "event_id": "EV_S1",
            "frame_role": "DIALOGUE",
            "characters": [character],
            "dialogues": [dialogue],
            "core_message": f"diễn biến F{idx}",
            "new_information": [f"thông tin F{idx}"],
            "intent": "",
            "intent_evidence": [],
            "evidence_refs": [f"ocr:F{idx}:0", f"visual:F{idx}:v1"],
            "action_subject_tracks": [character["track_id"]],
            "narrative_refs": [character["track_id"]],
            "narrative_plan": {
                "mode": "NORMAL",
                "focus": "",
                "tempo": "",
                "emotion": "",
                "continuity": "",
                "has_new_information": True,
                "must_include": [],
                "must_avoid": [],
                "silence_reason": None,
            },
            "warnings": [],
        }

    def final_frame(idx):
        is_named = named(idx)
        text = f'Người {idx} nói: "Lời {idx}."' if is_named else f'"Lời {idx}."'
        resolved = resolved_frame(idx)
        dialogue = dict(resolved["dialogues"][0])
        dialogue["type"] = "dialogue"
        dialogue["speaker_id"] = dialogue["speaker_entity_id"]
        dialogue["speaker_status"] = "confirmed" if is_named else "probable"
        dialogue["listener_id"] = ""
        dialogue["listener"] = ""
        dialogue["confidence"] = dialogue["attribution_confidence"]
        return {
            "frame_index": idx,
            "frame_id": f"F{idx}",
            "batch_id": f"batch_{idx // chunk_size:03d}",
            "text": text,
            "raw_text": text,
            "tts_text": text,
            "writer_beats": [{"Prose": {"t": f"Kể {idx}."}}],
            "tracks": [],
            "speakers": [
                {
                    "index": 0,
                    "name": f"Người {idx}" if is_named else "",
                    "handle": "" if is_named else "người lạ",
                    "status": "confirmed" if is_named else "probable",
                    "source": "explicit_name" if is_named else "context",
                    "char_id": resolved["dialogues"][0]["speaker_track_id"],
                }
            ],
            "plan": {"legacy": True},
            "resolved_plan": resolved,
            "stage": "success",
            "silent": False,
            "frame_role": "DIALOGUE",
            "scene_id": "S1",
            "event_id": "EV_S1",
            "core_message": f"diễn biến F{idx}",
            "new_information": [f"thông tin F{idx}"],
            "narrative_plan": resolved["narrative_plan"],
            "intent": "",
            "characters": resolved["characters"],
            "dialogues": [dialogue],
            "prose": f"Kể {idx}.",
            "quote_count": 1,
            "warnings": [],
            "warning_codes": [],
        }

    def ocr_item(idx):
        return {
            "index": 0,
            "ocr_id": f"F{idx}:0",
            "kind": "dialogue",
            "text": f"Lời {idx}.",
            "translated_vi": "",
        }

    def state(cursor, scenes, frames_done):
        return {
            "version": 1,
            "registry": [],
            "redirects": {},
            "state": {
                "version": 1,
                "cursor": cursor,
                "scenes": scenes,
                "event_archive": (
                    [{"event_id": "EV_S1", "scene_id": "S1", "start_frame": 0,
                      "last_frame": frame_total - 1, "summary": "", "status": "open"}]
                    if cursor > 0 else []
                ),
                "character_tracks": {},
                "dialogue_archive": [],
                "recent_narration": [],
                "frame_status": {str(i): "success" for i in frames_done},
            },
        }

    scene_state = [{"scene_id": "S1", "location": "", "time_cue": "",
                    "start_frame": 0, "last_frame": frame_total - 1, "status": "active"}]

    batch_meta_all = []
    timing_batches = []
    for batch_no, chunk in enumerate(chunks):
        batch_dir = root / "batches" / f"batch_{batch_no:03d}"
        batch_dir.mkdir(parents=True, exist_ok=True)
        write_json_file(batch_dir / "input.json", {
            "run_id": run_id,
            "batch_id": batch_dir.name,
            "frames": chunk,
            "scene_ids": ["S1"] * len(chunk),
            "chunk_size": len(chunk),
            "evidence": [
                {"frame_index": idx, "visual_event": f"diễn biến F{idx}", "location": "",
                 "emotion": "", "scene_transition": "", "ocr": [ocr_item(idx)]}
                for idx in chunk
            ],
        })
        write_model_fixture(batch_dir / "observer_parsed.json", {
            "batch_id": batch_dir.name,
            "frames": [{"frame_index": idx, "characters": [{"ref_id": "v1"}]} for idx in chunk],
            "report": {"raw_chars": 2, "parse_failed": False, "frames_in_raw": len(chunk),
                       "frames_kept": len(chunk), "malformed_frames": [], "reindexed_frames": [],
                       "missing_frames": [], "empty_frames": []},
            "stage": "success",
        })
        write_model_fixture(batch_dir / "planner_parsed.json", {
            "batch_id": batch_dir.name,
            "frames": [
                {
                    "frame_id": f"F{idx}",
                    "frame_index": idx,
                    "scene_id": "S1",
                    "event_id": "EV_S1",
                    "frame_role": "DIALOGUE",
                    "core_message": f"diễn biến F{idx}",
                    "new_information": [f"thông tin F{idx}"],
                    "intent": "",
                    "intent_evidence": [],
                    "characters": [],
                    "dialogues": [{
                        "ocr_id": f"F{idx}:0",
                        "ocr_index": 0,
                        "type": "dialogue",
                        "speaker_id": "",
                        "listener_id": "",
                        "speaker_ref": "v1",
                        "listener_ref": "",
                        "speaker_evidence": "explicit_name" if named(idx) else "context",
                        "speaker_handle": "" if named(idx) else "người lạ",
                        "speaker_presence": "in_frame",
                        "confidence": 0.9 if named(idx) else 0.4,
                    }],
                    "narrative_plan": resolved_frame(idx)["narrative_plan"],
                }
                for idx in chunk
            ],
            "report": {"raw_chars": 2, "frames_in_raw": len(chunk), "frames_parsed": len(chunk),
                       "parse_failed": False, "errors": []},
        })
        write_json_file(batch_dir / "planner_resolved.json", {
            "batch_id": batch_dir.name,
            "frames": [resolved_frame(idx) for idx in chunk],
            "warnings": [],
            "stage": "success",
            "elapsed_ms": 1,
        })
        write_json_file(batch_dir / "writer_input.json", {"batch_id": batch_dir.name, "system": "s", "user": "u",
                                                          "system_chars": 1, "user_chars": 1})
        write_json_file(batch_dir / "writer_raw.json", {"run_id": run_id, "batch_id": batch_dir.name, "raw": "{}"})
        write_json_file(batch_dir / "writer_parsed.json", {
            "batch_id": batch_dir.name,
            "frames": [{"frame_index": idx, "beats": [{"Prose": {"t": f"Kể {idx}."}}]} for idx in chunk],
            "report": {"raw_chars": 2, "parse_failed": False, "empty_frames": [], "malformed_frames": []},
            "elapsed_ms": 1,
        })
        write_json_file(batch_dir / "writer_validated.json", {
            "batch_id": batch_dir.name,
            "writer_stage": "success",
            "validator_stage": "success",
            "needs_prose_frames": chunk,
            "problems": [],
            "elapsed_ms": 1,
        })
        write_json_file(batch_dir / "renderer_output.json", {
            "batch_id": batch_dir.name,
            "frames": [
                {
                    "frame_id": f"F{idx}",
                    "frame_index": idx,
                    "stage": "success",
                    "emergency": False,
                    "writer_frame_present": True,
                    "text": final_frame(idx)["text"],
                    "raw_text": final_frame(idx)["text"],
                    "tts_text": final_frame(idx)["text"],
                    "warnings": [],
                    "ocr_dispositions": [],
                    "unresolved_speakers": [],
                    "speaker_metadata_coverage": 1.0,
                    "spoken_label_coverage": 1.0,
                    "speaker_change_label_coverage": 1.0,
                    "writer_beats": [{"Prose": {"t": f"Kể {idx}."}}],
                }
                for idx in chunk
            ],
            "stage": "success",
            "elapsed_ms": 1,
        })
        done = [i for i in frame_order if i <= chunk[-1]]
        write_json_file(batch_dir / "state_before.json", state(chunk[0], scene_state if chunk[0] > 0 else [], done[:-len(chunk)]))
        write_json_file(batch_dir / "state_after.json", state(chunk[-1] + 1, scene_state, done))
        write_json_file(batch_dir / "warnings.json", {
            "batch_id": batch_dir.name,
            "warnings": [],
            "stages": stages,
            "batch_stage": "success",
        })
        batch_meta_all.append({
            "batch_id": batch_dir.name,
            "frames": [chunk[0], chunk[-1]],
            "stage": "success",
            "stages": stages,
            "cursor_before": chunk[0],
            "cursor_after": chunk[-1] + 1,
            "committed_scenes": ["S1"],
            "committed_events": ["EV_S1"],
            "timing": {},
            "warnings": [],
        })
        timing_batches.append({
            "batch_id": batch_dir.name,
            "frames": [chunk[0], chunk[-1]],
            "observer_ms": 1,
            "planner_ms": 1,
            "writer_ms": 1,
            "observer_parse_ms": 1,
            "planner_parse_ms": 1,
            "writer_parse_ms": 1,
            "resolve_ms": 1,
            "validate_ms": 1,
            "render_ms": 1,
            "state_commit_ms": 1,
            "batch_total_ms": 10,
            "trace_and_overhead_ms": 1,
            "ai_calls_logic": 3,
            "provider_fallback_events": 0,
            "provider_requests_lower_bound": 3,
            "stages": stages,
            "batch_stage": "success",
            "emergency_frames": 0,
            "note": "fixture",
        })

    named_by_entity = sum(1 for idx in frame_order if named(idx))
    with_handle = frame_total - named_by_entity
    audit_metrics = {
        "frames_expected": frame_total,
        "frames_output": frame_total,
        "quotes": frame_total,
        "missing": 0,
        "duplicate": 0,
        "order_bad": [],
        "speech_expected": frame_total,
        "speech_unrendered": 0,
        "silent_with_speech": [],
        "dispositions": {},
        "dialogue_types": {"speech": frame_total},
        "identity": {
            "frames_with_visual": frame_total,
            "frames_with_track": frame_total,
            "frames_with_named": named_by_entity,
            "tracks": 2 if with_handle else 1,
            "tracks_unresolved": 1 if with_handle else 0,
        },
        "speaker": {
            "dialogues": frame_total,
            "with_track": frame_total,
            "with_entity": named_by_entity,
            "with_handle": with_handle,
            "unresolved": 0,
        },
        "renderer": {"silent_frames": 0, "emergency_frames": 0, "backfill_frames": 0, "prose_dropped_frames": 0},
        "stages": {"success": frame_total},
        "batches": {"failed": 0, "degraded": 0},
    }
    write_json_file(root / "manifest.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "app_version": "test",
        "git_commit": "test",
        "started_at_utc": "20261125_130000",
        "source": {
            "mk_path": str(root / "project.mk"),
            "mk_bytes": 1,
            "mk_sha256": mk_sha,
            "story_id": "story",
            "project_id": "project",
            "chapter_index": 0,
        },
        "frames": {
            "limit": frame_total,
            "frame_count": frame_total,
            "frame_order": frame_order,
            "frame_order_sha256": order_sha,
            "scene_count_total": frame_total,
            "chunk_size": chunk_size,
        },
        "provider": {
            "provider_id": "mock",
            "models": ["mock-model"],
            "labels": ["mock"],
            "tier_count": 1,
            "api_key_recorded": False,
        },
        "state_in": None,
        "resumed": False,
        "expectation": {},
    })
    write_json_file(root / "context.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "context": {"canon_chars": 1, "bible_chars": 1, "summary_chars": 1, "story_art_cap": 16000},
        "registry": {"entities_total": 0, "entities_with_alias": 0, "glossary_cap_chars": 1200,
                     "glossary_text": "", "glossary_entity_ids": [], "glossary_entities_included": 0,
                     "glossary_truncated": False, "role_values": [], "note": "fixture"},
        "rolling_state": {"resumed": False, "cursor": 0, "scenes": 0, "tracks": 0, "events": 0, "unresolved_events": 0},
        "director_inputs": {},
    })
    calls = 3 * len(chunks)
    write_json_file(root / "timing.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "run": {
            "context_init_ms": 1,
            "observer_ms": 1,
            "planner_ms": 1,
            "writer_ms": 1,
            "parse_ms": 3,
            "observer_parse_ms": 1,
            "planner_parse_ms": 1,
            "writer_parse_ms": 1,
            "resolve_ms": 1,
            "validate_ms": 1,
            "render_ms": 1,
            "state_commit_ms": 1,
            "batch_total_ms": 10 * len(chunks),
            "run_total_ms": 10 * len(chunks),
            "ai_calls_logic": calls,
            "provider_fallback_events": 0,
            "provider_requests_lower_bound": calls,
            "provider_requests_exact": False,
            "provider_requests_note": "fixture",
        },
        "stages": stages,
        "batches": timing_batches,
        "notes": {},
    })
    write_json_file(root / "final_output.json", {
        "run_id": run_id,
        "schema": "threecall_final/v1",
        "frames": [final_frame(idx) for idx in frame_order],
        "metrics": audit_metrics,
        "meta": {
            "calls": calls,
            "chunks": len(chunks),
            "batch_count": len(chunks),
            "batches": batch_meta_all,
            "schema": "resolved_plan/v1",
            "run_dir": str(root),
        },
    })
    write_json_file(root / "audit.json", {
        "run_id": run_id,
        "trace_schema": "threecall_trace/v2.1",
        "generated_at_utc": "20261125_130000",
        "fingerprint": {
            "mk_sha256": mk_sha,
            "mk_path": str(root / "project.mk"),
            "story_id": "story",
            "project_id": "project",
            "chapter_index": 0,
            "frame_count": frame_total,
            "frame_order_sha256": order_sha,
        },
        "stage": "success",
        "reasons": [],
        "metrics": audit_metrics,
        "ground_truth_note": "fixture",
    })
    (root / "audit.txt").write_text(
        f"frames {frame_total} | quotes {frame_total} | missing 0 | dup 0 | order_bad []\n"
        f"frames_named {named_by_entity}/{frame_total}\n"
        "verdict: success []\n",
        encoding="utf-8",
    )
    (root / "final_narration.txt").write_text(
        "\n\n".join(f"F{idx}: {final_frame(idx)['text']}" for idx in frame_order) + "\n",
        encoding="utf-8",
    )
    write_json_file(root / "comparison.json", {"status": "no_baseline", "baseline_path": None})
    return root


def self_test() -> int:
    tests = []

    def run_case(name, mutate, expect_pass, token=None):
        root = Path(tempfile.mkdtemp(prefix="verify_v21_case_"))
        try:
            fixture = build_fixture(root)
            if mutate is not None:
                mutate(fixture)
            result = analyze(fixture, 3)
            payload = result.payload()
            if expect_pass:
                assert payload["pass"], f"{name}: expected PASS, failures={payload['failures']}"
            else:
                assert not payload["pass"], f"{name}: expected FAIL but passed"
                if token:
                    assert any(token in failure for failure in payload["failures"]), (
                        f"{name}: expected failure containing {token!r}, got {payload['failures']}"
                    )
            tests.append(name)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def edit_json(path, fn):
        data = json.loads(path.read_text(encoding="utf-8"))
        fn(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def mut_drop_batch_file(root):
        (root / "batches" / "batch_000" / "writer_validated.json").unlink()

    def mut_parse_fail(root):
        edit_json(
            root / "batches" / "batch_000" / "writer_parsed.json",
            lambda d: d["report"].__setitem__("parse_failed", True),
        )

    def mut_incomplete_observer(root):
        path = root / "batches" / "batch_000" / "observer_parsed.json"
        parsed = load_json(path)
        parsed["frames"].pop()
        parsed["report"]["frames_in_raw"] = len(parsed["frames"])
        parsed["report"]["frames_kept"] = len(parsed["frames"])
        write_model_fixture(path, parsed)

    def mut_incomplete_planner(root):
        path = root / "batches" / "batch_000" / "planner_parsed.json"
        parsed = load_json(path)
        parsed["frames"].pop()
        parsed["report"]["frames_in_raw"] = len(parsed["frames"])
        parsed["report"]["frames_parsed"] = len(parsed["frames"])
        write_model_fixture(path, parsed)

    def mut_missing_frame(root):
        edit_json(root / "final_output.json", lambda d: d["frames"].pop())

    def mut_ref_silent(root):
        def apply(d):
            frame = d["frames"][2]
            dialogue = frame["resolved_plan"]["dialogues"][0]
            dialogue["speaker_visual_ref"] = "F2:v9"
            dialogue["reason_codes"] = []
            dialogue["resolution_status"] = "unresolved"
            frame["dialogues"][0]["speaker_visual_ref"] = "F2:v9"
            frame["dialogues"][0]["reason_codes"] = []
        edit_json(root / "final_output.json", apply)

    def mut_duplicate_quote(root):
        edit_json(
            root / "final_output.json",
            lambda d: d["frames"][0].__setitem__("text", d["frames"][0]["text"] + ' "Đứng lại!"'),
        )

    def mut_modified_quote(root):
        edit_json(
            root / "final_output.json",
            lambda d: d["frames"][1].__setitem__("text", d["frames"][1]["text"].replace("Đi thôi.", "Đi mau!")),
        )

    def mut_scene_missing(root):
        edit_json(
            root / "batches" / "batch_000" / "state_after.json",
            lambda d: d["state"].__setitem__("scenes", []),
        )

    def mut_confirmed_lost(root):
        edit_json(
            root / "final_output.json",
            lambda d: d["frames"][0]["speakers"][0].__setitem__("name", ""),
        )

    def mut_hidden_fallback(root):
        def apply(d):
            d["frames"][0]["emergency"] = True
        edit_json(root / "batches" / "batch_000" / "renderer_output.json", apply)

    def mut_limit_mismatch(root):
        edit_json(root / "manifest.json", lambda d: d["frames"].__setitem__("limit", 4))

    def mut_calls_mismatch(root):
        edit_json(root / "timing.json", lambda d: d["run"].__setitem__("ai_calls_logic", 4))

    def mut_prose_missing(root):
        edit_json(root / "final_output.json", lambda d: d["frames"][2].__setitem__("prose", ""))

    def mut_fingerprint(root):
        edit_json(
            root / "audit.json",
            lambda d: d["fingerprint"].__setitem__("mk_sha256", "b" * 64),
        )

    def mut_dropped_dialogue(root):
        def apply(d):
            d["frames"][2]["dialogues"] = []
        edit_json(root / "batches" / "batch_000" / "planner_resolved.json", apply)

    def mut_unresolved_no_reason(root):
        def apply(d):
            frame = d["frames"][2]
            dialogue = frame["resolved_plan"]["dialogues"][0]
            dialogue["reason_codes"] = []
            dialogue["speaker_handle"] = ""
            dialogue["speaker_visual_ref"] = ""
            dialogue["resolution_status"] = "unresolved"
            frame["dialogues"][0]["reason_codes"] = []
        edit_json(root / "final_output.json", apply)

    def mut_audit_metrics(root):
        edit_json(root / "audit.json", lambda d: d["metrics"].__setitem__("quotes", 99))

    def mut_run_file_missing(root):
        (root / "comparison.json").unlink()

    def mut_batch_failed(root):
        edit_json(
            root / "batches" / "batch_000" / "warnings.json",
            lambda d: d.__setitem__("batch_stage", "failed"),
        )

    def mut_provider_fallback_hidden(root):
        def apply(d):
            d["batches"][0]["provider_fallback_events"] = 1
            d["run"]["provider_fallback_events"] = 1
        edit_json(root / "timing.json", apply)

    def mut_run_id_mismatch(root):
        edit_json(root / "manifest.json", lambda d: d.__setitem__("run_id", "other-run"))

    def mut_planner_resolve_degraded(root):
        # DEGRADED ở planner_resolve là hợp lệ (SPEC §10) và không được làm FAIL.
        edit_json(
            root / "batches" / "batch_000" / "warnings.json",
            lambda d: d["stages"].__setitem__("planner_resolve", "degraded"),
        )
        edit_json(
            root / "timing.json",
            lambda d: (
                d["stages"].__setitem__("planner_resolve", "degraded"),
                d["batches"][0]["stages"].__setitem__("planner_resolve", "degraded"),
            ),
        )
        edit_json(
            root / "final_output.json",
            lambda d: d["meta"]["batches"][0]["stages"].__setitem__("planner_resolve", "degraded"),
        )

    def mut_state_commit_failed(root):
        edit_json(
            root / "batches" / "batch_000" / "warnings.json",
            lambda d: d["stages"].__setitem__("state_commit", "failed"),
        )
        edit_json(
            root / "timing.json",
            lambda d: (
                d["stages"].__setitem__("state_commit", "failed"),
                d["batches"][0]["stages"].__setitem__("state_commit", "failed"),
            ),
        )
        edit_json(
            root / "final_output.json",
            lambda d: d["meta"]["batches"][0]["stages"].__setitem__("state_commit", "failed"),
        )

    cases = [
        ("good fixture", None, True, None),
        ("missing batch trace file", mut_drop_batch_file, False, "P0 trace"),
        ("writer parse failed", mut_parse_fail, False, "P0 parse"),
        ("first batch observer incomplete", mut_incomplete_observer, False, "P0 parse"),
        ("first batch planner incomplete", mut_incomplete_planner, False, "P0 parse"),
        ("missing frame", mut_missing_frame, False, "P0 frames"),
        ("ref unresolved without reason", mut_ref_silent, False, "P0 refs"),
        ("duplicate quote", mut_duplicate_quote, False, "P0 dialogue_duplication"),
        ("modified quote", mut_modified_quote, False, "P0 ocr"),
        ("scene archive lost", mut_scene_missing, False, "P0 scene_archive"),
        ("confirmed speaker metadata lost", mut_confirmed_lost, False, "P0 confirmed_speakers"),
        ("hidden emergency success", mut_hidden_fallback, False, "P0 hidden_fallback"),
        ("manifest limit mismatch", mut_limit_mismatch, False, "P0 source"),
        ("calls mismatch", mut_calls_mismatch, False, "P0 calls"),
        ("required prose missing", mut_prose_missing, False, "P0 prose"),
        ("audit fingerprint mismatch", mut_fingerprint, False, "P0 source"),
        ("planner dialogue dropped silently", mut_dropped_dialogue, False, "P0 refs"),
        ("unresolved without reason", mut_unresolved_no_reason, False, "P1 unresolved_reason"),
        ("audit metrics disagree", mut_audit_metrics, False, "P0 source"),
        ("missing run-level trace file", mut_run_file_missing, False, "P0 trace"),
        ("batch FAILED cannot pass", mut_batch_failed, False, "P0 stages"),
        ("provider fallback hidden as success", mut_provider_fallback_hidden, False, "P0 hidden_fallback"),
        ("manifest/run dir mismatch", mut_run_id_mismatch, False, "P0 source"),
        ("planner_resolve DEGRADED is allowed", mut_planner_resolve_degraded, True, None),
        ("state_commit FAILED cannot pass", mut_state_commit_failed, False, "P0 stages"),
    ]
    for name, mutate, expect_pass, token in cases:
        run_case(name, mutate, expect_pass, token)

    # Fixture 50 frame / 9 lô: calls 27, trace đủ, named gate 26/50.
    root = Path(tempfile.mkdtemp(prefix="verify_v21_50_"))
    try:
        fixture = build_fixture_large(root, 50, named_every=True)
        payload = analyze(fixture, 50).payload()
        assert payload["pass"], f"50-frame fixture phải PASS: {payload['failures'][:5]}"
        metrics = payload["metrics"]
        assert metrics["calls_logic"] == 27, metrics["calls_logic"]
        assert metrics["batches_present"] == 9, metrics["batches_present"]
        assert metrics["frames_expected"] == 50, metrics["frames_expected"]
        assert metrics["trace_completeness_pct"] == 100.0, metrics["trace_completeness_pct"]
        assert metrics["frames_named"] == 50 and metrics["baseline_named_frames"] == 26
        assert metrics["named_gate"] == "pass"
        tests.append("50-frame multi-batch PASS (calls 27, 9 batches)")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # 25/50 named -> P1 named_frames FAIL, không hạ ngưỡng.
    root = Path(tempfile.mkdtemp(prefix="verify_v21_25_"))
    try:
        fixture = build_fixture_large(root, 50, named_every=False)
        payload = analyze(fixture, 50).payload()
        assert not payload["pass"], "25/50 named phải FAIL"
        assert any("P1 named_frames" in failure for failure in payload["failures"]), payload["failures"][:5]
        assert payload["metrics"]["frames_named"] == 25
        tests.append("50-frame 25 named -> P1 FAIL")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # Unit test chunk math cho run resume (cursor 6 -> bỏ lô 0, còn 8 lô/44 frame).
    class DummyBatch:
        def __init__(self, index, cursor):
            self.index = index
            self.cursor = cursor

        def get(self, name, default=None):
            if name == "state_before.json":
                return {"state": {"cursor": self.cursor}}
            return default

    dummy_res = Result(Path("."), 50)
    manifest = {
        "frames": {"frame_count": 50, "scene_count_total": 50, "chunk_size": 6},
        "resumed": True,
    }
    processed, frames, indices = compute_expected(dummy_res, manifest, 50, [DummyBatch(1, 6)])
    assert len(processed) == 8 and len(frames) == 44, (processed, len(frames))
    assert indices == list(range(1, 9)), indices
    assert dummy_res.metrics["calls_expected_full_run"] == 27
    tests.append("resume chunk math")

    # Unit test logic ngưỡng named-frame (không hạ ngưỡng).
    assert named_gate_failure(26, 50, 50) is None, "26/50 phải PASS baseline"
    assert named_gate_failure(3, 50, 50) is not None, "3/50 phải FAIL baseline"
    assert named_gate_failure(25, 50, 50) is not None, "25/50 phải FAIL baseline"
    assert named_gate_failure(0, 6, 6) is None, "N!=50 thì gate n/a"
    tests.append("named gate threshold")

    # CLI end-to-end: dòng cuối VERIFY_JSON + exit code.
    root = Path(tempfile.mkdtemp(prefix="verify_v21_cli_"))
    try:
        fixture = build_fixture(root)
        script = str(Path(__file__).resolve())
        proc = subprocess.run(
            [sys.executable, "-I", script, "--limit", "3", "--run-dir", str(fixture)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.returncode == 0, f"CLI exit {proc.returncode}: {proc.stderr[-800:]}"
        last = [line for line in proc.stdout.strip().splitlines() if line.strip()][-1]
        assert last.startswith("VERIFY_JSON "), f"dòng cuối không phải VERIFY_JSON: {last[:120]!r}"
        payload = json.loads(last[len("VERIFY_JSON "):])
        assert payload["pass"] is True and payload["limit"] == 3, payload
        assert "failures" in payload and "metrics" in payload
        tests.append("CLI VERIFY_JSON")

        bad = subprocess.run(
            [sys.executable, "-I", script, "--limit", "3", "--run-dir", str(fixture / "nope")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert bad.returncode == 2, f"run dir thiếu phải exit 2, nhận {bad.returncode}"
        assert "VERIFY_ERROR" in (bad.stdout + bad.stderr), "exit 2 phải có VERIFY_ERROR + traceback"
        tests.append("CLI exit 2 on IO error")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"SELF-TEST OK: {len(tests)} kiểm tra")
    for name in tests:
        print(f"  - {name}")
    return 0


# ───────────────────────────── main ─────────────────────────────


def resolve_run_dir(value):
    if value:
        path = Path(value)
    else:
        if not DEFAULT_LATEST.is_file():
            raise InputError(
                f"không tìm thấy {DEFAULT_LATEST} — chạy benchmark trước hoặc truyền --run-dir"
            )
        try:
            raw = DEFAULT_LATEST.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise InputError(f"không đọc được {DEFAULT_LATEST}: {exc}") from exc
        if not raw:
            raise InputError(f"{DEFAULT_LATEST} rỗng")
        path = Path(raw)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    return path


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(
        description="Kiểm định deterministic Narration V2.1 (P0/P1, SPEC §26-§28)"
    )
    parser.add_argument("--limit", type=int, help="số frame của run (bắt buộc khi verify)")
    parser.add_argument("--run-dir", help="run dir; mặc định đọc test_output/latest_run.txt")
    parser.add_argument("--self-test", action="store_true", help="chạy fixture tự kiểm, không gọi AI")
    args = parser.parse_args(argv)

    if args.self_test:
        try:
            return self_test()
        except AssertionError:
            traceback.print_exc()
            print("SELF_TEST_FAILED")
            return 1
        except InputError:
            traceback.print_exc()
            print("VERIFY_ERROR self-test input")
            return 2

    if args.limit is None or args.limit < 0:
        parser.error("--limit N là bắt buộc (N >= 0) khi verify")

    try:
        run_dir = resolve_run_dir(args.run_dir)
        result = analyze(run_dir, args.limit)
    except InputError as exc:
        traceback.print_exc()
        print(f"VERIFY_ERROR {exc}")
        return 2
    except OSError as exc:
        traceback.print_exc()
        print(f"VERIFY_ERROR {exc}")
        return 2

    print_report(result)
    payload = result.payload()
    return 0 if payload["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
