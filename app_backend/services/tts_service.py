from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from app_backend.core.settings import Settings
from app_backend.services.frame_sync import compute_frame_sync
from app_backend.services.omnivoice_tts import (
    OMNIVOICE_DEFAULT_LANGUAGE,
    get_omnivoice_model,
    synthesize_omnivoice_to_mp3,
)
from app_backend.services.project_service import ProjectService
from app_backend.services.system_capabilities import SystemCapabilitiesService
from app_backend.services.vbee_tts_client import DEFAULT_VBEE_VOICE_CODE, synthesize_vbee_to_file
from app_backend.utils.voice_ref_catalog import (
    NGOC_HUYEN_VOICE_ID,
    list_voice_refs_for_ui,
)

from dataclasses import dataclass

logger = logging.getLogger("MKStudio.TtsService")


@dataclass(frozen=True, slots=True)
class SubmitFrameResult:
    """Kết quả từ submit_frame_job — thay thế dict|str union."""

    job_id: str | None = None
    audio_path: str | None = None
    skipped: bool = False
    reused_existing: bool = False

MAX_COMBINED_TTS_CHARS = 20000
DEFAULT_TTS_SYNTH_TIMEOUT_SEC = 60
DEFAULT_OMNIVOICE_SYNTH_ATTEMPTS = 3
ProgressCb = Callable[[str, int, dict[str, Any] | None], None]
# TTS vbee luôn serialize: gửi 1 lần 1 frame, không pool. Server OmniVoice là
# queue + worker pool, gửi song song dễ quá tải/rate-limit.
_VBEE_SYNTH_LOCK = asyncio.Lock()

GOOGLE_VOICES: list[dict[str, str]] = [{"id": "vi", "name": "Tiếng Việt", "locale": "vi"}]
FALLBACK_TTS_VOICES = {
    "edge": "vi-VN-HoaiMyNeural",
    "google": "vi",
    "vbee": DEFAULT_VBEE_VOICE_CODE,
    "omnivoice": NGOC_HUYEN_VOICE_ID,
}


def _is_vietnamese_locale(locale: str) -> bool:
    return (locale or "").strip().lower().replace("_", "-").startswith("vi")


def _resolve_available_tts_engine(
    engine: str,
    voice_id: str,
) -> tuple[str, str, str | None]:
    requested = engine if engine in FALLBACK_TTS_VOICES else "edge"
    caps = SystemCapabilitiesService().tts_engines()
    if bool((caps.get(requested) or {}).get("available")):
        return requested, voice_id.strip() or FALLBACK_TTS_VOICES[requested], None

    reason = str((caps.get(requested) or {}).get("reason") or "engine không sẵn sàng")
    raise ValueError(
        f"Engine TTS đã chọn chưa sẵn sàng: {requested}. {reason} "
        "App sẽ không tự đổi sang engine khác."
    )


def _preprocess_tts_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[^\w\s\.,!?;:\-\u2013\u2014]", " ", text, flags=re.UNICODE)
    text = text.replace("_", " ")
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"([!?]){2,}", r"\1", text)
    text = re.sub(r"\.{3,}", "...", text)
    text = re.sub(r":\s*[-.!?;:,\s]+$", ".", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(" ,;:")


_OCR_TAG_RE = re.compile(
    r"\[(L\u1eddi d\u1eabn|H\u1ec7 th\u1ed1ng|\u00c2m thanh)\]\s*", re.IGNORECASE
)
_PARENTHETICAL_THOUGHT_RE = re.compile(r"\s*\(ngh\u0129 th\u1ea7m\)\s*:?\s*", re.IGNORECASE)


def _clean_ocr_for_tts(ocr_text: str) -> str:
    """Chu\u1ea9n h\u00f3a OCR \u0111\u1ec3 engine TTS \u0111\u1ecdc m\u01b0\u1ee3t.

    C\u1ed9t ``text_export`` l\u01b0u nguy\u00ean format d\u1ec5 \u0111\u1ecdc tr\u00ean UI (c\u00f3 ``[L\u1eddi d\u1eabn]``,
    d\u1ea5u ``"..."``, ``(ngh\u0129 th\u1ea7m)``). Khi \u0111em \u0111i TTS, c\u00e1c marker n\u00e0y ph\u1ea3i bi\u1ebfn
    th\u00e0nh d\u1ea5u ch\u1ea5m c\u00e2u/kho\u1ea3ng ngh\u1ec9 t\u1ef1 nhi\u00ean \u2014 engine \u0111\u1ecdc nguy\u00ean v\u0103n ``"l\u1eddi
    d\u1eabn"`` r\u1ea5t kh\u00f3 nghe.
    """
    if not ocr_text:
        return ""
    cleaned: list[str] = []
    for raw_line in ocr_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # "L\u1eddi d\u1eabn / H\u1ec7 th\u1ed1ng / \u00c2m thanh" \u2192 b\u1ecf marker, \u0111\u1ec3 c\u00e2u ch\u1ea3y th\u1eb3ng.
        line = _OCR_TAG_RE.sub("", line).strip()
        # "(ngh\u0129 th\u1ea7m):" \u2192 ", th\u1ea7m ngh\u0129:" \u0111\u1ec3 c\u00e2u v\u1eabn b\u00e1o hi\u1ec7u n\u1ed9i t\u00e2m.
        line = _PARENTHETICAL_THOUGHT_RE.sub(", th\u1ea7m ngh\u0129: ", line)
        # B\u1ecf d\u1ea5u nh\u00e1y bao quanh c\u00e2u tho\u1ea1i \u2014 engine kh\u00f4ng c\u1ea7n \u0111\u1ecdc d\u1ea5u.
        line = line.replace("\u201c", "").replace("\u201d", "")
        line = line.replace('"', "")
        # Chu\u1ea9n h\u00f3a kho\u1ea3ng tr\u1eafng sau khi b\u00f3c d\u1ea5u.
        line = re.sub(r"\s{2,}", " ", line).strip(" ,;:")
        if line:
            cleaned.append(line)
    return " ".join(cleaned)


def _resolve_tts_source(frame: dict[str, Any]) -> str:
    """Pick the right text to feed the TTS engine for a single frame.

    Sau refactor 1-trường: ``data[i][2]`` (frame.text) là đoạn liền mạch
    DUY NHẤT — đã embed inline dialogue/SFX/system. TTS đọc thẳng đoạn
    này, không ghép thêm.

    Fallback (run cũ chưa migrate):
      1. ``pipeline_state.tts_text`` (run sau Aug 2025 với hybrid 3-output)
      2. Ghép ``frame.text + text_export`` (run rất cũ pre-hybrid)
    """
    txt = (frame.get("text") or "").strip()
    if txt:
        return txt
    pst = frame.get("pipeline_state") or {}
    if isinstance(pst, dict):
        # Run hybrid cũ: ưu tiên tts_text rồi narration_text.
        legacy = (
            (pst.get("tts_text") or "").strip()
            or (pst.get("narration_text") or "").strip()
            or (pst.get("caption") or "").strip()
        )
        if legacy:
            return legacy
    # Run rất cũ: ghép narration + OCR (legacy 2-layer).
    ocr = (frame.get("text_export") or "").strip()
    return _compose_tts_source(txt, ocr)


def _compose_tts_source(narration: str, ocr_text: str) -> str:
    """Combine the writer's narration with the polished OCR transcript so a
    single audio per frame includes both spoken layers (l\u1eddi d\u1eabn + tho\u1ea1i trong
    khung). Used for both ``mode='all'`` (per-frame chunks joined later) and
    per-frame synthesis. Empty parts drop silently so frames with only one
    layer still render cleanly.
    """
    narr = (narration or "").strip()
    ocr_clean = _clean_ocr_for_tts(ocr_text)
    if narr and ocr_clean:
        # Trailing period before the OCR block keeps engine prosody natural \u2014
        # the model treats it as a pause between narration and dialogue lines.
        if not narr.endswith((".", "!", "?", "\u2026")):
            narr = narr + "."
        return f"{narr} {ocr_clean}"
    return narr or ocr_clean


def soft_truncate(text: str, max_chars: int) -> tuple[str, bool]:
    value = text.strip()
    if len(value) <= max_chars:
        return value, False
    cut = value[:max_chars]
    for sep in ("\n\n", "\n", " "):
        idx = cut.rfind(sep)
        if idx > int(max_chars * 0.82):
            return value[:idx].strip(), True
    return cut.rstrip(), True


def _project_root(ps: ProjectService) -> Path:
    fp = ps.manager.file_path
    if not fp:
        raise ValueError("Chưa mở project.")
    return Path(fp).resolve().parent


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


async def _list_edge_voices() -> list[dict[str, str]]:
    try:
        import edge_tts

        voices = await edge_tts.list_voices()
        out: list[dict[str, str]] = []
        for voice in voices:
            short = voice.get("ShortName") or voice.get("Name") or ""
            name = voice.get("FriendlyName") or short
            locale = voice.get("Locale") or ""
            if short and _is_vietnamese_locale(locale):
                out.append(
                    {
                        "id": short,
                        "name": f"{name} ({locale})" if locale else name,
                        "locale": locale,
                    }
                )
        out.sort(key=lambda item: (item.get("locale") or "", item["name"]))
        return out
    except Exception as exc:
        logger.warning("edge_list_voices_failed: %s", exc)
        return [{"id": "vi-VN-HoaiMyNeural", "name": "Hoài My (vi-VN)", "locale": "vi-VN"}]


class TtsService:
    def __init__(self, project_service: ProjectService) -> None:
        self._ps = project_service
        self._omnivoice_num_step = 32
        self._omnivoice_guidance_scale = 2.0

    def _frame_prosody(self, row_index: int) -> dict[str, Any] | None:
        """Return prosody hints stored on the frame's pipeline_state.

        Phase 5 TTS Director: Pool_X writes
        ``{rate, pitch, pre_silence_ms, post_silence_ms, emphasis}``
        per frame. We read it here at synthesis time so the engine can
        post-process the audio (currently: silence padding via ffmpeg;
        rate/pitch are reserved for engines that support them).
        """
        try:
            state = self._ps.manager.get_frame_pipeline_state_by_row(row_index)
        except Exception:
            return None
        if not isinstance(state, dict):
            return None
        prosody = state.get("prosody")
        if not isinstance(prosody, dict):
            return None
        return prosody

    @staticmethod
    def _apply_silence_padding(audio_path: Path, prosody: dict[str, Any]) -> bool:
        """Pad audio with silence before/after based on prosody hints.

        Returns True if the file was rewritten. Failures are non-fatal —
        the caller keeps the original audio.
        """
        try:
            pre_ms = int(prosody.get("pre_silence_ms", 0) or 0)
            post_ms = int(prosody.get("post_silence_ms", 0) or 0)
        except (TypeError, ValueError):
            return False
        pre_ms = max(0, min(1500, pre_ms))
        post_ms = max(0, min(1500, post_ms))
        if pre_ms == 0 and post_ms == 0:
            return False
        try:
            import subprocess

            from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin

            ffmpeg = resolve_ffmpeg_bin()
            if not ffmpeg:
                return False
            tmp = audio_path.with_name(f"{audio_path.stem}.padded{audio_path.suffix}")
            adelay = f"{pre_ms}|{pre_ms}" if pre_ms else "0|0"
            apad = f"pad_dur={post_ms / 1000.0}" if post_ms else None
            af_parts = []
            if pre_ms:
                af_parts.append(f"adelay={adelay}")
            if apad:
                af_parts.append(apad)
            af = ",".join(af_parts)
            cmd = [
                ffmpeg,
                "-y",
                "-i",
                str(audio_path),
                "-af",
                af,
                "-c:a",
                "libmp3lame",
                str(tmp),
            ]
            result = subprocess.run(cmd, capture_output=True, timeout=30)
            if result.returncode == 0 and tmp.exists() and tmp.stat().st_size > 128:
                tmp.replace(audio_path)
                return True
            tmp.unlink(missing_ok=True)
        except Exception:
            return False
        return False

    def _set_frame_tts(self, row_index: int, tts: dict[str, Any] | None) -> bool:
        pipeline = self._ps.manager.get_pipeline_settings()
        frames = pipeline.setdefault("frames", {})
        key = str(row_index)
        old = dict(frames.get(key, {}) or {})
        cur = dict(old)
        if tts is None:
            cur.pop("tts", None)
            cur.pop("sync", None)
        else:
            cur["tts"] = tts
        if cur == old:
            return False
        frames[key] = cur
        pipeline["frames"] = frames
        self._ps.manager.project_settings["pipeline"] = pipeline
        self._ps.manager.mark_as_modified()
        return True

    @staticmethod
    def _text_hash(text: str) -> str:
        return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]

    @staticmethod
    def _audio_file_looks_ready(out_file: Path) -> bool:
        try:
            return out_file.is_file() and out_file.stat().st_size > 128
        except OSError:
            return False

    @staticmethod
    def _manifest_path(out_file: Path) -> Path:
        return out_file.with_suffix(out_file.suffix + ".json")

    @staticmethod
    def _read_manifest(out_file: Path) -> dict[str, Any]:
        try:
            data = json.loads(TtsService._manifest_path(out_file).read_text(encoding="utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _write_manifest(out_file: Path, meta: dict[str, Any]) -> None:
        TtsService._manifest_path(out_file).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _write_manifest_if_changed(out_file: Path, meta: dict[str, Any]) -> bool:
        manifest_path = TtsService._manifest_path(out_file)
        payload = json.dumps(meta, ensure_ascii=False, indent=2)
        try:
            if manifest_path.is_file() and manifest_path.read_text(encoding="utf-8") == payload:
                return False
        except OSError:
            pass
        manifest_path.write_text(payload, encoding="utf-8")
        return True

    @staticmethod
    def _settings_hash(engine: str, voice_id: str, ref_audio: str, ref_text: str) -> str:
        raw = json.dumps(
            {
                "engine": engine,
                "voice": voice_id,
                "ref_audio_path": str(Path(ref_audio).expanduser()) if ref_audio else "",
                "ref_text_hash": hashlib.md5(
                    ref_text.encode("utf-8"), usedforsecurity=False
                ).hexdigest()[:16],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]

    def _build_frame_tts_meta(
        self,
        *,
        row_index: int,
        txt: str,
        out_file: Path,
        root: Path,
        engine: str,
        voice_id: str,
        ref_audio: str,
        ref_text: str,
    ) -> dict[str, Any]:
        voice_meta = DEFAULT_VBEE_VOICE_CODE if engine == "vbee" else voice_id
        return {
            "audio_path": _rel(out_file, root),
            "engine": engine,
            "voice": voice_meta,
            "source_hash": self._text_hash(txt),
            "settings_hash": self._settings_hash(engine, voice_meta, ref_audio, ref_text),
            "frame_index": row_index,
            "updated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }

    def _existing_tts_meta(
        self,
        row_index: int,
        txt: str,
        out_file: Path,
        *,
        root: Path,
        engine: str,
        voice_id: str,
        ref_audio: str,
        ref_text: str,
    ) -> dict[str, Any] | None:
        if not self._audio_file_looks_ready(out_file):
            return None
        # Kiểm tra text hiện tại khớp với audio đã sinh — nếu text đổi thì
        # KHÔNG reuse audio cũ, buộc sinh lại.
        manifest = self._read_manifest(out_file)
        meta = self._build_frame_tts_meta(
            row_index=row_index,
            txt=txt,
            out_file=out_file,
            root=root,
            engine=engine,
            voice_id=voice_id,
            ref_audio=ref_audio,
            ref_text=ref_text,
        )
        if manifest:
            if (
                manifest.get("source_hash") == meta["source_hash"]
                and manifest.get("settings_hash") == meta["settings_hash"]
            ):
                return manifest
            # Manifest có nhưng hash không khớp (text hoặc voice đã đổi) → buộc re-synth
            logger.info(
                "tts_hash_mismatch frame=%s text/voice changed — regenerate audio", row_index
            )
            return None
        # File có sẵn nhưng chưa có manifest (legacy) → trust file, reuse.
        meta["trusted_existing_file"] = True
        meta["resume_reason"] = "audio_file_exists"
        return meta

    def _tts_up_to_date(self, row_index: int, txt: str, out_file: Path) -> bool:
        if not self._audio_file_looks_ready(out_file):
            return False
        pipeline = self._ps.manager.get_pipeline_settings()
        saved_hash = (
            (pipeline.get("frames", {}).get(str(row_index), {}) or {})
            .get("tts", {})
            .get("source_hash", "")
        )
        return saved_hash == self._text_hash(txt)

    async def get_options(self) -> dict[str, Any]:
        edge_voices = await _list_edge_voices()
        local_voices = await asyncio.to_thread(list_voice_refs_for_ui)
        if not local_voices:
            local_voices = [{"id": NGOC_HUYEN_VOICE_ID, "name": "Ngọc Huyền", "locale": "vi-VN"}]
        readiness = SystemCapabilitiesService().tts_engines()
        engines = [
            {"id": "omnivoice", "name": "OmniVoice (local, đa ngôn ngữ)"},
            {"id": "vbee", "name": "Vbee TTS"},
            {"id": "edge", "name": "Microsoft Edge TTS"},
            {"id": "google", "name": "Google TTS (gTTS)"},
        ]
        for engine in engines:
            cap = readiness.get(engine["id"]) or {}
            engine["available"] = bool(cap.get("available"))
            if cap.get("reason"):
                engine["reason"] = str(cap.get("reason"))
        return {
            "engines": engines,
            "engine_status": readiness,
            "voices_by_engine": {
                "edge": edge_voices,
                "google": GOOGLE_VOICES,
                "vbee": Settings.load_vbee_tts().get("voices") or [],
            },
        }

    async def _synth_edge(self, text: str, voice: str, out_path: Path) -> None:
        import edge_tts

        out_path.parent.mkdir(parents=True, exist_ok=True)
        await edge_tts.Communicate(text, voice).save(str(out_path))

    def _synth_google(self, text: str, lang: str, out_path: Path) -> None:
        from gtts import gTTS

        out_path.parent.mkdir(parents=True, exist_ok=True)
        lc = (lang or "vi").lower().replace("_", "-")
        if lc in ("zh-cn", "zh-hans"):
            gcode = "zh-cn"
        elif lc in ("zh-tw", "zh-hant"):
            gcode = "zh-tw"
        else:
            gcode = lc.split("-")[0]
        gTTS(text=text, lang=gcode).save(str(out_path))

    async def _synth_vbee(self, text: str, out_path: Path, voice_id: str | None = None) -> None:
        await asyncio.to_thread(synthesize_vbee_to_file, text, out_path, voice_id)

    def _resolve_voice_ref(
        self,
        voice_id: str,
        ref_audio_path: str,
        ref_text: str,
    ) -> tuple[str, str]:
        defaults = Settings.load_tts_tool_defaults()
        ra = (ref_audio_path or defaults.get("ref_audio_path") or "").strip()
        rt = (ref_text or defaults.get("ref_text") or "").strip()
        if ra and rt:
            return ra, rt
        from app_backend.utils.voice_ref_catalog import resolve_voice_ref

        return resolve_voice_ref(voice_id)

    async def _synth_omnivoice(self, text: str, out_path: Path, ra: str, rt: str) -> None:
        await asyncio.to_thread(
            synthesize_omnivoice_to_mp3,
            text=text,
            out_path=out_path,
            ref_audio=ra,
            ref_text=rt,
            language=OMNIVOICE_DEFAULT_LANGUAGE,
            num_step=self._omnivoice_num_step,
            guidance_scale=self._omnivoice_guidance_scale,
        )

    async def _synth_selected_engine(
        self,
        text: str,
        engine: str,
        voice_id: str,
        out_file: Path,
        *,
        ref_audio: str,
        ref_text: str,
        attempt: int = 1,
    ) -> None:
        temp_file = out_file.with_name(f"{out_file.stem}.attempt{attempt}.tmp{out_file.suffix}")
        temp_file.unlink(missing_ok=True)
        if engine == "edge":
            await self._synth_edge(text, voice_id, temp_file)
        elif engine == "google":
            await asyncio.to_thread(self._synth_google, text, voice_id, temp_file)
        elif engine == "vbee":
            async with _VBEE_SYNTH_LOCK:
                await self._synth_vbee(text, temp_file, voice_id)
        elif engine == "omnivoice":
            await self._synth_omnivoice(text, temp_file, ref_audio, ref_text)
        else:
            raise ValueError("Engine không hỗ trợ.")
        try:
            temp_file.replace(out_file)
        except Exception:
            import shutil

            shutil.copy2(temp_file, out_file)
            temp_file.unlink(missing_ok=True)

    async def _synth_selected_engine_with_retry(
        self,
        text: str,
        engine: str,
        voice_id: str,
        out_file: Path,
        *,
        ref_audio: str,
        ref_text: str,
        frame_index: int,
        progress_callback: ProgressCb | None = None,
        base_detail: dict[str, Any] | None = None,
    ) -> None:
        attempts = 4  # Retry toi da 4 lan cho tat ca cac engine
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                if progress_callback:
                    detail = dict(base_detail or {})
                    detail.update(
                        {
                            "tts_action": "generating",
                            "tts_attempt": attempt,
                            "tts_max_attempts": attempts,
                            "frame_index": frame_index,
                        }
                    )
                    if engine == "omnivoice":
                        message = (
                            f"TTS frame {frame_index + 1}: OmniVoice đang load/sinh audio"
                            + (f" (lần {attempt}/{attempts})" if attempts > 1 else "")
                            + ". CPU có thể mất vài phút ở frame đầu…"
                        )
                    else:
                        message = (
                            f"TTS frame {frame_index + 1}: đang tạo audio"
                            + (f" (lần {attempt}/{attempts})" if attempts > 1 else "")
                            + "…"
                        )
                    progress_callback(message, int(detail.get("progress") or 10), detail)
                await self._synth_selected_engine(
                    text,
                    engine,
                    voice_id,
                    out_file,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    attempt=attempt,
                )
                return
            except asyncio.TimeoutError as exc:
                last_error = exc
                logger.warning(
                    "tts_frame_timeout frame=%s attempt=%s/%s", frame_index, attempt, attempts
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "tts_frame_failed frame=%s attempt=%s/%s error=%s",
                    frame_index,
                    attempt,
                    attempts,
                    exc,
                )
            out_file.with_name(f"{out_file.stem}.attempt{attempt}.tmp{out_file.suffix}").unlink(
                missing_ok=True
            )
            if attempt < attempts:
                # Exponential backoff nhe: 1.5s, 3.0s, 4.5s
                backoff_sec = attempt * 1.5
                await asyncio.sleep(backoff_sec)
        message = str(last_error or "").strip()
        if isinstance(last_error, asyncio.TimeoutError) and not message:
            message = f"quá thời gian {DEFAULT_TTS_SYNTH_TIMEOUT_SEC}s"
        raise RuntimeError(
            f"TTS frame {frame_index + 1} lỗi sau {attempts} lần: {message}"
        ) from last_error

    @staticmethod
    def _emit_tts_progress(
        progress_callback: ProgressCb | None,
        *,
        message: str,
        pct: int,
        frame_index: int | None,
        total_frames: int,
        reused_count: int,
        generated_count: int,
        skipped_count: int,
        action: str,
        audio_path: str = "",
    ) -> None:
        if not progress_callback:
            return
        detail: dict[str, Any] = {
            "phase": "tts",
            "stage": "tts_per_frame",
            "message": message,
            "progress": pct,
            "total_frames": total_frames,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
            "tts_action": action,
        }
        if frame_index is not None:
            detail["frame_index"] = frame_index
            detail["current"] = frame_index + 1
        if audio_path:
            detail["audio_path"] = audio_path
        progress_callback(message, pct, detail)

    async def submit_frame_job(
        self,
        frame_index: int,
        text: str,
        engine: str,
        voice_id: str,
    ) -> SubmitFrameResult:
        """Fire TTS job immediately, return SubmitFrameResult.

        Pattern: call submit for many frames at once (fire-and-forget),
        then call await_frame_job per frame to poll+download in parallel.
        Only works for engine='vbee'. Falls back to synthesize_frame for others.
        """
        from app_backend.services.vbee_tts_client import submit_vbee_job

        engine_r, voice_id_r, _ = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        out_file = tts_dir / f"frame_{frame_index:05d}.mp3"
        txt = _preprocess_tts_text(text)

        if not txt:
            return SubmitFrameResult(skipped=True)

        # Check reuse first — no need to hit server
        existing_meta = self._existing_tts_meta(
            frame_index,
            txt,
            out_file,
            root=root,
            engine=engine_r,
            voice_id=voice_id_r,
            ref_audio="",
            ref_text="",
        )
        if existing_meta is not None:
            self._set_frame_tts(frame_index, existing_meta)
            self._write_manifest_if_changed(out_file, existing_meta)
            return SubmitFrameResult(
                audio_path=existing_meta["audio_path"],
                reused_existing=True,
            )

        if engine_r != "vbee":
            # Non-vbee: no fire-and-forget, fall back to full synthesize
            res = await self.synthesize_frame(frame_index, text, engine, voice_id)
            return SubmitFrameResult(
                audio_path=res.get("audio_path"),
                skipped=res.get("skipped", False),
                reused_existing=res.get("reused_existing", False),
            )

        job_id = await submit_vbee_job(txt, voice_id_r)
        logger.info("tts_submit frame=%d job=%s", frame_index, job_id)
        return SubmitFrameResult(job_id=job_id)

    async def resubmit_frame_job(
        self,
        frame_index: int,
        text: str,
        engine: str,
        voice_id: str,
    ) -> SubmitFrameResult:
        """Resubmit TTS job mới khi retry — bỏ qua reuse check.

        Dùng khi job cũ timeout/stuck trên server. Không check reuse vì
        audio file cũ có thể corrupted hoặc stale từ lần timeout.
        """
        from app_backend.services.vbee_tts_client import submit_vbee_job

        engine_r, voice_id_r, _ = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)
        txt = _preprocess_tts_text(text)

        if not txt:
            return SubmitFrameResult(skipped=True)

        if engine_r != "vbee":
            # Non-vbee: fall back to full synthesize
            res = await self.synthesize_frame(frame_index, text, engine, voice_id)
            return SubmitFrameResult(
                audio_path=res.get("audio_path"),
                skipped=res.get("skipped", False),
                reused_existing=res.get("reused_existing", False),
            )

        job_id = await submit_vbee_job(txt, voice_id_r)
        logger.info("tts_resubmit frame=%d job=%s", frame_index, job_id)
        return SubmitFrameResult(job_id=job_id)

    async def await_frame_job(
        self,
        frame_index: int,
        text: str,
        engine: str,
        voice_id: str,
        job_id: str,
    ) -> dict[str, Any]:
        """Poll + download a previously submitted vbee job, save audio, return audio_path dict."""
        from app_backend.services.vbee_tts_client import await_vbee_job

        engine_r, voice_id_r, _ = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        txt = _preprocess_tts_text(text)
        # Use attempt2 suffix to not conflict with existing attempt1 files
        out_file = tts_dir / f"frame_{frame_index:05d}.mp3"

        await await_vbee_job(job_id, out_file)

        meta = self._build_frame_tts_meta(
            row_index=frame_index,
            txt=txt,
            out_file=out_file,
            root=root,
            engine=engine_r,
            voice_id=voice_id_r,
            ref_audio="",
            ref_text="",
        )
        self._write_manifest(out_file, meta)
        self._set_frame_tts(frame_index, meta)
        # save_project() gọi SAU KHI builders xong ở manager.py để tránh
        # race condition khi N builders ghi project cùng lúc.
        return {"audio_path": meta["audio_path"], "skipped": False}

    async def synthesize_frame(
        self,
        frame_index: int,
        text: str,
        engine: str,
        voice_id: str,
        *,
        cancel_check=None,
    ) -> dict[str, Any]:
        """TTS 1 frame duy nhất, return dict {audio_path, reused_existing, skipped}.

        Dùng cho gối đầu: gọi ngay khi frame vừa có text, không cần chạy
        toàn bộ vòng lặp run() qua tất cả frames.
        """
        engine, voice_id, _ = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)

        ref_audio = ref_text_resolved = ""
        if engine == "omnivoice":
            ref_audio, ref_text_resolved = self._resolve_voice_ref(voice_id, "", "")
            omni_defaults = Settings.load_tts_tool_defaults()
            self._omnivoice_num_step = omni_defaults.get("omnivoice_num_step", 32)
            self._omnivoice_guidance_scale = omni_defaults.get("omnivoice_guidance_scale", 2.0)

        txt = _preprocess_tts_text(text)
        if not txt:
            return {"audio_path": None, "skipped": True, "reason": "empty"}

        out_file = tts_dir / f"frame_{frame_index:05d}.mp3"

        # Check reuse — đọc từ project data hiện tại (text đã được _persist lưu)
        from app_backend.services.frame_sync import compute_frame_sync

        existing_meta = self._existing_tts_meta(
            frame_index,
            txt,
            out_file,
            root=root,
            engine=engine,
            voice_id=voice_id,
            ref_audio=ref_audio,
            ref_text=ref_text_resolved,
        )
        if existing_meta is not None:
            self._set_frame_tts(frame_index, existing_meta)
            self._write_manifest_if_changed(out_file, existing_meta)
            return {
                "audio_path": existing_meta["audio_path"],
                "reused_existing": True,
                "skipped": False,
            }

        await self._synth_selected_engine_with_retry(
            txt,
            engine,
            voice_id,
            out_file,
            ref_audio=ref_audio,
            ref_text=ref_text_resolved,
            frame_index=frame_index,
        )

        prosody = self._frame_prosody(frame_index)
        if prosody:
            self._apply_silence_padding(out_file, prosody)

        meta = self._build_frame_tts_meta(
            row_index=frame_index,
            txt=txt,
            out_file=out_file,
            root=root,
            engine=engine,
            voice_id=voice_id,
            ref_audio=ref_audio,
            ref_text=ref_text_resolved,
        )
        self._write_manifest(out_file, meta)
        self._set_frame_tts(frame_index, meta)
        self._ps.manager.save_project()

        return {"audio_path": meta["audio_path"], "skipped": False}

    async def run_stream(
        self,
        *args,
        **kwargs,
    ):
        async for item in self.run(*args, **kwargs):
            yield item

    async def run(
        self,
        mode: str,
        engine: str,
        voice_id: str,
        *,
        ref_audio_path: str = "",
        ref_text: str = "",
        omnivoice_num_step: int | None = None,
        omnivoice_guidance_scale: float | None = None,
        skip_existing_per_frame_files: bool = False,
        progress_callback: ProgressCb | None = None,
        cancel_check=None,
    ):
        engine, voice_id, fallback_message = _resolve_available_tts_engine(engine, voice_id)
        root = _project_root(self._ps)
        tts_dir = root / "tts"
        tts_dir.mkdir(parents=True, exist_ok=True)

        frames = self._ps.list_frames()
        if not frames:
            raise ValueError("Không có dòng nào để đọc.")

        pipeline = self._ps.manager.get_pipeline_settings()
        tts_block = dict(pipeline.get("tts") or {})
        ref_audio = ref_text_resolved = ""
        if engine == "omnivoice":
            ref_audio, ref_text_resolved = self._resolve_voice_ref(
                voice_id, ref_audio_path, ref_text
            )
            omni_defaults = Settings.load_tts_tool_defaults()
            step_value = (
                omnivoice_num_step
                if omnivoice_num_step is not None
                else omni_defaults.get("omnivoice_num_step")
            )
            guidance_value = (
                omnivoice_guidance_scale
                if omnivoice_guidance_scale is not None
                else omni_defaults.get("omnivoice_guidance_scale")
            )
            self._omnivoice_num_step = Settings._clamp_omnivoice_num_step(step_value)
            self._omnivoice_guidance_scale = Settings._clamp_omnivoice_guidance(guidance_value)
            if not ref_audio or not ref_text_resolved:
                raise ValueError(
                    "OmniVoice: thiếu ref audio/text giọng. Mở TTS → chọn Vbee để app tạo ref, "
                    "hoặc đặt ref.mp3 + ref.txt vào data/vbee/f5_voice_refs/ngoc_huyen."
                )
            # Warm the cached OmniVoice model once before the first frame.
            # The adapter keeps this instance for the process lifetime so a
            # batch run does not reload model weights per frame.
            if progress_callback:
                progress_callback(
                    "OmniVoice đang load model lần đầu cho cả batch…",
                    3,
                    {"phase": "tts", "stage": "omnivoice_warmup", "progress": 3},
                )
            await asyncio.to_thread(get_omnivoice_model)

        if mode == "all":
            parts: list[str] = []
            for frame in frames:
                combined = _resolve_tts_source(frame)
                processed = _preprocess_tts_text(combined)
                if processed:
                    parts.append(processed)
            combined_text = "\n\n".join(parts)
            if not combined_text.strip():
                raise ValueError("Tất cả ô văn bản đang trống.")
            to_speak, truncated = soft_truncate(combined_text, MAX_COMBINED_TTS_CHARS)
            out_file = tts_dir / "combined.mp3"
            await self._synth_selected_engine(
                to_speak,
                engine,
                voice_id,
                out_file,
                ref_audio=ref_audio,
                ref_text=ref_text_resolved,
            )
            tts_block["combined"] = {
                "audio_path": _rel(out_file, root),
                "char_count": len(to_speak),
                "truncated": truncated,
                "engine": engine,
                "voice": DEFAULT_VBEE_VOICE_CODE if engine == "vbee" else voice_id,
            }
            pipeline["tts"] = tts_block
            self._ps.manager.project_settings["pipeline"] = pipeline
            self._ps.manager.mark_as_modified()
            self._ps.manager.save_project()
            yield {
                "mode": "all",
                "combined": tts_block["combined"],
                "frames": None,
                "engine_fallback": fallback_message,
            }
            return

        results: list[dict[str, Any]] = []
        reused_count = 0
        generated_count = 0
        skipped_count = 0
        metadata_changed = False
        total_frames = len(frames)
        # ponytail: cache project data once — avoids O(n^2) normalize_row calls per frame
        _cached_project_rows = (
            self._ps.manager.get_project_data()
            if hasattr(self._ps.manager, "get_project_data")
            else None
        )
        for frame in frames:
            if callable(cancel_check) and cancel_check():
                raise asyncio.CancelledError()
            idx = int(frame.get("index", 0))
            combined = _resolve_tts_source(frame)
            txt = _preprocess_tts_text(combined)
            pct = 5 + int(((len(results) + 1) / max(1, total_frames)) * 25)
            if not txt:
                metadata_changed = self._set_frame_tts(idx, None) or metadata_changed
                skipped_count += 1
                res = {"frame_index": idx, "skipped": True, "reason": "empty"}
                results.append(res)
                yield res
                self._emit_tts_progress(
                    progress_callback,
                    message=f"TTS frame {idx + 1}/{total_frames}: bỏ qua vì trống.",
                    pct=pct,
                    frame_index=idx,
                    total_frames=total_frames,
                    reused_count=reused_count,
                    generated_count=generated_count,
                    skipped_count=skipped_count,
                    action="skipped",
                )
                continue

            out_file = tts_dir / f"frame_{idx:05d}.mp3"
            existing_meta = (
                self._existing_tts_meta(
                    idx,
                    txt,
                    out_file,
                    root=root,
                    engine=engine,
                    voice_id=voice_id,
                    ref_audio=ref_audio,
                    ref_text=ref_text_resolved,
                )
                if skip_existing_per_frame_files
                else None
            )
            if existing_meta is not None:
                current_tts_meta = (frame.get("pipeline_state") or {}).get("tts")
                if current_tts_meta != existing_meta:
                    metadata_changed = self._set_frame_tts(idx, existing_meta) or metadata_changed
                    if _cached_project_rows is not None:
                        rows = _cached_project_rows
                        if 0 <= idx < len(rows):
                            _im, _vr, _tr, _te, _zin = rows[idx]
                            new_sync = compute_frame_sync(
                                text=str(
                                    _tr
                                    or (frame.get("pipeline_state") or {}).get("narration_text")
                                    or (frame.get("pipeline_state") or {}).get("caption")
                                    or ""
                                ),
                                image_path=_im,
                                video_reup_path=_vr,
                                pipeline_state=dict(
                                    frame.get("pipeline_state") or {}, tts=existing_meta
                                ),
                            )
                            self._ps.manager.update_frame_pipeline_state(
                                idx, {"sync": new_sync}, record_history=False, emit_change=False
                            )
                    metadata_changed = (
                        self._write_manifest_if_changed(out_file, existing_meta) or metadata_changed
                    )
                reused_count += 1
                res = {
                    "frame_index": idx,
                    "audio_path": existing_meta["audio_path"],
                    "skipped": False,
                    "reused_existing": True,
                }
                results.append(res)
                yield res
                # Throttling log progress khi reuse: log theo bước hợp lý dựa vào tổng số frame
                log_step = max(50, total_frames // 20)
                if idx + 1 == total_frames or (idx + 1) % log_step == 0 or idx == 0:
                    self._emit_tts_progress(
                        progress_callback,
                        message=(
                            f"TTS ({reused_count}/{total_frames}): đã có audio, bỏ qua quét nhanh."
                        ),
                        pct=pct,
                        frame_index=idx,
                        total_frames=total_frames,
                        reused_count=reused_count,
                        generated_count=generated_count,
                        skipped_count=skipped_count,
                        action="reused",
                        audio_path=existing_meta["audio_path"],
                    )
                continue

            base_detail = {
                "phase": "tts",
                "stage": "tts_per_frame",
                "progress": pct,
                "total_frames": total_frames,
                "reused_existing": reused_count,
                "generated": generated_count,
                "skipped": skipped_count,
            }
            try:
                await self._synth_selected_engine_with_retry(
                    txt,
                    engine,
                    voice_id,
                    out_file,
                    ref_audio=ref_audio,
                    ref_text=ref_text_resolved,
                    frame_index=idx,
                    progress_callback=progress_callback,
                    base_detail=base_detail,
                )
            except Exception as e:
                logger.error(f"TTS frame {idx} failed, skipping: {e}")
                results.append({"frame_index": idx, "skipped": True, "error": str(e)})
                continue

            # TTS Director: apply prosody silence padding from Pool_X
            # hints. Non-fatal — failure leaves the original audio.
            prosody = self._frame_prosody(idx)
            if prosody:
                self._apply_silence_padding(out_file, prosody)
            meta = self._build_frame_tts_meta(
                row_index=idx,
                txt=txt,
                out_file=out_file,
                root=root,
                engine=engine,
                voice_id=voice_id,
                ref_audio=ref_audio,
                ref_text=ref_text_resolved,
            )
            self._write_manifest(out_file, meta)
            self._set_frame_tts(idx, meta)
            if _cached_project_rows is not None:
                rows = _cached_project_rows
                if 0 <= idx < len(rows):
                    _im, _vr, _tr, _te, _zin = rows[idx]
                    new_sync = compute_frame_sync(
                        text=str(
                            _tr
                            or (frame.get("pipeline_state") or {}).get("narration_text")
                            or (frame.get("pipeline_state") or {}).get("caption")
                            or ""
                        ),
                        image_path=_im,
                        video_reup_path=_vr,
                        pipeline_state=dict(frame.get("pipeline_state") or {}, tts=meta),
                    )
                    self._ps.manager.update_frame_pipeline_state(
                        idx, {"sync": new_sync}, record_history=False, emit_change=False
                    )
            self._ps.manager.save_project()
            generated_count += 1
            res = {"frame_index": idx, "audio_path": meta["audio_path"], "skipped": False}
            results.append(res)
            yield res
            self._emit_tts_progress(
                progress_callback,
                message=f"TTS frame {idx + 1}/{total_frames}: tạo audio xong.",
                pct=pct,
                frame_index=idx,
                total_frames=total_frames,
                reused_count=reused_count,
                generated_count=generated_count,
                skipped_count=skipped_count,
                action="generated",
                audio_path=meta["audio_path"],
            )

        if metadata_changed:
            self._ps.manager.save_project()
        yield {
            "mode": "per_frame",
            "combined": None,
            "frames": results,
            "engine_fallback": fallback_message,
            "reused_existing": reused_count,
            "generated": generated_count,
            "skipped": skipped_count,
        }
