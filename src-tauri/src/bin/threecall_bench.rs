//! Bench 3-call Narration V2: Observer (ảnh, không context) → Story Director
//! (danh tính + frame_role + dialogues theo OCR ID + narrative_plan) → **Pre-Writer
//! Resolver tất định** (visual_ref → track_id → entity_id, SPEC §11) → Writer
//! (kể theo sự kiện) → validator Writer (SPEC §18) → renderer tất định.
//!
//! Artifact mỗi frame mang `resolved_plan` (contract §15) là nguồn sự thật; field
//! `plan` chỉ là view legacy cho audit cũ. Mọi lỗi parse/resolve/validate đi vào
//! `warnings` + `meta.batches[].stages` với reason code, không bị nuốt im lặng.
//! State xuyên batch nằm trong `RollingStoryState` (commit kèm stage status);
//! registry danh tính trong `EntityRegistry`.
//!
//! CLI: cargo run --bin threecall_bench -- --mk <path> [--limit N] [--model M]
//!      [--out test_output/threecall_v2.json]
//!      [--state-in test_output/threecall_state_v2.json]
//!      [--state-out test_output/threecall_state_v2.json]
#![recursion_limit = "256"]

use anyhow::Result;
use mk_studio_lib::models::{AiSettings, CharacterMemory, GlobalSettings, NarrationTier};
use mk_studio_lib::narration_v2::ai_call::{chat_single, encode_image_base64, ChatMessage};
use mk_studio_lib::narration_v2::analyst;
use mk_studio_lib::narration_v2::beats::{
    self, Beat, FrameBeats, FramePlanMeta, RenderConfig, RenderOptions,
};
use mk_studio_lib::narration_v2::beats_writer;
use mk_studio_lib::narration_v2::context_pack::{cap_text, format_character_bible};
use mk_studio_lib::narration_v2::entity_registry::{name_key, AliasAddition, EntityRegistry};
use mk_studio_lib::narration_v2::json_parse::{parse_json_object, scan_frame_objects};
use mk_studio_lib::narration_v2::rolling_state::{
    self, BatchCharacter, BatchCharacterUpdate, BatchDialogue, BatchFrame, BatchPlan,
    BatchStateUpdate, BatchStatus, EventTrace, RollingStoryState,
};
use mk_studio_lib::narration_v2::router::{
    chat_complete_tiered_with_validator, resolve_tiers, TierTarget, DEFAULT_TIER_COOLDOWN_SECS,
};
use mk_studio_lib::narration_v2::types::{FrameEvidence, OcrItem, SpeakerNote};
use mk_studio_lib::story_db::{CharacterProfile, StoryDb};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

// ═══════════════ Trace: stage status + reason code (SPEC §6.2, §11) ═══════════════
//
// Mọi lỗi dữ liệu đi qua đây dưới dạng (stage, reason_code, detail) thay vì
// println! hoặc chuỗi rỗng im lặng. Chưa hardcode tên nhân vật/frame nào.

/// Reason code cho ref không resolve được (SPEC §11) + lỗi parse/policy.
const RC_INVALID_VISUAL_REF: &str = "INVALID_VISUAL_REF";
const RC_TRACK_NOT_FOUND: &str = "TRACK_NOT_FOUND";
const RC_ENTITY_NOT_FOUND: &str = "ENTITY_NOT_FOUND";
const RC_AMBIGUOUS_IDENTITY: &str = "AMBIGUOUS_IDENTITY";
const RC_MISSING_SPEAKER_EVIDENCE: &str = "MISSING_SPEAKER_EVIDENCE";
const RC_CONFLICTING_IDENTITY: &str = "CONFLICTING_IDENTITY";
const RC_LEGACY_ADAPTER_DATA_LOSS: &str = "LEGACY_ADAPTER_DATA_LOSS";

const RC_PLANNER_PARSE_FAILED: &str = "PLANNER_PARSE_FAILED";
const RC_PLANNER_FRAME_MALFORMED: &str = "PLANNER_FRAME_MALFORMED";
const RC_PLANNER_FRAME_MISSING: &str = "PLANNER_FRAME_MISSING";
const RC_PLANNER_CORE_FALLBACK: &str = "PLANNER_CORE_FALLBACK";
const RC_PLANNER_EVENT_ID_DEFAULT: &str = "PLANNER_EVENT_ID_DEFAULT";
const RC_PLANNER_DIALOGUE_ADDED: &str = "PLANNER_DIALOGUE_ADDED";
const RC_PLANNER_DIALOGUE_DROPPED: &str = "PLANNER_DIALOGUE_DROPPED";
/// JSON thiếu `}` ở ranh giới frame; đã chèn lại không mất nội dung (DEGRADED).
const RC_PLANNER_JSON_REPAIRED: &str = "PLANNER_JSON_REPAIRED";
const RC_PLANNER_ALIAS_REJECTED: &str = "PLANNER_ALIAS_REJECTED";
const RC_PLANNER_ALIAS_ACCEPTED: &str = "PLANNER_ALIAS_ACCEPTED";

const RC_INVALID_ROLE: &str = "INVALID_FRAME_ROLE";
const RC_INVALID_MODE: &str = "INVALID_NARRATION_MODE";
const RC_SILENT_WITH_SPEECH: &str = "SILENT_WITH_SPEECH";
const RC_CONTINUATION_AUTO_SILENT: &str = "CONTINUATION_AUTO_SILENT";
const RC_NONE_WITH_NEW_INFO: &str = "NARRATION_MODE_DROPS_NEW_INFO";
const RC_NON_SPEECH_SPEAKER_DROPPED: &str = "NON_SPEECH_SPEAKER_DROPPED";
const RC_PRESENCE_MISMATCH: &str = "PRESENCE_MISMATCH";
const RC_INTENT_WITHOUT_EVIDENCE: &str = "INTENT_WITHOUT_EVIDENCE";

const RC_OBSERVER_PARSE_FAILED: &str = "OBSERVER_PARSE_FAILED";
const RC_OBSERVER_FRAME_MALFORMED: &str = "OBSERVER_FRAME_MALFORMED";
const RC_OBSERVER_FRAME_EMPTY: &str = "OBSERVER_FRAME_EMPTY";
const RC_OBSERVER_FRAME_MISSING: &str = "OBSERVER_FRAME_MISSING";
const RC_OBSERVER_FRAME_REINDEXED: &str = "OBSERVER_FRAME_REINDEXED";

const RC_WRITER_PARSE_FAILED: &str = "WRITER_PARSE_FAILED";
const RC_WRITER_FRAME_MALFORMED: &str = "WRITER_FRAME_MALFORMED";
const RC_WRITER_FRAME_MISSING: &str = "WRITER_FRAME_MISSING";
const RC_WRITER_FRAME_DUPLICATE: &str = "WRITER_FRAME_DUPLICATE";
const RC_WRITER_FRAME_UNEXPECTED: &str = "WRITER_FRAME_UNEXPECTED";
const RC_WRITER_FRAME_NEEDS_PROSE: &str = "WRITER_FRAME_NEEDS_PROSE";
const RC_WRITER_BEAT_INVALID: &str = "WRITER_BEAT_INVALID";
/// Handle đã gắn với entity ở track trước (cùng scene/gần frame) → giữ danh tính.
const RC_IDENTITY_CARRY: &str = "IDENTITY_CARRY";
/// Frame bị Planner đánh SILENT/NONE nhưng thực tế có thông tin mới chưa được
/// truyền tải ở đâu (SPEC §16, regression F3).
const RC_SILENT_WITH_NEW_INFO: &str = "SILENT_WITH_NEW_INFO";
/// Router phải đổi tầng AI giữa stage (fallback provider). Batch không được
/// đánh SUCCESS khi output do tầng dự phòng tạo ra (SPEC §6.2/§28).
const RC_PROVIDER_FALLBACK: &str = "PROVIDER_FALLBACK";
/// Lỗi trình bày beat mà renderer tất định sửa được (bỏ cue lạ, tự gắn nhãn từ
/// resolved speaker, bù quote từ OCR) — dữ liệu vẫn đủ nên chỉ hạ DEGRADED.
const RC_WRITER_BEAT_STYLE: &str = "WRITER_BEAT_STYLE";
/// Writer bỏ trống prose ở frame bắt buộc kể; dùng core_message của Director
/// làm câu kể cứu hộ. Batch chỉ DEGRADED, không được tính là Writer SUCCESS.
const RC_WRITER_PROSE_FALLBACK: &str = "WRITER_PROSE_FALLBACK";
const RC_WRITER_QUOTE_MISSING: &str = "WRITER_QUOTE_MISSING";
const RC_WRITER_QUOTE_ORDER: &str = "WRITER_QUOTE_ORDER";

const RC_RENDERER_QUOTE_BACKFILL: &str = "RENDERER_QUOTE_BACKFILL";
const RC_RENDERER_PROSE_DROPPED: &str = "RENDERER_PROSE_DROPPED";

const RC_STATE_SCENE_MISSING: &str = "STATE_SCENE_MISSING";
const RC_STATE_EVENT_MISSING: &str = "STATE_EVENT_MISSING";

const STAGE_OBSERVER: &str = "observer";
const STAGE_PLANNER_PARSE: &str = "planner_parse";
const STAGE_PLANNER_RESOLVE: &str = "planner_resolve";
const STAGE_WRITER: &str = "writer";
const STAGE_WRITER_VALIDATOR: &str = "writer_validator";
const STAGE_RENDERER: &str = "renderer";
const STAGE_STATE_COMMIT: &str = "state_commit";

/// Trạng thái một stage (SPEC §6.2). Chỉ SUCCESS mới được coi là xác nhận.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Default)]
#[serde(rename_all = "lowercase")]
enum StageStatus {
    #[default]
    Success,
    Degraded,
    Failed,
}

impl StageStatus {
    fn rank(self) -> u8 {
        match self {
            Self::Success => 0,
            Self::Degraded => 1,
            Self::Failed => 2,
        }
    }

    fn merge(self, other: Self) -> Self {
        if other.rank() > self.rank() {
            other
        } else {
            self
        }
    }

    fn as_str(self) -> &'static str {
        match self {
            Self::Success => "success",
            Self::Degraded => "degraded",
            Self::Failed => "failed",
        }
    }

    fn batch_status(self) -> BatchStatus {
        match self {
            Self::Success => BatchStatus::Success,
            Self::Degraded => BatchStatus::Degraded,
            Self::Failed => BatchStatus::Failed,
        }
    }
}

/// Một cảnh báo có stage + mã lý do. `frame_index = None` là cảnh báo cấp lô.
#[derive(Debug, Clone, Serialize)]
struct TraceWarning {
    #[serde(skip_serializing_if = "Option::is_none")]
    frame_index: Option<usize>,
    stage: &'static str,
    code: &'static str,
    detail: String,
}

impl TraceWarning {
    fn frame(
        stage: &'static str,
        code: &'static str,
        frame: usize,
        detail: impl Into<String>,
    ) -> Self {
        Self {
            frame_index: Some(frame),
            stage,
            code,
            detail: detail.into(),
        }
    }

    fn batch(stage: &'static str, code: &'static str, detail: impl Into<String>) -> Self {
        Self {
            frame_index: None,
            stage,
            code,
            detail: detail.into(),
        }
    }

    /// Dạng chuỗi để giữ tương thích field `warnings` cũ của artifact.
    fn line(&self) -> String {
        match self.frame_index {
            Some(frame) => format!(
                "[{code}] F{frame}: {detail}",
                code = self.code,
                detail = self.detail
            ),
            None => format!("[{}] {}", self.code, self.detail),
        }
    }
}

fn push_unique(out: &mut Vec<String>, value: impl Into<String>) {
    let value = value.into();
    if !value.trim().is_empty() && !out.contains(&value) {
        out.push(value);
    }
}

// ═══════════════════════════ Call 1: Observer ═══════════════════════════

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct ObserverCharacter {
    ref_id: String,
    appearance: String,
    outfit: String,
    expression: String,
    action: String,
    gaze: String,
    motion: String,
    interaction_target: String,
    position: String,
    depth: String,
    partial: bool,
    confidence: f32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct ObserverOcr {
    ocr_id: String,
    index: usize,
    kind: String,
    text_class: String,
    bubble_tail_to: String,
    bubble_position: String,
    read_order: usize,
    confidence: f32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct ObserverFrame {
    frame_index: usize,
    characters: Vec<ObserverCharacter>,
    ocr: Vec<ObserverOcr>,
    location_cue: String,
    time_cue: String,
    layout: String,
    scene_cue: String,
    flashback: bool,
    effect_only: bool,
    confidence: f32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct ObserverBatch {
    frames: Vec<ObserverFrame>,
}

fn ocr_id(frame: usize, index: usize) -> String {
    format!("F{frame}:{index}")
}

fn parse_ocr_id(id: &str) -> Option<(usize, usize)> {
    let id = id.trim();
    let rest = id.strip_prefix('F').or_else(|| id.strip_prefix('f'))?;
    let (f, i) = rest.split_once(':')?;
    Some((f.parse().ok()?, i.parse().ok()?))
}

fn frame_number(raw: &str) -> Option<usize> {
    let raw = raw.trim();
    let digits = raw
        .strip_prefix('F')
        .or_else(|| raw.strip_prefix('f'))
        .unwrap_or(raw);
    digits.parse().ok()
}

/// Báo cáo parse Call 1: frame bị drop/parse lỗi phải thấy được, không im lặng.
#[derive(Debug, Clone, Default)]
struct ObserverParseReport {
    raw_chars: usize,
    parse_failed: bool,
    frames_in_raw: usize,
    frames_kept: usize,
    malformed_frames: Vec<String>,
    reindexed_frames: Vec<usize>,
}

impl ObserverBatch {
    /// Parse kèm báo cáo; frame không có characters/ocr vẫn được giữ (không retain-drop)
    /// để stage sau có thể đánh DEGRADED thay vì mất frame.
    fn parse_report(raw: &str) -> (Self, ObserverParseReport) {
        let mut report = ObserverParseReport {
            raw_chars: raw.chars().count(),
            ..Default::default()
        };
        // Quét từng object frame độc lập: model có thể bỏ dấu phẩy giữa các frame
        // hoặc cắt cụt mảng, khiến parse cả khối chỉ giữ được object đầu tiên.
        let scan = scan_frame_objects(raw);
        if scan.occurrences > 0 {
            report.frames_in_raw = scan.occurrences;
            let mut frames = Vec::new();
            for (pos, mut item) in scan.objects.into_iter().enumerate() {
                normalize_frame_value(&mut item);
                match serde_json::from_value::<ObserverFrame>(item) {
                    Ok(frame) => frames.push(frame),
                    Err(err) => report.malformed_frames.push(format!("frame #{pos}: {err}")),
                }
            }
            report.malformed_frames.extend(scan.malformed);
            report.frames_kept = frames.len();
            if !frames.is_empty() {
                return (Self { frames }, report);
            }
            // Không frame nào deserialize được: giữ báo cáo thật, không thử parse
            // khối đã hỏng để tránh che mất lỗi.
            return (Self::default(), report);
        }
        let Some(v) = parse_json_object(raw) else {
            report.parse_failed = true;
            return (Self::default(), report);
        };
        let items = v
            .get("frames")
            .and_then(|f| f.as_array())
            .cloned()
            .unwrap_or_default();
        report.frames_in_raw = items.len();
        let mut frames = Vec::new();
        for (pos, item) in items.into_iter().enumerate() {
            match serde_json::from_value::<ObserverFrame>(item) {
                Ok(frame) => frames.push(frame),
                Err(err) => report.malformed_frames.push(format!("frame #{pos}: {err}")),
            }
        }
        report.frames_kept = frames.len();
        (Self { frames }, report)
    }

    /// Gán lại frame_index theo đúng lô nếu model trả sai/thiếu, rồi sắp xếp.
    fn anchor(&mut self, chunk: &[usize]) -> Vec<usize> {
        let known: HashSet<usize> = chunk.iter().copied().collect();
        let mut reindexed = Vec::new();
        for (pos, frame) in self.frames.iter_mut().enumerate() {
            if !known.contains(&frame.frame_index) {
                if let Some(idx) = chunk.get(pos) {
                    frame.frame_index = *idx;
                    reindexed.push(*idx);
                }
            }
            for (i, item) in frame.ocr.iter_mut().enumerate() {
                if item.ocr_id.trim().is_empty() {
                    item.ocr_id = ocr_id(frame.frame_index, item.index.max(i));
                }
                if let Some((_, parsed)) = parse_ocr_id(&item.ocr_id) {
                    item.index = parsed;
                }
            }
            frame.ocr.sort_by_key(|o| o.index);
        }
        let mut seen = HashSet::new();
        self.frames.retain(|f| seen.insert(f.frame_index));
        self.frames.sort_by_key(|f| f.frame_index);
        reindexed
    }

    fn frame(&self, index: usize) -> Option<&ObserverFrame> {
        self.frames.iter().find(|f| f.frame_index == index)
    }

    fn tail_to(&self, frame: usize, ocr_index: usize) -> String {
        self.frame(frame)
            .and_then(|f| f.ocr.iter().find(|o| o.index == ocr_index))
            .map(|o| o.bubble_tail_to.trim().to_string())
            .unwrap_or_default()
    }

    fn text_class(&self, frame: usize, ocr_index: usize) -> String {
        self.frame(frame)
            .and_then(|f| f.ocr.iter().find(|o| o.index == ocr_index))
            .map(|o| o.text_class.trim().to_lowercase())
            .unwrap_or_default()
    }
}

// ═══════════════════════════ Call 2: Story Director ═══════════════════════════

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct DirectorDialogue {
    ocr_id: String,
    #[serde(default)]
    ocr_index: Option<usize>,
    #[serde(rename = "type")]
    kind: String,
    speaker_id: String,
    listener_id: String,
    #[serde(default)]
    speaker_ref: String,
    #[serde(default)]
    listener_ref: String,
    /// bubble_tail | explicit_name | vocative_cross | carry | context | none
    speaker_evidence: String,
    speaker_handle: String,
    /// in_frame | partial | offscreen | unknown
    speaker_presence: String,
    confidence: f32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct DirectorCharacter {
    entity_id: String,
    display_name: String,
    #[serde(default)]
    ref_id: String,
    /// full | partial | offscreen | mentioned
    presence: String,
    role_in_frame: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct NarrativePlan {
    mode: String,
    focus: String,
    tempo: String,
    emotion: String,
    continuity: String,
    /// Director tự khai frame có thông tin mới — chỉ là tín hiệu; resolver tính lại.
    has_new_information: bool,
    must_include: Vec<String>,
    must_avoid: Vec<String>,
    /// Bắt buộc khi mode NONE/DIALOGUE_ONLY (SPEC §16).
    silence_reason: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct DirectorFrame {
    frame_id: String,
    #[serde(default)]
    frame_index: Option<usize>,
    scene_id: String,
    event_id: String,
    frame_role: String,
    core_message: String,
    new_information: Vec<String>,
    intent: String,
    intent_evidence: Vec<String>,
    characters: Vec<DirectorCharacter>,
    dialogues: Vec<DirectorDialogue>,
    narrative_plan: NarrativePlan,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct CharacterUpdate {
    entity_id: String,
    appearance_state: String,
    location: String,
    status: String,
}

#[derive(Debug, Clone, Default)]
struct StateUpdate {
    active_scene_id: String,
    active_event_id: String,
    narrative_progress: String,
    character_updates: Vec<CharacterUpdate>,
    events_opened: Vec<EventTrace>,
    events_resolved: Vec<String>,
    alias_additions: Vec<AliasAddition>,
}

#[derive(Debug, Clone, Default)]
struct DirectorPlan {
    frames: Vec<DirectorFrame>,
    state_update: StateUpdate,
}

/// Báo cáo parse Call 2: frame lỗi/không parse được phải thấy được (SPEC §18/RCA-21).
#[derive(Debug, Clone, Default)]
struct DirectorParseReport {
    raw_chars: usize,
    frames_in_raw: usize,
    frames_parsed: usize,
    parse_failed: bool,
    errors: Vec<String>,
    /// Số `}` bị thiếu ở ranh giới frame đã chèn lại (JSON vẫn hỏng nhưng đủ dữ liệu).
    repaired_object_closes: usize,
    /// Số `]` đóng mảng con (characters/dialogues) bị thiếu, đã chèn lại.
    repaired_array_closes: usize,
}

/// Key chỉ xuất hiện ở cấp frame — không bao giờ mở đầu phần tử của
/// characters/dialogues. Dùng để nhận ra mảng con đã bị model bỏ `]`.
/// Chỉ hai mảng con này của frame mới bị model bỏ `]` (ca thật) — giới hạn để
/// không nhầm với mảng khác có cùng key phần tử (vd state_update.events_opened`.
const FRAME_CHILD_ARRAYS: &[&str] = &["characters", "dialogues"];

const FRAME_LEVEL_KEYS: &[&str] = &[
    "frame_id",
    "frame_index",
    "scene_id",
    "event_id",
    "frame_role",
    "core_message",
    "new_information",
    "intent",
    "intent_evidence",
    "characters",
    "dialogues",
    "narrative_plan",
    "state_update",
];

/// Đọc token chuỗi tại `i` (bỏ qua khoảng trắng đầu) và trả `(nội dung, vị trí
/// sau dấu nháy đóng)` nếu chuỗi đó được theo sau bởi `:` (tức là một key).
fn peek_key_token(chars: &[char], mut i: usize) -> Option<(String, usize)> {
    let n = chars.len();
    while i < n && chars[i].is_whitespace() {
        i += 1;
    }
    if i >= n || chars[i] != '"' {
        return None;
    }
    let start = i + 1;
    let mut j = start;
    while j < n && chars[j] != '"' {
        j += 1;
    }
    if j >= n {
        return None;
    }
    let key: String = chars[start..j].iter().collect();
    let mut k = j + 1;
    while k < n && chars[k].is_whitespace() {
        k += 1;
    }
    if k < n && chars[k] == ':' {
        Some((key, j + 1))
    } else {
        None
    }
}

/// Sửa lỗi cấu trúc lặp lại của Director mà **không** đổi nội dung:
/// 1. thiếu `}` cuối một frame (object đã có `frame_id` rồi gặp `{` mở frame kế);
/// 2. thiếu `]` đóng characters/dialogues trước key cấp frame (thường kèm một `{` thừa).
/// Trả về text đã sửa + số chỗ đã chèn, để trace ghi nhận (DEGRADED, không im lặng).
fn repair_director_json(raw: &str) -> (String, usize, usize) {
    let chars: Vec<char> = raw.chars().collect();
    let n = chars.len();
    let mut out = String::with_capacity(raw.len());
    let mut stack: Vec<char> = Vec::new();
    // Key đã mở container tương ứng (để biết `[` này là `frames` hay mảng con).
    let mut owners: Vec<Option<String>> = Vec::new();
    let mut pending_key: Option<String> = None;
    let mut has_frame_id: Vec<bool> = Vec::new();
    let mut in_string = false;
    let mut escape = false;
    let mut object_closes = 0usize;
    let mut array_closes = 0usize;
    // Số `{` thừa đã bỏ: phải bỏ theo đúng số `}` thừa tương ứng phía sau.
    let mut pending_extra_closes = 0usize;
    let mut i = 0usize;

    while i < n {
        let ch = chars[i];
        if in_string {
            out.push(ch);
            if escape {
                escape = false;
            } else if ch == '\\' {
                escape = true;
            } else if ch == '"' {
                in_string = false;
            }
            i += 1;
            continue;
        }
        let prev_sig = out.trim_end().chars().last();
        match ch {
            '"' => {
                // Ở vị trí phần tử mảng mà token là `"key":` → mảng con thiếu `]`.
                if stack.last() == Some(&'[') {
                    if let Some((key, _)) = peek_key_token(&chars, i) {
                        if FRAME_LEVEL_KEYS.contains(&key.as_str())
                            && owners
                                .last()
                                .and_then(|o| o.as_deref())
                                .is_some_and(|o| FRAME_CHILD_ARRAYS.contains(&o))
                        {
                            while stack.last() == Some(&'[') {
                                push_close_array(&mut out);
                                stack.pop();
                                owners.pop();
                                array_closes += 1;
                            }
                        }
                    }
                }
                if let Some((key, _)) = peek_key_token(&chars, i) {
                    pending_key = Some(key);
                }
                let is_key_pos = matches!(prev_sig, Some('{') | Some(','));
                let is_frame_id = i + "frame_id".len() + 1 < n
                    && chars[i + 1..i + 1 + "frame_id".len()]
                        .iter()
                        .copied()
                        .eq("frame_id".chars())
                    && chars[i + 1 + "frame_id".len()] == '"';
                if is_frame_id
                    && is_key_pos
                    && stack.last() == Some(&'{')
                    && has_frame_id.last().copied().unwrap_or(false)
                {
                    push_close_object(&mut out);
                    stack.pop();
                    has_frame_id.pop();
                    object_closes += 1;
                }
                if is_frame_id {
                    if let Some(flag) = has_frame_id.last_mut() {
                        *flag = true;
                    }
                }
                in_string = true;
                out.push(ch);
            }
            '{' => {
                let at_element = stack.last() == Some(&'[');
                let at_key = stack.last() == Some(&'{')
                    && matches!(prev_sig, Some('{') | Some(','));
                let peek = peek_key_token(&chars, i + 1).map(|(k, _)| k);
                // `},{"narrative_plan":...` trong dialogues: `{` thừa + mảng thiếu `]`.
                if at_element
                    && owners
                        .last()
                        .and_then(|o| o.as_deref())
                        .is_some_and(|o| FRAME_CHILD_ARRAYS.contains(&o))
                    && peek.as_deref().is_some_and(|k| FRAME_LEVEL_KEYS.contains(&k))
                {
                    while stack.last() == Some(&'[') {
                        push_close_array(&mut out);
                        stack.pop();
                        owners.pop();
                        array_closes += 1;
                    }
                    pending_extra_closes += 1;
                    i += 1; // bỏ `{` thừa
                    continue;
                }
                // Frame trước thiếu `}`: `...1,{"frame_id":"F…` cùng cấp mảng frames.
                if at_key
                    && has_frame_id.last().copied().unwrap_or(false)
                    && stack.len() >= 2
                    && stack[stack.len() - 2] == '['
                {
                    push_close_object(&mut out);
                    stack.pop();
                    has_frame_id.pop();
                    object_closes += 1;
                } else if at_key && peek.is_some() {
                    pending_extra_closes += 1;
                    i += 1; // stray `{` trước key trong object
                    continue;
                }
                stack.push('{');
                owners.push(pending_key.take());
                has_frame_id.push(false);
                out.push(ch);
            }
            '[' => {
                stack.push('[');
                owners.push(pending_key.take());
                out.push(ch);
            }
            '}' | ']' => {
                let opening = if ch == '}' { '{' } else { '[' };
                if stack.last() == Some(&opening) {
                    stack.pop();
                    owners.pop();
                    if ch == '}' {
                        has_frame_id.pop();
                    }
                    out.push(ch);
                } else if ch == '}' && pending_extra_closes > 0 {
                    // `}` của `{` thừa đã bỏ → bỏ theo.
                    pending_extra_closes -= 1;
                } else {
                    out.push(ch);
                }
            }
            _ => out.push(ch),
        }
        i += 1;
    }
    (out, object_closes, array_closes)
}

/// Chèn `}` ngay trước dấu `,` vừa ghi (nếu có) để không tạo `,}`.
fn push_close_object(out: &mut String) {
    let trimmed = out.trim_end();
    if trimmed.ends_with(',') {
        let cut = trimmed.len() - 1;
        out.truncate(cut);
        out.push('}');
        out.push(',');
    } else {
        out.push('}');
    }
}

/// Đóng mảng con ngay trước dấu `,` vừa ghi (nếu có) để không tạo `,]`.
fn push_close_array(out: &mut String) {
    let trimmed = out.trim_end();
    if trimmed.ends_with(',') {
        let cut = trimmed.len() - 1;
        out.truncate(cut);
        out.push(']');
        out.push(',');
    } else {
        out.push(']');
    }
}

impl DirectorPlan {
    /// Parse kèm báo cáo — không dùng `unwrap_or_default` để che lỗi dữ liệu.
    fn parse_report(raw: &str) -> (Self, DirectorParseReport) {
        let mut report = DirectorParseReport {
            raw_chars: raw.chars().count(),
            ..Default::default()
        };
        let (fixed, object_closes, array_closes) = repair_director_json(raw);
        report.repaired_object_closes = object_closes;
        report.repaired_array_closes = array_closes;
        let source = if object_closes + array_closes > 0 { fixed.as_str() } else { raw };
        let full = parse_json_object(source);
        let scan = scan_frame_objects(source);
        let mut plan = if let Some(v) = &full {
            Self::from_value_report(v, &mut report)
        } else {
            Self::default()
        };
        if scan.occurrences > 0 {
            report.frames_in_raw = scan.occurrences;
            let mut frames = Vec::new();
            let mut errors = Vec::new();
            for (pos, mut item) in scan.objects.into_iter().enumerate() {
                normalize_frame_value(&mut item);
                match serde_json::from_value::<DirectorFrame>(item) {
                    Ok(frame) => frames.push(frame),
                    Err(err) => errors.push(format!("frame #{pos}: {err}")),
                }
            }
            if !frames.is_empty() {
                plan.frames = frames;
            }
            plan.frames.sort_by_key(|f| f.frame_index);
            report.frames_parsed = plan.frames.len();
            report.errors.extend(errors);
            report.errors.extend(scan.malformed);
            return (plan, report);
        }
        if full.is_none() {
            report.parse_failed = true;
        }
        (plan, report)
    }

    fn from_value_report(v: &Value, report: &mut DirectorParseReport) -> Self {
        let mut plan = Self::default();
        if let Some(arr) = v.get("frames").and_then(|x| x.as_array()) {
            report.frames_in_raw = arr.len();
            for (pos, item) in arr.iter().enumerate() {
                let mut item = item.clone();
                normalize_frame_value(&mut item);
                match serde_json::from_value::<DirectorFrame>(item) {
                    Ok(frame) => {
                        report.frames_parsed += 1;
                        plan.frames.push(frame);
                    }
                    Err(err) => report.errors.push(format!("frame #{pos}: {err}")),
                }
            }
        }
        if let Some(su) = v.get("state_update") {
            plan.state_update.active_scene_id = su
                .get("active_scene_id")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            plan.state_update.active_event_id = su
                .get("active_event_id")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            plan.state_update.narrative_progress = su
                .get("narrative_progress")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            plan.state_update.character_updates =
                serde_json::from_value(su.get("character_updates").cloned().unwrap_or(Value::Null))
                    .unwrap_or_default();
            plan.state_update.alias_additions =
                serde_json::from_value(su.get("alias_additions").cloned().unwrap_or(Value::Null))
                    .unwrap_or_default();
            if let Some(events) = su.get("events_opened").and_then(|x| x.as_array()) {
                for event in events {
                    if let Some(id) = event.as_str() {
                        if !id.trim().is_empty() {
                            plan.state_update.events_opened.push(EventTrace {
                                event_id: id.trim().to_string(),
                                status: "open".to_string(),
                                ..Default::default()
                            });
                        }
                        continue;
                    }
                    if let Ok(mut trace) = serde_json::from_value::<EventTrace>(event.clone()) {
                        if trace.status.trim().is_empty() {
                            trace.status = "open".to_string();
                        }
                        plan.state_update.events_opened.push(trace);
                    }
                }
            }
            if let Some(events) = su.get("events_resolved").and_then(|x| x.as_array()) {
                for event in events {
                    if let Some(id) = event.as_str() {
                        if !id.trim().is_empty() {
                            plan.state_update
                                .events_resolved
                                .push(id.trim().to_string());
                        }
                    } else if let Some(id) = event.get("event_id").and_then(|x| x.as_str()) {
                        plan.state_update
                            .events_resolved
                            .push(id.trim().to_string());
                    }
                }
            }
        }
        plan
    }
}

/// Model hay trả `null` cho field chuỗi (vd `ref_id`), trong khi `#[serde(default)]`
/// chỉ áp dụng khi field THIẾU. `null` không mang dữ liệu → đổi về "" để frame
/// vẫn parse đủ nội dung, không phải dựng emergency từ evidence.
fn null_strings_to_empty(obj: &mut serde_json::Map<String, Value>, keys: &[&str]) {
    for key in keys {
        if obj.get(*key).is_some_and(Value::is_null) {
            obj.insert((*key).to_string(), Value::String(String::new()));
        }
    }
}

/// Model trả mảng chuỗi cho field đáng lẽ là chuỗi (`core_message: ["..."]`).
/// Nối lại thay vì để cả frame bị loại vì sai kiểu.
fn array_strings_to_string(v: &mut Value) {
    if let Some(arr) = v.as_array() {
        let joined = arr
            .iter()
            .filter_map(|x| x.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        *v = Value::String(joined);
    }
}

/// Model hay trả field sai kiểu (chuỗi thay vì mảng, tên thay vì object, `null`
/// thay vì chuỗi rỗng). Chuẩn hoá ở mức Value trước khi deserialize để không mất
/// cả frame.
fn normalize_frame_value(item: &mut Value) {
    if let Some(obj) = item.as_object_mut() {
        null_strings_to_empty(
            obj,
            &["frame_id", "scene_id", "event_id", "frame_role", "core_message", "intent"],
        );
        for key in [
            "frame_id",
            "scene_id",
            "event_id",
            "frame_role",
            "core_message",
            "intent",
        ] {
            if let Some(v) = obj.get_mut(key) {
                array_strings_to_string(v);
            }
        }
        for key in [
            "intent_evidence",
            "new_information",
            "must_include",
            "must_avoid",
        ] {
            if let Some(v) = obj.get_mut(key) {
                if let Some(s) = v.as_str() {
                    *v = json!([s]);
                }
            }
        }
        if let Some(np) = obj
            .get_mut("narrative_plan")
            .and_then(|x| x.as_object_mut())
        {
            null_strings_to_empty(np, &["mode", "focus", "tempo", "emotion", "continuity"]);
            for key in ["mode", "focus", "tempo", "emotion", "continuity"] {
                if let Some(v) = np.get_mut(key) {
                    array_strings_to_string(v);
                }
            }
            for key in ["must_include", "must_avoid"] {
                if let Some(v) = np.get_mut(key) {
                    if let Some(s) = v.as_str() {
                        *v = json!([s]);
                    }
                }
            }
            if let Some(v) = np.get_mut("has_new_information") {
                if let Some(s) = v.as_str() {
                    let flag = matches!(
                        s.trim().to_lowercase().as_str(),
                        "true" | "yes" | "1" | "có" | "co"
                    );
                    *v = json!(flag);
                }
            }
            if let Some(v) = np.get_mut("silence_reason") {
                if v.is_null() {
                    // null → rỗng (serde Option nhận null, chỉ chuẩn hoá cho chắc)
                } else if let Some(s) = v.as_str() {
                    if s.trim().is_empty() {
                        *v = Value::Null;
                    }
                }
            }
        }
        if let Some(chars) = obj.get_mut("characters").and_then(|x| x.as_array_mut()) {
            for c in chars.iter_mut() {
                if let Some(name) = c.as_str() {
                    *c = json!({"display_name": name});
                }
                if let Some(o) = c.as_object_mut() {
                    null_strings_to_empty(
                        o,
                        &["entity_id", "display_name", "ref_id", "presence", "role_in_frame"],
                    );
                }
            }
        }
        if let Some(dialogues) = obj.get_mut("dialogues").and_then(|x| x.as_array_mut()) {
            for d in dialogues.iter_mut() {
                if let Some(id) = d.as_str() {
                    *d = json!({"ocr_id": id});
                }
                if let Some(o) = d.as_object_mut() {
                    null_strings_to_empty(
                        o,
                        &[
                            "ocr_id",
                            "type",
                            "speaker_id",
                            "listener_id",
                            "speaker_ref",
                            "listener_ref",
                            "speaker_handle",
                            "speaker_presence",
                            "speaker_evidence",
                        ],
                    );
                    for key in ["ocr_index", "confidence"] {
                        if let Some(s) = o.get(key).and_then(|x| x.as_str()) {
                            if let Ok(parsed) = s.parse::<f64>() {
                                o.insert(key.to_string(), json!(parsed));
                            }
                        }
                    }
                    if o.get("confidence").is_some_and(Value::is_null) {
                        o.insert("confidence".to_string(), json!(0.0));
                    }
                }
            }
        }
    }
}

/// Frame role canonical; thiếu thì suy từ evidence + observer.
fn infer_frame_role(
    ev: &FrameEvidence,
    obs: &ObserverBatch,
    frame: usize,
    has_dialogue: bool,
) -> String {
    let cue = obs
        .frame(frame)
        .map(|f| f.scene_cue.trim().to_lowercase())
        .unwrap_or_default();
    if has_dialogue {
        return "DIALOGUE".to_string();
    }
    if cue == "scene_break" {
        return "TRANSITION".to_string();
    }
    if ev.visual_event.trim().is_empty() && ev.ocr_typed.iter().all(|o| !o.is_must_include()) {
        return "SILENT".to_string();
    }
    "CONTINUATION".to_string()
}

fn is_speech_kind(kind: &str) -> bool {
    matches!(kind, "dialogue" | "inner_thought")
}

fn has_alnum(text: &str) -> bool {
    text.chars().any(|c| c.is_alphanumeric())
}

fn normalize_name_tokens(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect()
}

/// `alias` xuất hiện nguyên văn như một dãy token trong `text`.
fn contains_alias(text: &str, alias: &str) -> bool {
    let hay = normalize_name_tokens(text);
    let needle = normalize_name_tokens(alias);
    if needle.is_empty() || needle.len() > hay.len() {
        return false;
    }
    hay.windows(needle.len()).any(|w| w == needle.as_slice())
}

fn strip_quotes(text: &str) -> String {
    text.replace(['"', '“', '”', '«', '»'], "")
        .trim()
        .to_string()
}

fn clamp01(v: f32) -> f32 {
    if v.is_nan() {
        0.0
    } else {
        v.clamp(0.0, 1.0)
    }
}

/// Toàn bộ luật tất định sau Call 2 (trước Pre-Writer Resolver).
///
/// Không xoá nhân vật chỉ vì chưa có entity_id (SPEC §3.9/§7): danh tính chưa
/// resolve vẫn giữ handle + ref để resolver dựng track. Mọi lỗi trả về dưới
/// dạng `TraceWarning` có reason code, không phải chuỗi rỗng im lặng.
#[allow(clippy::too_many_lines)]
fn normalize_plan(
    plan: &mut DirectorPlan,
    evs: &[FrameEvidence],
    batch: &[usize],
    scene_ids: &[String],
    obs: &mut ObserverBatch,
    reg: &mut EntityRegistry,
) -> Vec<TraceWarning> {
    let mut warnings: Vec<TraceWarning> = Vec::new();
    for idx in obs.anchor(batch) {
        warnings.push(TraceWarning::frame(
            STAGE_OBSERVER,
            RC_OBSERVER_FRAME_REINDEXED,
            idx,
            "frame_index của Observer không thuộc lô, đã gán lại theo vị trí",
        ));
    }

    // (1) Đúng một DirectorFrame cho mỗi frame trong lô.
    let mut by_index: HashMap<usize, DirectorFrame> = HashMap::new();
    for frame in plan.frames.drain(..) {
        let idx = frame
            .frame_index
            .or_else(|| parse_ocr_id(&frame.frame_id).map(|(f, _)| f))
            .or_else(|| frame_number(&frame.frame_id));
        let Some(idx) = idx else {
            warnings.push(TraceWarning::batch(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_FRAME_MALFORMED,
                format!(
                    "frame không có frame_id/frame_index hợp lệ: {}",
                    frame.frame_id
                ),
            ));
            continue;
        };
        if batch.contains(&idx) {
            by_index.entry(idx).or_insert(frame);
        } else {
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_FRAME_MALFORMED,
                idx,
                "frame ngoài lô (bị bỏ)",
            ));
        }
    }
    let mut frames: Vec<DirectorFrame> = Vec::new();
    for (pos, &idx) in batch.iter().enumerate() {
        let ev = &evs[pos];
        let mut frame = by_index.remove(&idx).unwrap_or_else(|| {
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_FRAME_MISSING,
                idx,
                "Director thiếu frame, dựng từ evidence (emergency, không phải SUCCESS)",
            ));
            DirectorFrame::default()
        });
        frame.frame_index = Some(idx);
        if frame.frame_id.trim().is_empty() {
            frame.frame_id = format!("F{idx}");
        }
        if frame.scene_id.trim().is_empty() {
            frame.scene_id = scene_ids.get(pos).cloned().unwrap_or_default();
        }
        if frame.event_id.trim().is_empty() {
            frame.event_id = format!("EV_{}", frame.scene_id);
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_EVENT_ID_DEFAULT,
                idx,
                format!("event_id rỗng, dùng mặc định '{}'", frame.event_id),
            ));
        }
        if frame.core_message.trim().is_empty() {
            frame.core_message = cap_text(&ev.visual_event, 160);
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_CORE_FALLBACK,
                idx,
                "core_message rỗng, lấy visual_event (không phải ngữ nghĩa Director)",
            ));
        }
        frame.core_message = strip_quotes(&frame.core_message);

        // Resolve character sớm: CHỈ nhận entity_id có trong registry hoặc tên
        // khớp CHÍNH XÁC display_name/bí danh. Không fuzzy-match tên vào người khác.
        for character in frame.characters.iter_mut() {
            let raw = character.entity_id.trim().to_string();
            if !raw.is_empty() {
                if reg.is_valid_id(&raw) {
                    if let Some(id) = reg.resolve_or_unknown(&raw) {
                        let display = reg.display_name(&id).to_string();
                        if !display.is_empty() {
                            character.display_name = display;
                        }
                        character.entity_id = id;
                    }
                } else {
                    match resolve_exact_identity(reg, &raw) {
                        ExactIdentity::Unique(id) => character.entity_id = id,
                        ExactIdentity::Ambiguous(count) => warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_AMBIGUOUS_IDENTITY,
                            idx,
                            format!("entity_id '{raw}' khớp {count} entity, không tự gán"),
                        )),
                        ExactIdentity::None => warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_CONFLICTING_IDENTITY,
                            idx,
                            format!("character entity_id '{raw}' không có trong registry, giữ nguyên ref/handle"),
                        )),
                    }
                }
            } else if !character.display_name.trim().is_empty() {
                match resolve_exact_identity(reg, &character.display_name) {
                    ExactIdentity::Unique(id) => {
                        character.entity_id = id;
                    }
                    ExactIdentity::Ambiguous(count) => warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_AMBIGUOUS_IDENTITY,
                        idx,
                        format!(
                            "tên '{}' khớp {count} entity, không tự gán",
                            character.display_name
                        ),
                    )),
                    ExactIdentity::None => {}
                }
            }
        }

        // (2)-(4) Dialogue theo đúng OCR ID, kind lấy từ evidence (bất biến).
        let mut seen: HashMap<usize, DirectorDialogue> = HashMap::new();
        for mut dialogue in frame.dialogues.drain(..) {
            let index = dialogue
                .ocr_index
                .or_else(|| parse_ocr_id(&dialogue.ocr_id).map(|(_, i)| i));
            let Some(index) = index else {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_PARSE,
                    RC_PLANNER_DIALOGUE_DROPPED,
                    idx,
                    format!("bỏ dialogue thiếu ocr_id ({})", dialogue.ocr_id),
                ));
                continue;
            };
            if index >= ev.ocr_typed.len() {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_PARSE,
                    RC_PLANNER_DIALOGUE_DROPPED,
                    idx,
                    format!("bỏ dialogue index {index} ngoài phạm vi OCR"),
                ));
                continue;
            }
            if !is_speech_kind(&ev.ocr_typed[index].kind) {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_PARSE,
                    RC_PLANNER_DIALOGUE_DROPPED,
                    idx,
                    format!(
                        "bỏ dialogue index {index} (kind {} không phải lời nói)",
                        ev.ocr_typed[index].kind
                    ),
                ));
                continue;
            }
            dialogue.ocr_index = Some(index);
            dialogue.ocr_id = ocr_id(idx, index);
            dialogue.kind = ev.ocr_typed[index].kind.clone();
            // Giữ entry giàu bằng chứng hơn khi trùng index.
            match seen.get(&index) {
                Some(existing)
                    if evidence_rank(&existing.speaker_evidence)
                        >= evidence_rank(&dialogue.speaker_evidence) =>
                {
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_PARSE,
                        RC_PLANNER_DIALOGUE_DROPPED,
                        idx,
                        format!("bỏ dialogue trùng index {index} (entry yếu bằng chứng hơn)"),
                    ));
                }
                _ => {
                    if seen.contains_key(&index) {
                        warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_PARSE,
                            RC_PLANNER_DIALOGUE_DROPPED,
                            idx,
                            format!("thay entry dialogue trùng index {index} bằng entry đủ bằng chứng hơn"),
                        ));
                    }
                    seen.insert(index, dialogue);
                }
            }
        }
        // (3) Mọi OCR dialogue/inner_thought phải có entry — thiếu thì thêm và
        // đánh dấu MISSING_SPEAKER_EVIDENCE (không im lặng coi là đã resolve).
        for (index, item) in ev.ocr_typed.iter().enumerate() {
            if !is_speech_kind(&item.kind)
                || !has_alnum(item.preferred_text())
                || seen.contains_key(&index)
            {
                continue;
            }
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_MISSING_SPEAKER_EVIDENCE,
                idx,
                format!("Director thiếu dialogue OCR {index}, thêm entry chưa rõ người nói"),
            ));
            seen.insert(
                index,
                DirectorDialogue {
                    ocr_id: ocr_id(idx, index),
                    ocr_index: Some(index),
                    kind: item.kind.clone(),
                    speaker_evidence: "none".to_string(),
                    ..Default::default()
                },
            );
        }
        let mut dialogues: Vec<DirectorDialogue> = seen.into_values().collect();
        dialogues.sort_by_key(|d| d.ocr_index.unwrap_or(usize::MAX));

        // (6)-(9) Resolve speaker/listener + guard bằng chứng.
        let frame_character_ids: HashSet<String> = frame
            .characters
            .iter()
            .filter_map(|c| reg.resolve_or_unknown(&c.entity_id))
            .collect();
        // ref_id -> entity_id để đối chiếu đuôi bubble.
        let ref_to_entity: HashMap<String, String> = frame
            .characters
            .iter()
            .filter(|c| !c.ref_id.trim().is_empty() && !c.entity_id.is_empty())
            .map(|c| (c.ref_id.trim().to_string(), c.entity_id.clone()))
            .collect();
        for dialogue in dialogues.iter_mut() {
            let index = dialogue.ocr_index.unwrap_or(0);
            let item = &ev.ocr_typed[index];
            dialogue.confidence = clamp01(dialogue.confidence);

            let mut speaker = resolve_entity(reg, &dialogue.speaker_id);
            if speaker.is_none() {
                speaker = resolve_entity(reg, &dialogue.speaker_handle);
            }
            if speaker.is_none() {
                let sid = item.speaker_id.trim();
                if !sid.is_empty() {
                    speaker = resolve_entity(reg, sid);
                }
            }

            let mut evidence = dialogue.speaker_evidence.trim().to_lowercase();
            if !matches!(
                evidence.as_str(),
                "bubble_tail" | "explicit_name" | "vocative_cross" | "carry"
            ) {
                if speaker.is_some() {
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_MISSING_SPEAKER_EVIDENCE,
                        idx,
                        format!(
                            "OCR {index} bằng chứng '{}' không hợp lệ, hạ người nói về chưa rõ (giữ ref/handle)",
                            dialogue.speaker_evidence
                        ),
                    ));
                }
                speaker = None;
                evidence = if evidence.is_empty() || evidence == "none" {
                    "none".to_string()
                } else {
                    "context".to_string()
                };
            }

            // (7) bubble_tail phải khớp observer.
            if evidence == "bubble_tail" {
                let tail = obs.tail_to(idx, index);
                let tail_known = obs.frame(idx).is_some_and(|f| {
                    f.characters.iter().any(|c| c.ref_id == tail) && !tail.is_empty()
                });
                // Nếu tail map được sang entity khác speaker_id thì bằng chứng sai.
                let tail_mismatch = ref_to_entity
                    .get(&tail)
                    .is_some_and(|id| speaker.as_deref().is_some_and(|sp| sp != id));
                if !tail_known || tail_mismatch {
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_INVALID_VISUAL_REF,
                        idx,
                        format!("OCR {index} bubble_tail '{tail}' không khớp observer/người nói, hạ về context"),
                    ));
                    speaker = None;
                    evidence = "context".to_string();
                }
            }

            // (8) Chữ không phải lời nói: observer text_class thắng, không gán speaker.
            let text_class = obs.text_class(idx, index);
            if matches!(
                text_class.as_str(),
                "caption" | "location" | "sfx" | "system" | "irrelevant"
            ) {
                if speaker.is_some() {
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_NON_SPEECH_SPEAKER_DROPPED,
                        idx,
                        format!("OCR {index} là {text_class} nhưng Director gán người nói, đã bỏ"),
                    ));
                }
                speaker = None;
            }

            // (9) presence in_frame nhưng entity không có trong frame.characters.
            let mut presence = dialogue.speaker_presence.trim().to_lowercase();
            if presence.is_empty() {
                presence = "unknown".to_string();
            }
            if presence == "in_frame" {
                if let Some(id) = speaker.as_deref() {
                    if !frame_character_ids.contains(id) {
                        warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_PRESENCE_MISMATCH,
                            idx,
                            format!("OCR {index} nói trong khung nhưng không có trong characters, hạ presence"),
                        ));
                        presence = "unknown".to_string();
                    }
                }
            }

            dialogue.speaker_id = speaker.unwrap_or_default();
            dialogue.speaker_presence = presence;
            dialogue.speaker_evidence = evidence;
            dialogue.listener_id = resolve_entity(reg, &dialogue.listener_id).unwrap_or_default();
        }
        frame.dialogues = dialogues;

        // (11) frame_role canonical; thiếu thì suy.
        let canonical = beats::canonical_role(&frame.frame_role)
            .map(str::to_string)
            .unwrap_or_else(|| {
                let inferred = infer_frame_role(
                    ev,
                    obs,
                    idx,
                    frame.dialogues.iter().any(|d| is_speech_kind(&d.kind)),
                );
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_INVALID_ROLE,
                    idx,
                    format!(
                        "frame_role '{}' không hợp lệ, suy ra {inferred}",
                        frame.frame_role
                    ),
                ));
                inferred
            });
        frame.frame_role = canonical;

        // (11b) SILENT chỉ hợp lệ khi không có thông tin mới quan trọng. Nếu
        // Planner vẫn đánh SILENT/NONE trong khi new_information/must_include có
        // dữ liệu (regression F3: mặt dây chuyền trái tim chỉ thấy trong ảnh),
        // hạ về CONTINUATION + SHORT để Writer buộc kể.
        let has_new_info = !frame.new_information.is_empty()
            || frame.narrative_plan.has_new_information;
        if frame.frame_role == "SILENT"
            && has_new_info
            && !frame.narrative_plan.must_include.is_empty()
        {
            frame.frame_role = "CONTINUATION".to_string();
            frame.narrative_plan.mode = "SHORT".to_string();
            frame.narrative_plan.silence_reason = None;
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_SILENT_WITH_NEW_INFO,
                idx,
                "SILENT nhưng có thông tin mới chưa truyền tải, đổi CONTINUATION/SHORT",
            ));
        }

        // (13) intent chỉ khi có bằng chứng trỏ tới ocr_id tồn tại.
        if !frame.intent_evidence.is_empty() {
            let valid = frame.intent_evidence.iter().all(|id| {
                parse_ocr_id(id).is_some_and(|(f, i)| {
                    f == idx
                        && i < ev.ocr_typed.len()
                        && has_alnum(ev.ocr_typed[i].preferred_text())
                })
            });
            if !valid {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_INTENT_WITHOUT_EVIDENCE,
                    idx,
                    "intent thiếu bằng chứng OCR hợp lệ, đã xoá",
                ));
                frame.intent.clear();
                frame.intent_evidence.clear();
            }
        } else {
            frame.intent.clear();
        }
        frame.intent = strip_quotes(&frame.intent);

        frames.push(frame);
    }
    plan.frames = frames;

    // (10) Port luật gọi tên chéo (F0/F19 cũ) trên registry.
    warnings.extend(resolve_vocative_identities(plan, evs, batch, obs, reg));

    // (12) alias_additions chỉ nhận khi có bằng chứng nguyên văn.
    let mut additions = std::mem::take(&mut plan.state_update.alias_additions);
    warnings.extend(apply_alias_additions(&mut additions, evs, batch, reg));
    plan.state_update.alias_additions = additions;

    // Dọn id không tồn tại trong dialogue/character sau resolve — nhưng KHÔNG
    // xoá handle/ref và KHÔNG retain theo entity (SPEC §3.9, §10).
    for frame in plan.frames.iter_mut() {
        let idx = frame.frame_index.unwrap_or(0);
        // Người nói đã xác nhận nhưng Director không liệt kê trong characters:
        // bổ sung để Writer/rolling state thấy đúng người có mặt.
        let mut speakers_to_add: Vec<DirectorCharacter> = Vec::new();
        for dialogue in &frame.dialogues {
            if dialogue.speaker_id.is_empty() {
                continue;
            }
            if frame
                .characters
                .iter()
                .any(|c| c.entity_id == dialogue.speaker_id)
                || speakers_to_add
                    .iter()
                    .any(|c| c.entity_id == dialogue.speaker_id)
            {
                continue;
            }
            let display = reg.display_name(&dialogue.speaker_id).to_string();
            if display.is_empty() {
                continue;
            }
            speakers_to_add.push(DirectorCharacter {
                entity_id: dialogue.speaker_id.clone(),
                display_name: display,
                presence: match dialogue.speaker_presence.as_str() {
                    "in_frame" | "partial" | "offscreen" => dialogue.speaker_presence.clone(),
                    _ => "unknown".to_string(),
                },
                role_in_frame: "nói".to_string(),
                ..Default::default()
            });
        }
        frame.characters.extend(speakers_to_add);

        for dialogue in frame.dialogues.iter_mut() {
            // Người nói đã có mặt trong characters (vừa bổ sung) thì presence
            // không còn "unknown" — câu thoại trong khung phải có người nói.
            if !dialogue.speaker_id.is_empty()
                && dialogue.speaker_presence == "unknown"
                && frame
                    .characters
                    .iter()
                    .any(|c| c.entity_id == dialogue.speaker_id)
            {
                dialogue.speaker_presence = "in_frame".to_string();
            }
            if !dialogue.speaker_id.is_empty() && !reg.is_valid_id(&dialogue.speaker_id) {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_CONFLICTING_IDENTITY,
                    idx,
                    format!(
                        "speaker_id '{}' không có trong registry, giữ ref/handle",
                        dialogue.speaker_id
                    ),
                ));
                dialogue.speaker_id.clear();
            }
            // Bất biến cuối: không có người nói nếu thiếu bằng chứng hợp lệ.
            if !dialogue.speaker_id.is_empty()
                && !matches!(
                    dialogue.speaker_evidence.as_str(),
                    "bubble_tail" | "explicit_name" | "vocative_cross" | "carry"
                )
            {
                dialogue.speaker_id.clear();
            }
            if !dialogue.listener_id.is_empty() && !reg.is_valid_id(&dialogue.listener_id) {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_CONFLICTING_IDENTITY,
                    idx,
                    format!(
                        "listener_id '{}' không có trong registry, đã bỏ",
                        dialogue.listener_id
                    ),
                ));
                dialogue.listener_id.clear();
            }
            if dialogue.speaker_id.is_empty() && dialogue.speaker_presence == "in_frame" {
                dialogue.speaker_presence = "unknown".to_string();
            }
        }
        for character in frame.characters.iter_mut() {
            // Chỉ nhận id hợp lệ hoặc tên khớp chính xác; KHÔNG fuzzy-match.
            // display_name/bí danh chưa có trong registry được giữ làm handle.
            let resolved = if character.entity_id.trim().is_empty() {
                None
            } else {
                resolve_identity_field(reg, &character.entity_id)
            }
            .or_else(|| {
                if character.display_name.trim().is_empty() {
                    None
                } else {
                    resolve_exact_identity_opt(reg, &character.display_name)
                }
            });
            if let Some(id) = resolved {
                let display = reg.display_name(&id);
                if !display.is_empty() {
                    character.display_name = display.to_string();
                }
                character.entity_id = id;
            } else {
                character.entity_id.clear();
            }
        }
    }

    warnings
}

/// Kết quả khớp tên CHÍNH XÁC (display_name/bí danh), không fuzzy.
enum ExactIdentity {
    Unique(String),
    Ambiguous(usize),
    None,
}

fn resolve_exact_identity_opt(reg: &EntityRegistry, raw: &str) -> Option<String> {
    match resolve_exact_identity(reg, raw) {
        ExactIdentity::Unique(id) => Some(id),
        _ => None,
    }
}

/// Chỉ nhận khi `raw` bằng đúng một display_name/bí danh. Không match tên nằm
/// trong câu dài, không merge hai người chỉ vì trùng một phần tên (SPEC §9.4).
fn resolve_exact_identity(reg: &EntityRegistry, raw: &str) -> ExactIdentity {
    let key = name_key(raw);
    if key.is_empty() {
        return ExactIdentity::None;
    }
    let mut found: Vec<String> = Vec::new();
    for rec in reg.records() {
        let matches = std::iter::once(&rec.display_name)
            .chain(rec.aliases.iter())
            .any(|name| name_key(name) == key);
        if matches {
            if let Some(id) = reg.resolve_or_unknown(&rec.entity_id) {
                push_unique(&mut found, id);
            }
        }
    }
    match found.len() {
        0 => ExactIdentity::None,
        1 => ExactIdentity::Unique(found.remove(0)),
        n => ExactIdentity::Ambiguous(n),
    }
}

fn evidence_rank(evidence: &str) -> u8 {
    match evidence.trim().to_lowercase().as_str() {
        "bubble_tail" => 4,
        "explicit_name" => 3,
        "vocative_cross" => 2,
        "carry" => 1,
        _ => 0,
    }
}

fn resolve_entity(reg: &EntityRegistry, raw: &str) -> Option<String> {
    resolve_identity_field(reg, raw)
}

/// Danh tính chỉ đến từ: entity id hợp lệ (kể cả id cũ có redirect) hoặc tên khớp
/// CHÍNH XÁC display_name/bí danh. Không fuzzy-match tên vào người khác (SPEC §9.4).
fn resolve_identity_field(reg: &EntityRegistry, raw: &str) -> Option<String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return None;
    }
    if reg.is_valid_id(raw) {
        return reg.resolve_or_unknown(raw).filter(|id| reg.is_valid_id(id));
    }
    match resolve_exact_identity(reg, raw) {
        ExactIdentity::Unique(id) => Some(id),
        _ => None,
    }
}

/// Port luật cũ của `infer_identities`:
/// (A) frame 2 người + đã biết người nói → tên bị gọi trong thoại thuộc người còn lại;
/// (B) đúng 2 câu thoại gọi tên nhau → gán chéo.
fn resolve_vocative_identities(
    plan: &mut DirectorPlan,
    evs: &[FrameEvidence],
    batch: &[usize],
    obs: &ObserverBatch,
    reg: &EntityRegistry,
) -> Vec<TraceWarning> {
    let mut warnings: Vec<TraceWarning> = Vec::new();
    for (pos, frame) in plan.frames.iter_mut().enumerate() {
        let Some(frame_index) = frame.frame_index else {
            continue;
        };
        let ev = &evs[pos];
        let _ = &batch[pos];

        // Bảng ref -> entity, ưu tiên characters Director đã resolve.
        let mut refs: Vec<String> = Vec::new();
        let mut ref_entity: HashMap<String, String> = HashMap::new();
        for character in &frame.characters {
            let r = if character.ref_id.trim().is_empty() {
                format!("@{}", character.entity_id)
            } else {
                character.ref_id.trim().to_string()
            };
            if !refs.contains(&r) {
                refs.push(r.clone());
            }
            if !character.entity_id.is_empty() {
                ref_entity.insert(r, character.entity_id.clone());
            }
        }
        if refs.len() < 2 {
            if let Some(of) = obs.frame(frame_index) {
                for c in &of.characters {
                    if !c.ref_id.trim().is_empty() && !refs.contains(&c.ref_id) {
                        refs.push(c.ref_id.trim().to_string());
                    }
                }
            }
        }
        if refs.len() != 2 {
            continue;
        }

        // Hai người, một người đã biết, người kia chưa: tên bị gọi thuộc người kia.
        let unknown_ref = refs.iter().find(|r| !ref_entity.contains_key(*r)).cloned();
        if let Some(unknown_ref) = unknown_ref {
            let known_ids: Vec<String> = ref_entity.values().cloned().collect();
            let mut assigned: Option<String> = None;
            let mut ambiguous = false;
            for dialogue in &frame.dialogues {
                if !is_speech_kind(&dialogue.kind) {
                    continue;
                }
                let Some(index) = dialogue.ocr_index else {
                    continue;
                };
                let Some(speaker) =
                    (!dialogue.speaker_id.is_empty()).then(|| dialogue.speaker_id.clone())
                else {
                    continue;
                };
                if !known_ids.iter().any(|id| id == &speaker) {
                    continue;
                }
                let text = ev
                    .ocr_typed
                    .get(index)
                    .map(OcrItem::preferred_text)
                    .unwrap_or("");
                let mentions: Vec<String> = reg
                    .resolve_token_in(text)
                    .into_iter()
                    .filter(|r| r.entity_id != speaker)
                    .filter(|r| !known_ids.iter().any(|id| id == &r.entity_id))
                    .map(|r| r.entity_id.clone())
                    .collect();
                let mut uniq: Vec<String> = Vec::new();
                for id in mentions {
                    if !uniq.contains(&id) {
                        uniq.push(id);
                    }
                }
                if uniq.len() == 1 {
                    assigned = Some(uniq.remove(0));
                } else if uniq.len() > 1 {
                    ambiguous = true;
                }
            }
            if ambiguous {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_AMBIGUOUS_IDENTITY,
                    frame_index,
                    "gọi tên chéo không rõ (nhiều tên), giữ chưa rõ",
                ));
            } else if let Some(entity_id) = assigned {
                let display = reg.display_name(&entity_id).to_string();
                if !display.is_empty() {
                    if let Some(character) = frame.characters.iter_mut().find(|c| {
                        c.ref_id == unknown_ref || format!("@{}", c.entity_id) == unknown_ref
                    }) {
                        character.entity_id = entity_id.clone();
                        character.display_name = display.clone();
                        ref_entity.insert(unknown_ref.clone(), entity_id.clone());
                        warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_AMBIGUOUS_IDENTITY,
                            frame_index,
                            format!(
                                "gán {display} cho ref {unknown_ref} từ tên bị gọi trong thoại (suy luận, chưa phải danh tính xác nhận)"
                            ),
                        ));
                    }
                }
            }
        }

        // Đúng 2 câu thoại, cả hai chưa rõ người nói, gọi tên nhau -> gán chéo.
        let speech_positions: Vec<usize> = frame
            .dialogues
            .iter()
            .enumerate()
            .filter(|(_, d)| is_speech_kind(&d.kind) && d.ocr_index.is_some())
            .map(|(i, _)| i)
            .collect();
        if speech_positions.len() == 2 {
            let (i0, i1) = (speech_positions[0], speech_positions[1]);
            // Handle (vai chung) không chặn luật gán chéo: handle chỉ để phân biệt
            // lượt thoại, còn danh tính vẫn lấy từ tên bị gọi.
            let both_unknown = frame.dialogues[i0].speaker_id.is_empty()
                && frame.dialogues[i1].speaker_id.is_empty();
            if both_unknown {
                let text = |i: usize| -> String {
                    frame.dialogues[i]
                        .ocr_index
                        .and_then(|idx| ev.ocr_typed.get(idx))
                        .map(|o| o.preferred_text().to_string())
                        .unwrap_or_default()
                };
                let mentions = |t: &str| -> Vec<String> {
                    let mut out: Vec<String> = Vec::new();
                    for rec in reg.resolve_token_in(t) {
                        if !out.contains(&rec.entity_id) {
                            out.push(rec.entity_id.clone());
                        }
                    }
                    out
                };
                let m0 = mentions(&text(i0));
                let m1 = mentions(&text(i1));
                if m0.len() == 1 && m1.len() == 1 && m0[0] != m1[0] {
                    let (n0, n1) = (m1[0].clone(), m0[0].clone());
                    let d0 = &mut frame.dialogues[i0];
                    d0.speaker_id = n0.clone();
                    d0.speaker_evidence = "vocative_cross".to_string();
                    d0.confidence = d0.confidence.max(0.85);
                    let d1 = &mut frame.dialogues[i1];
                    d1.speaker_id = n1.clone();
                    d1.speaker_evidence = "vocative_cross".to_string();
                    d1.confidence = d1.confidence.max(0.85);
                    // Bổ sung character nếu thiếu.
                    for id in [n0, n1] {
                        let display = reg.display_name(&id).to_string();
                        if !display.is_empty()
                            && !frame.characters.iter().any(|c| c.entity_id == id)
                        {
                            frame.characters.push(DirectorCharacter {
                                entity_id: id,
                                display_name: display,
                                presence: "in_frame".to_string(),
                                ..Default::default()
                            });
                        }
                    }
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_AMBIGUOUS_IDENTITY,
                        frame_index,
                        "gán chéo người nói theo tên bị gọi (vocative_cross)",
                    ));
                }
            }
        }

        // KHÔNG gắn người nói chỉ từ speaker_ref: ref không phải bằng chứng
        // danh tính (một ref có thể là nhãn ngoại hình dùng chung). Người nói chỉ
        // đến từ speaker_id + evidence hợp lệ hoặc luật gọi tên chéo ở trên.
    }
    warnings
}

/// Chỉ giữ lại alias có bằng chứng; sửa trực tiếp `additions`.
fn apply_alias_additions(
    additions: &mut Vec<AliasAddition>,
    evs: &[FrameEvidence],
    batch: &[usize],
    reg: &mut EntityRegistry,
) -> Vec<TraceWarning> {
    let mut warnings: Vec<TraceWarning> = Vec::new();
    additions.retain(|addition| {
        let alias = addition.alias.trim();
        let entity = reg.resolve_or_unknown(&addition.entity_id);
        let Some((frame, index)) = parse_ocr_id(&addition.evidence_ocr_id) else {
            warnings.push(TraceWarning::batch(
                STAGE_PLANNER_RESOLVE,
                RC_PLANNER_ALIAS_REJECTED,
                format!(
                    "bỏ alias '{alias}': evidence_ocr_id '{}' không hợp lệ",
                    addition.evidence_ocr_id
                ),
            ));
            return false;
        };
        let Some(pos) = batch.iter().position(|f| *f == frame) else {
            warnings.push(TraceWarning::batch(
                STAGE_PLANNER_RESOLVE,
                RC_PLANNER_ALIAS_REJECTED,
                format!("bỏ alias '{alias}': frame {frame} ngoài lô"),
            ));
            return false;
        };
        let Some(item) = evs[pos].ocr_typed.get(index) else {
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_PLANNER_ALIAS_REJECTED,
                frame,
                format!("bỏ alias '{alias}': OCR {index} không tồn tại"),
            ));
            return false;
        };
        if !contains_alias(item.preferred_text(), alias) {
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_PLANNER_ALIAS_REJECTED,
                frame,
                format!(
                    "bỏ alias '{alias}': không xuất hiện nguyên văn trong {}",
                    addition.evidence_ocr_id
                ),
            ));
            return false;
        }
        match entity {
            Some(id) if reg.add_alias(&id, alias) => {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_PLANNER_ALIAS_ACCEPTED,
                    frame,
                    format!("nhận alias '{alias}' cho {}", reg.display_name(&id)),
                ));
                true
            }
            Some(id) => {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_PLANNER_ALIAS_REJECTED,
                    frame,
                    format!(
                        "bỏ alias '{alias}': registry từ chối cho {}",
                        reg.display_name(&id)
                    ),
                ));
                false
            }
            None => {
                warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_PLANNER_ALIAS_REJECTED,
                    frame,
                    format!("bỏ alias '{alias}': entity_id không tồn tại"),
                ));
                false
            }
        }
    });
    warnings
}

// ═══════════ Resolved plan (SPEC §15) + Pre-Writer Resolver (SPEC §11) ═══════════
//
// Ba tầng ID tách bạch: visual_ref (`F006:v1`) → track_id → entity_id.
// - entity_id chỉ đến từ registry, không bao giờ từ display_name mơ hồ.
// - track_id tồn tại khi chưa biết danh tính (SPEC §7.2); id dạng `handle:<key>`
//   theo đúng quy ước của `RollingStoryState`.
// - visual_ref chỉ có nghĩa trong frame của nó.

#[derive(Debug, Clone, Default, Serialize)]
struct ResolvedCharacter {
    /// `F006:v1` (rỗng khi Director không nêu ref).
    visual_ref: String,
    /// Mọi visual ref của cùng track trong frame (SPEC §8 `visual_refs`).
    visual_refs: Vec<String>,
    /// Bền vững xuyên frame: entity id khi đã resolve, ngược lại `handle:<name_key>`.
    track_id: String,
    entity_id: String,
    display_name: String,
    handle: String,
    /// confirmed | probable | unresolved | conflicting
    identity_status: String,
    identity_confidence: f32,
    /// in_frame | partial | offscreen | mentioned | unknown
    presence: String,
    role_in_frame: String,
    reason_codes: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize)]
struct ResolvedDialogue {
    ocr_id: String,
    ocr_index: usize,
    /// speech | inner_thought | offscreen_speech (SPEC §19.2)
    dialogue_type: String,
    speaker_visual_ref: String,
    speaker_track_id: String,
    speaker_entity_id: String,
    speaker_name: String,
    speaker_handle: String,
    /// Confidence model gán cho việc AI NÓI là ai (không phải xác suất hiệu chỉnh).
    #[serde(rename = "attribution_confidence")]
    speaker_attribution_confidence: f32,
    identity_confidence: f32,
    /// in_frame | partial | offscreen | unknown
    speaker_presence: String,
    /// bubble_tail | explicit_name | vocative_cross | carry | context | none
    evidence: String,
    listener_visual_ref: String,
    listener_track_id: String,
    listener_entity_id: String,
    listener_handle: String,
    /// Nhãn người nghe để đọc/kiểm nhanh (display name khi có entity, ngược lại handle).
    listener: String,
    /// confirmed | probable | track_resolved | unresolved | conflicting
    resolution_status: String,
    evidence_refs: Vec<String>,
    reason_codes: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize)]
struct ResolvedNarrativePlan {
    mode: String,
    focus: String,
    tempo: String,
    emotion: String,
    continuity: String,
    has_new_information: bool,
    must_include: Vec<String>,
    must_avoid: Vec<String>,
    silence_reason: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize)]
struct ResolvedFrame {
    frame_id: String,
    frame_index: usize,
    scene_id: String,
    event_id: String,
    frame_role: String,
    characters: Vec<ResolvedCharacter>,
    dialogues: Vec<ResolvedDialogue>,
    core_message: String,
    new_information: Vec<String>,
    /// Ý định chỉ khi có bằng chứng OCR (đã gate trong normalize_plan).
    intent: String,
    intent_evidence: Vec<String>,
    /// `ocr:F6:0`, `visual:F6:v1`, `track:ent_…` — có tiền tố loại, không ref mơ hồ.
    evidence_refs: Vec<String>,
    /// Track là chủ thể của core_message (action subject), tất định từ tên trong câu.
    action_subject_tracks: Vec<String>,
    /// Entity được nhắc trong core_message/focus/new_information.
    narrative_refs: Vec<String>,
    narrative_plan: ResolvedNarrativePlan,
    warnings: Vec<TraceWarning>,
}

#[derive(Debug, Clone, Default)]
struct ResolvedPlan {
    frames: Vec<ResolvedFrame>,
    state_update: StateUpdate,
    warnings: Vec<TraceWarning>,
    /// planner_resolve: DEGRADED nếu có reason code, FAILED nếu >50% dialogue mất attribution.
    stage: StageStatus,
}

impl ResolvedPlan {
    fn frame(&self, index: usize) -> Option<&ResolvedFrame> {
        self.frames.iter().find(|f| f.frame_index == index)
    }
}

fn canonical_presence(raw: &str) -> String {
    match raw.trim().to_lowercase().as_str() {
        "full" | "in_frame" | "active" => "in_frame".to_string(),
        "partial" => "partial".to_string(),
        "offscreen" => "offscreen".to_string(),
        "mentioned" | "absent" => "mentioned".to_string(),
        _ => "unknown".to_string(),
    }
}

fn presence_rank(presence: &str) -> u8 {
    match presence {
        "in_frame" => 4,
        "partial" => 3,
        "offscreen" => 2,
        "mentioned" => 1,
        _ => 0,
    }
}

/// Một track = một nhân vật: gộp entry trùng track_id (Director + speaker tự bổ
/// sung), giữ mọi visual ref và presence "mạnh" nhất. Track rỗng không gộp.
fn merge_resolved_characters(characters: Vec<ResolvedCharacter>) -> Vec<ResolvedCharacter> {
    let mut out: Vec<ResolvedCharacter> = Vec::new();
    for character in characters {
        let existing = if character.track_id.is_empty() {
            None
        } else {
            out.iter()
                .position(|c| !c.track_id.is_empty() && c.track_id == character.track_id)
        };
        match existing {
            Some(pos) => {
                let target = &mut out[pos];
                for reference in &character.visual_refs {
                    push_unique(&mut target.visual_refs, reference.clone());
                }
                if target.visual_ref.is_empty() {
                    target.visual_ref = character.visual_ref;
                }
                if target.display_name.is_empty() {
                    target.display_name = character.display_name;
                }
                if target.handle.is_empty() {
                    target.handle = character.handle;
                }
                if presence_rank(&character.presence) > presence_rank(&target.presence) {
                    target.presence = character.presence;
                }
                for code in character.reason_codes {
                    push_unique(&mut target.reason_codes, code);
                }
            }
            None => out.push(character),
        }
    }
    out
}

fn canonical_mode(raw: &str) -> Option<&'static str> {
    Some(
        match raw
            .trim()
            .to_ascii_uppercase()
            .replace([' ', '-'], "_")
            .as_str()
        {
            "NONE" | "SILENT" => "NONE",
            "SHORT" => "SHORT",
            "NORMAL" => "NORMAL",
            "DIALOGUE_ONLY" => "DIALOGUE_ONLY",
            "BRIDGE" => "BRIDGE",
            "EMPHASIS" => "EMPHASIS",
            _ => return None,
        },
    )
}

/// Mode mặc định khi Director không nêu: KHÔNG bao giờ tự coi CONTINUATION là NONE.
fn derive_mode(role: &str, has_speech: bool, has_new_info: bool) -> String {
    match role {
        "SILENT" if !has_speech => "NONE".to_string(),
        "DIALOGUE" if has_speech && !has_new_info => "DIALOGUE_ONLY".to_string(),
        "REVEAL" | "CLIMAX" if has_new_info => "EMPHASIS".to_string(),
        "TRANSITION" => "BRIDGE".to_string(),
        _ if has_new_info => "SHORT".to_string(),
        _ => "BRIDGE".to_string(),
    }
}

fn is_speech_type(dialogue_type: &str) -> bool {
    matches!(
        dialogue_type,
        "speech" | "inner_thought" | "offscreen_speech"
    )
}

/// Handle → entity đã xác nhận: chỉ nhận khi handle trỏ duy nhất một entity VÀ
/// track đó cùng scene hoặc cách ≤ 6 frame (SPEC §10 `carry`).
fn carry_lookup(
    hits: &HashMap<String, Vec<(String, String, usize)>>,
    handle: &str,
    scene: &str,
    idx: usize,
) -> Option<String> {
    let key = name_key(handle);
    if key.split_whitespace().count() < 2 {
        return None;
    }
    let exact = hits.get(&key).filter(|list| list.len() == 1);
    let list = if let Some(list) = exact {
        list
    } else {
        // Model đổi cách gọi cùng một người giữa các lô ("nam nhân tóc ngắn nâu
        // cam…" → "người tóc ngắn màu nâu cam"). Khớp token đủ mạnh vẫn là cùng
        // track; chỉ nhận khi toàn bộ ứng viên trỏ về ĐÚNG MỘT entity.
        let toks = handle_tokens(handle);
        if toks.len() < 2 {
            return None;
        }
        let mut matched: Vec<(String, String, usize)> = Vec::new();
        for (k, entries) in hits {
            let kt = handle_tokens(k);
            if kt.len() < 2 {
                continue;
            }
            let common = toks.intersection(&kt).count();
            let min_len = toks.len().min(kt.len());
            if common < 3 || common * 2 < min_len {
                continue;
            }
            for (entity, track_scene, last_seen) in entries {
                if !matched.iter().any(|(e, _, _)| e == entity) {
                    matched.push((entity.clone(), track_scene.clone(), *last_seen));
                }
            }
        }
        if matched.len() != 1 {
            return None;
        }
        let (entity, track_scene, last_seen) = &matched[0];
        let same_scene = !scene.trim().is_empty() && track_scene == scene;
        return if same_scene || last_seen.abs_diff(idx) <= 6 {
            Some(entity.clone())
        } else {
            None
        };
    };
    if list.len() != 1 {
        return None;
    }
    let (entity, track_scene, last_seen) = &list[0];
    let same_scene = !scene.trim().is_empty() && track_scene == scene;
    if same_scene || last_seen.abs_diff(idx) <= 6 {
        Some(entity.clone())
    } else {
        None
    }
}

fn handle_tokens(handle: &str) -> HashSet<String> {
    name_key(handle)
        .split_whitespace()
        .filter(|w| w.chars().count() >= 2)
        .map(str::to_string)
        .collect()
}

/// Dialogue đã có track/visual_ref trỏ đúng một character confirmed trong cùng
/// frame nhưng thiếu entity/name → gắn lại từ character. Không đoán ai nói:
/// chỉ dùng khi ref/track khớp 1-1 với danh tính đã xác nhận.
fn link_dialogues_to_characters(frames: &mut [ResolvedFrame]) -> Vec<TraceWarning> {
    let mut warnings = Vec::new();
    for frame in frames.iter_mut() {
        let idx = frame.frame_index;
        let mut by_track: HashMap<String, (String, String, String, f32)> = HashMap::new();
        for c in &frame.characters {
            let value = (
                c.entity_id.clone(),
                c.display_name.clone(),
                c.handle.clone(),
                c.identity_confidence,
            );
            if !c.track_id.is_empty() {
                by_track.insert(c.track_id.clone(), value.clone());
            }
            if !c.visual_ref.is_empty() {
                by_track.insert(c.visual_ref.clone(), value.clone());
                // Dialogue có thể chỉ ghi "v2" thay vì "F6:v2".
                if let Some((_, short)) = c.visual_ref.rsplit_once(':') {
                    by_track.insert(short.to_string(), value);
                }
            }
        }
        for d in &mut frame.dialogues {
            // bubble_tail: visual_ref của chính câu thoại là bằng chứng mạnh nhất.
            let visual = if d.evidence == "bubble_tail" && !d.speaker_visual_ref.is_empty() {
                by_track.get(&d.speaker_visual_ref).cloned()
            } else {
                None
            };
            if let Some((entity, name, handle, conf)) = visual {
                let conflict =
                    !d.speaker_entity_id.is_empty() && d.speaker_entity_id != entity;
                if !entity.is_empty() {
                    if d.speaker_entity_id.is_empty() || conflict {
                        d.speaker_entity_id = entity.clone();
                        d.speaker_name = name.clone();
                        d.speaker_handle = name.clone();
                        d.identity_confidence = conf;
                        if d.speaker_attribution_confidence >= 0.8 {
                            d.resolution_status = "confirmed".to_string();
                        }
                        warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            if conflict {
                                RC_CONFLICTING_IDENTITY
                            } else {
                                RC_IDENTITY_CARRY
                            },
                            idx,
                            format!(
                                "OCR {}: bubble_tail visual_ref {} → {name}",
                                d.ocr_id, d.speaker_visual_ref
                            ),
                        ));
                    }
                } else if conflict {
                    // Model gán một tên khác nhưng đuôi bubble chỉ về nhân vật
                    // chưa có entity: bỏ tên sai, giữ handle thay vì đọc nhầm.
                    d.speaker_entity_id.clear();
                    d.speaker_name.clear();
                    d.speaker_handle = handle.clone();
                    d.identity_confidence = conf;
                    d.resolution_status = "track_resolved".to_string();
                    warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_CONFLICTING_IDENTITY,
                        idx,
                        format!(
                            "OCR {}: bỏ tên model gán, bubble_tail chỉ về '{}' chưa có entity",
                            d.ocr_id, handle
                        ),
                    ));
                }
                if d.speaker_presence == "unknown" {
                    d.speaker_presence = "in_frame".to_string();
                }
                continue;
            }
            if matches!(d.evidence.as_str(), "" | "none" | "context" | "carry")
                || !d.speaker_entity_id.is_empty() || !d.speaker_name.is_empty() {
                continue;
            }
            let mut keys: Vec<String> = Vec::new();
            if !d.speaker_track_id.is_empty() {
                keys.push(d.speaker_track_id.clone());
            }
            if !d.speaker_visual_ref.is_empty() {
                keys.push(d.speaker_visual_ref.clone());
            }
            let mut found: Option<&(String, String, String, f32)> = None;
            let mut used_key = String::new();
            for key in keys {
                if let Some(value) = by_track.get(&key) {
                    if !value.0.is_empty() {
                        found = Some(value);
                        used_key = key;
                        break;
                    }
                }
            }
            let Some((entity, name, _handle, conf)) = found else {
                continue;
            };
            d.speaker_entity_id = entity.clone();
            d.speaker_name = name.clone();
            d.speaker_handle = name.clone();
            d.identity_confidence = *conf;
            if d.evidence != "bubble_tail" {
                d.evidence = "carry".to_string();
            }
            if d.speaker_presence == "unknown" {
                d.speaker_presence = "in_frame".to_string();
            }
            if d.speaker_attribution_confidence >= 0.8 {
                d.resolution_status = "confirmed".to_string();
            }
            warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_IDENTITY_CARRY,
                idx,
                format!("OCR {}: {used_key} → {name} (character trong frame)", d.ocr_id),
            ));
        }
    }
    warnings
}

/// Chạy sau Call 2, trước Call 3: biến Director output thành Resolved Plan đầy đủ.
/// Không gọi AI, không đoán danh tính, không xoá ref/handle khi chưa resolve.
#[allow(clippy::too_many_lines)]
fn resolve_plan(
    plan: &mut DirectorPlan,
    evs: &[FrameEvidence],
    batch: &[usize],
    obs: &ObserverBatch,
    state: &RollingStoryState,
    reg: &EntityRegistry,
) -> ResolvedPlan {
    let mut warnings: Vec<TraceWarning> = Vec::new();
    // Track đã biết từ state (nhân vật rời khung rồi quay lại vẫn cùng track).
    // Gồm cả handle đã quan sát khi resolve (`track.handles`) để lô sau dùng lại
    // đúng handle vẫn giữ danh tính (carry, SPEC §7–§10).
    let track_handles = |t: &rolling_state::CharacterTrack| -> Vec<String> {
        std::iter::once(t.display_name.clone())
            .chain(t.handles.iter().cloned())
            .filter(|h| !h.trim().is_empty())
            .collect()
    };
    let state_by_handle: HashMap<String, String> = {
        let mut by_handle: HashMap<String, Vec<String>> = HashMap::new();
        for (id, t) in state.character_tracks.iter() {
            for h in track_handles(t) {
                let key = name_key(&h);
                if key.is_empty() {
                    continue;
                }
                let ids = by_handle.entry(key).or_default();
                push_unique(ids, id.clone());
            }
        }
        // Handle trỏ nhiều track = mơ hồ → không dùng để gán track.
        by_handle
            .into_iter()
            .filter(|(_, ids)| ids.len() == 1)
            .map(|(key, ids)| (key, ids[0].clone()))
            .collect()
    };
    // Handle chỉ mang danh tính khi nó trỏ tới ĐÚNG MỘT entity (không mơ hồ).
    let mut entity_by_handle: HashMap<String, Vec<String>> = HashMap::new();
    for (_, t) in state.character_tracks.iter() {
        if t.entity_id.trim().is_empty() {
            continue;
        }
        for h in track_handles(t) {
            let key = name_key(&h);
            if key.is_empty() {
                continue;
            }
            let ids = entity_by_handle.entry(key).or_default();
            push_unique(ids, t.entity_id.clone());
        }
    }
    let state_entity_by_handle: HashMap<String, String> = entity_by_handle
        .into_iter()
        .filter(|(_, ids)| ids.len() == 1)
        .map(|(key, ids)| (key, ids[0].clone()))
        .collect();
    // Carry danh tính theo handle đã xác nhận: chỉ nhận khi handle trỏ duy nhất
    // một entity VÀ track đó còn trong cùng scene hoặc cách ≤ 6 frame (SPEC §10
    // `carry`). Handle chung chung hoặc mơ hồ → không đoán.
    let mut carry_hits: HashMap<String, Vec<(String, String, usize)>> = HashMap::new();
    for (_, t) in state.character_tracks.iter() {
        if t.entity_id.trim().is_empty() {
            continue;
        }
        for h in track_handles(t) {
            let key = name_key(&h);
            if key.is_empty() {
                continue;
            }
            let hits = carry_hits.entry(key).or_default();
            if !hits.iter().any(|(id, _, _)| id == &t.entity_id) {
                hits.push((
                    t.entity_id.clone(),
                    t.last_scene_id.clone(),
                    t.last_seen_frame,
                ));
            }
        }
    }
    // Bind handle → entity ngay khi frame hiện tại resolve, để các frame SAU
    // TRONG CÙNG LÔ cũng carry được (state chỉ commit ở cuối lô).
    fn bind_handle(
        hits: &mut HashMap<String, Vec<(String, String, usize)>>,
        handle: &str,
        entity: &str,
        scene: &str,
        idx: usize,
    ) {
        let key = name_key(handle);
        if key.is_empty() || entity.trim().is_empty() {
            return;
        }
        let list = hits.entry(key).or_default();
        if !list.iter().any(|(id, _, _)| id == entity) {
            list.push((entity.to_string(), scene.to_string(), idx));
        }
    }

    let mut frames: Vec<ResolvedFrame> = Vec::new();
    for (pos, frame) in plan.frames.iter_mut().enumerate() {
        let idx = frame
            .frame_index
            .unwrap_or_else(|| *batch.get(pos).unwrap_or(&0));
        let ev = evs.get(pos).cloned().unwrap_or_default();
        let mut frame_warnings: Vec<TraceWarning> = Vec::new();

        let obs_frame = obs.frame(idx);
        let obs_refs: HashSet<String> = obs_frame
            .map(|f| {
                f.characters
                    .iter()
                    .map(|c| c.ref_id.trim().to_string())
                    .filter(|r| !r.is_empty())
                    .collect()
            })
            .unwrap_or_default();
        let obs_handle: HashMap<String, String> = obs_frame
            .map(|f| {
                f.characters
                    .iter()
                    .filter(|c| !c.ref_id.trim().is_empty())
                    .map(|c| {
                        let mut handle = c.appearance.trim().to_string();
                        if handle.is_empty() {
                            handle = c.outfit.trim().to_string();
                        }
                        (c.ref_id.trim().to_string(), handle)
                    })
                    .collect()
            })
            .unwrap_or_default();
        // Đuôi bubble Observer là bằng chứng thị giác gốc; Planner không được
        // ghi đè bằng ref khác. index OCR → ref_id.
        let obs_tail: HashMap<usize, String> = obs_frame
            .map(|f| {
                f.ocr
                    .iter()
                    .filter(|o| !o.bubble_tail_to.trim().is_empty())
                    .map(|o| (o.index, o.bubble_tail_to.trim().to_string()))
                    .collect()
            })
            .unwrap_or_default();

        // ── Frame characters: giữ MỌI người, kể cả chưa có entity (SPEC §3.9) ──
        let mut characters: Vec<ResolvedCharacter> = Vec::new();
        let mut track_by_ref: HashMap<String, String> = HashMap::new();
        for character in &frame.characters {
            let raw_ref = character.ref_id.trim().to_string();
            let visual_ref = if raw_ref.is_empty() {
                String::new()
            } else {
                format!("F{idx}:{raw_ref}")
            };
            let mut problems: Vec<(&'static str, String)> = Vec::new();
            let ref_valid = raw_ref.is_empty() || obs_refs.contains(&raw_ref);
            if !ref_valid {
                problems.push((
                    RC_INVALID_VISUAL_REF,
                    format!("ref_id '{raw_ref}' không có trong Observer frame {idx}"),
                ));
            }

            let mut entity = String::new();
            let raw_entity = character.entity_id.trim().to_string();
            if !raw_entity.is_empty() {
                match reg
                    .resolve_or_unknown(&raw_entity)
                    .filter(|id| reg.is_valid_id(id))
                {
                    Some(id) => entity = id,
                    None => problems.push((
                        RC_CONFLICTING_IDENTITY,
                        format!("entity_id '{raw_entity}' không có trong registry"),
                    )),
                }
            }
            if entity.is_empty() && !character.display_name.trim().is_empty() {
                match resolve_exact_identity(reg, &character.display_name) {
                    ExactIdentity::Unique(id) => entity = id,
                    ExactIdentity::Ambiguous(n) => problems.push((
                        RC_AMBIGUOUS_IDENTITY,
                        format!("tên '{}' khớp {n} entity", character.display_name),
                    )),
                    ExactIdentity::None => {}
                }
            }

            let mut handle = if character.display_name.trim().is_empty() {
                String::new()
            } else {
                character.display_name.trim().to_string()
            };
            if handle.is_empty() {
                if let Some(h) = obs_handle.get(&raw_ref) {
                    if !h.is_empty() {
                        handle = h.clone();
                    }
                }
            }

            let mut track_id = String::new();
            if !entity.is_empty() {
                track_id = entity.clone();
            } else if !handle.is_empty() {
                let key = name_key(&handle);
                track_id = state_by_handle
                    .get(&key)
                    .cloned()
                    .unwrap_or_else(|| format!("handle:{key}"));
                if let Some(prior) = state_entity_by_handle.get(&key) {
                    if reg.is_valid_id(prior) {
                        entity = prior.clone();
                        track_id = entity.clone();
                    }
                }
            }
            // Handle đã gắn entity ở frame TRƯỚC TRONG CÙNG LÔ → giữ danh tính.
            if entity.is_empty() && !handle.is_empty() {
                if let Some(prior) = carry_lookup(&carry_hits, &handle, &frame.scene_id, idx) {
                    if reg.is_valid_id(&prior) {
                        let display = reg.display_name(&prior).to_string();
                        entity = prior;
                        track_id = entity.clone();
                        frame_warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_IDENTITY_CARRY,
                            idx,
                            format!(
                                "nhân vật '{handle}' giữ danh tính {display} từ track đã xác nhận (carry)"
                            ),
                        ));
                    }
                }
            } else if ref_valid && !visual_ref.is_empty() {
                problems.push((
                    RC_TRACK_NOT_FOUND,
                    "chỉ có visual_ref, không có handle để dựng track bền vững".to_string(),
                ));
                // State/legacy chỉ nhận entity hoặc handle → danh tính này sẽ mất khi commit.
                problems.push((
                    RC_LEGACY_ADAPTER_DATA_LOSS,
                    "visual_ref không chuyển được sang track/legacy, sẽ mất khi commit state"
                        .to_string(),
                ));
            } else {
                problems.push((
                    RC_INVALID_VISUAL_REF,
                    "không có visual_ref, handle hay entity".to_string(),
                ));
            }
            // Biết mặt nhưng registry không có entity: giữ track, ghi ENTITY_NOT_FOUND
            // (SPEC §9.2 — registry không có entity ≠ không có người trong khung).
            if entity.is_empty() && !handle.is_empty() && ref_valid {
                problems.push((
                    RC_ENTITY_NOT_FOUND,
                    format!("handle '{handle}' chưa có entity trong registry (giữ track)"),
                ));
            }

            // Cùng một ref bị gán hai track/entity khác nhau = mâu thuẫn danh tính.
            if let Some(previous) = track_by_ref.get(&raw_ref) {
                if !track_id.is_empty() && previous != &track_id {
                    problems.push((
                        RC_CONFLICTING_IDENTITY,
                        format!("ref '{raw_ref}' được gán cả '{previous}' và '{track_id}'"),
                    ));
                }
            }
            if !raw_ref.is_empty() && !track_id.is_empty() {
                track_by_ref.insert(raw_ref.clone(), track_id.clone());
            }

            let visual_refs = if visual_ref.is_empty() {
                Vec::new()
            } else {
                vec![visual_ref.clone()]
            };
            let conflicting = problems
                .iter()
                .any(|(code, _)| *code == RC_CONFLICTING_IDENTITY);
            let identity_status = if conflicting {
                "conflicting"
            } else if !entity.is_empty() {
                "confirmed"
            } else if !track_id.is_empty() && ref_valid {
                "probable"
            } else {
                "unresolved"
            };
            let identity_confidence = if !entity.is_empty() {
                0.85
            } else if !track_id.is_empty() {
                0.4
            } else {
                0.0
            };
            let display_name = if entity.is_empty() {
                String::new()
            } else {
                reg.display_name(&entity).to_string()
            };
            let reason_codes: Vec<String> = problems.iter().map(|(c, _)| c.to_string()).collect();
            for (code, detail) in &problems {
                frame_warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    code,
                    idx,
                    format!("nhân vật {visual_ref}: {detail}"),
                ));
            }
            if !entity.is_empty() && !handle.is_empty() {
                bind_handle(&mut carry_hits, &handle, &entity, &frame.scene_id, idx);
            }
            characters.push(ResolvedCharacter {
                visual_ref,
                visual_refs,
                track_id,
                entity_id: entity,
                display_name,
                handle,
                identity_status: identity_status.to_string(),
                identity_confidence,
                presence: canonical_presence(&character.presence),
                role_in_frame: character.role_in_frame.trim().to_string(),
                reason_codes,
            });
        }
        // Gộp entry trùng track (Director + speaker tự bổ sung) — giữ mọi visual ref.
        characters = merge_resolved_characters(characters);

        // ── Dialogues: attribution ≠ identity (SPEC §10) ──
        let mut dialogues: Vec<ResolvedDialogue> = Vec::new();
        for dialogue in &frame.dialogues {
            let Some(index) = dialogue.ocr_index else {
                continue;
            };
            if index >= ev.ocr_typed.len() {
                continue;
            }
            let mut problems: Vec<(&'static str, String)> = Vec::new();
            let dtype = beats::dialogue_type(&dialogue.kind).to_string();
            let declared_evidence = dialogue.speaker_evidence.trim().to_lowercase();
            let observed_tail = obs_tail.get(&index).filter(|reference| obs_refs.contains(*reference));
            let weak_attribution = observed_tail.is_none()
                && matches!(declared_evidence.as_str(), "" | "none" | "context" | "carry");
            let ambiguous_speaker = weak_attribution
                && (obs_refs.len() > 1 || dialogue.speaker_presence == "offscreen");
            let planner_ref = dialogue.speaker_ref.trim().to_string();
            // Observer có đuôi bubble = bằng chứng thị giác; dùng thắng cả khi
            // Planner khai context/none (trừ khi Planner có tên gọi trực tiếp).
            let tail_authoritative = observed_tail.is_some()
                && matches!(declared_evidence.as_str(), "bubble_tail" | "context" | "none" | "carry" | "");
            let mut raw_ref = if ambiguous_speaker { String::new() } else { planner_ref.clone() };
            if tail_authoritative {
                if let Some(obs_ref) = obs_tail.get(&index) {
                    if !obs_ref.is_empty() && *obs_ref != raw_ref {
                        problems.push((
                            RC_CONFLICTING_IDENTITY,
                            format!(
                                "speaker_ref '{}' khác đuôi bubble Observer '{}' — dùng Observer",
                                raw_ref, obs_ref
                            ),
                        ));
                        raw_ref = obs_ref.clone();
                    }
                }
            }
            let speaker_visual_ref = if raw_ref.is_empty() {
                String::new()
            } else {
                format!("F{idx}:{raw_ref}")
            };
            let ref_to_validate = if ambiguous_speaker { &planner_ref } else { &raw_ref };
            if !ref_to_validate.is_empty() && !obs_refs.contains(ref_to_validate) {
                problems.push((
                    RC_INVALID_VISUAL_REF,
                    format!("speaker_ref '{ref_to_validate}' không có trong Observer frame"),
                ));
            }

            let mut speaker_entity = String::new();
            if !dialogue.speaker_id.trim().is_empty() {
                match reg
                    .resolve_or_unknown(&dialogue.speaker_id)
                    .filter(|id| reg.is_valid_id(id))
                {
                    Some(id) => speaker_entity = id,
                    None => problems.push((
                        RC_CONFLICTING_IDENTITY,
                        format!(
                            "speaker_id '{}' không có trong registry",
                            dialogue.speaker_id
                        ),
                    )),
                }
            }
            // Planner đổi ref so với đuôi bubble → tên Planner gán thuộc người khác.
            if raw_ref != planner_ref && !speaker_entity.is_empty() {
                problems.push((
                    RC_CONFLICTING_IDENTITY,
                    format!(
                        "bỏ tên '{}' vì đuôi bubble chỉ người khác",
                        reg.display_name(&speaker_entity)
                    ),
                ));
                speaker_entity.clear();
            }
            // Ref của chính câu thoại (Observer) đã confirmed → tên này thắng.
            if tail_authoritative {
                if let Some(character) = characters
                    .iter()
                    .find(|c| c.visual_ref == speaker_visual_ref)
                {
                    if !character.entity_id.is_empty() {
                        speaker_entity = character.entity_id.clone();
                    } else if !speaker_entity.is_empty() {
                        problems.push((
                            RC_CONFLICTING_IDENTITY,
                            format!(
                                "bỏ tên '{}' vì nhân vật ở đuôi bubble chưa có entity",
                                reg.display_name(&speaker_entity)
                            ),
                        ));
                        speaker_entity.clear();
                    }
                }
            }
            if weak_attribution {
                speaker_entity.clear();
            }
            let mut speaker_handle = if raw_ref != planner_ref {
                String::new()
            } else {
                dialogue.speaker_handle.trim().to_string()
            };
            if speaker_handle.is_empty() {
                if let Some(h) = obs_handle.get(&raw_ref) {
                    if !h.is_empty() {
                        speaker_handle = h.clone();
                    }
                }
            }
            if speaker_handle.is_empty() && !raw_ref.is_empty() {
                if let Some(character) = characters
                    .iter()
                    .find(|c| c.visual_ref == speaker_visual_ref)
                {
                    if !character.handle.is_empty() {
                        speaker_handle = character.handle.clone();
                    }
                }
            }
            // speaker_id mâu thuẫn handle là tên đã xác nhận (model gán id người khác):
            // không được để id thắng rồi đọc sai tên (SPEC §18 “không đổi attribution”).
            if !speaker_entity.is_empty() && !speaker_handle.is_empty() {
                if let Some(handle_entity) = resolve_entity(reg, &speaker_handle) {
                    if handle_entity != speaker_entity {
                        problems.push((
                            RC_CONFLICTING_IDENTITY,
                            format!(
                                "speaker_id '{}' mâu thuẫn handle '{}'",
                                reg.display_name(&speaker_entity),
                                speaker_handle
                            ),
                        ));
                        speaker_entity.clear();
                    }
                }
            }
            // Handle đã gắn với một entity ở track trước (cùng scene/gần frame):
            // giữ danh tính, không cần tên xuất hiện lại trong OCR.
            if ambiguous_speaker || (weak_attribution && resolve_entity(reg, &speaker_handle).is_some()) {
                speaker_handle.clear();
            }
            if !weak_attribution && speaker_entity.is_empty() && !speaker_handle.is_empty() {
                if let Some(prior) = carry_lookup(&carry_hits, &speaker_handle, &frame.scene_id, idx) {
                    if reg.is_valid_id(&prior) {
                        let display = reg.display_name(&prior).to_string();
                        speaker_entity = prior;
                        frame_warnings.push(TraceWarning::frame(
                            STAGE_PLANNER_RESOLVE,
                            RC_IDENTITY_CARRY,
                            idx,
                            format!(
                                "OCR {index}: handle '{}' giữ danh tính {display} từ track đã xác nhận (carry)",
                                speaker_handle
                            ),
                        ));
                    }
                }
            }
            if !speaker_entity.is_empty() && !speaker_handle.is_empty() {
                bind_handle(&mut carry_hits, &speaker_handle, &speaker_entity, &frame.scene_id, idx);
            }

            let mut speaker_track = String::new();
            if !speaker_entity.is_empty() {
                speaker_track = speaker_entity.clone();
            } else if !raw_ref.is_empty() {
                if let Some(track) = track_by_ref.get(&raw_ref) {
                    speaker_track = track.clone();
                }
            }
            if speaker_track.is_empty() && !speaker_handle.is_empty() {
                let key = name_key(&speaker_handle);
                speaker_track = state_by_handle
                    .get(&key)
                    .cloned()
                    .unwrap_or_else(|| format!("handle:{key}"));
            }
            if speaker_track.is_empty() {
                problems.push((
                    RC_MISSING_SPEAKER_EVIDENCE,
                    "không có entity, track hay handle cho người nói".to_string(),
                ));
            } else if speaker_entity.is_empty()
                && !speaker_handle.is_empty()
                && !characters.iter().any(|c| c.track_id == speaker_track)
            {
                // Người nói ngoài khung: biết vai nhưng chưa có entity.
                problems.push((
                    RC_ENTITY_NOT_FOUND,
                    format!("'{speaker_handle}' chưa có entity trong registry (giữ track)"),
                ));
            }

            let speaker_name = if speaker_entity.is_empty() {
                String::new()
            } else {
                reg.display_name(&speaker_entity).to_string()
            };
            let evidence = if tail_authoritative { "bubble_tail".to_string() } else { declared_evidence };
            let strong_evidence = matches!(
                evidence.as_str(),
                "bubble_tail" | "explicit_name" | "vocative_cross" | "carry"
            );
            let attribution = clamp01(dialogue.confidence);
            let conflicting = problems
                .iter()
                .any(|(code, _)| *code == RC_CONFLICTING_IDENTITY);
            let resolution_status = if conflicting {
                "conflicting"
            } else if !speaker_entity.is_empty() {
                // Ngưỡng khớp `speaker_for`/audit (0.8) để "confirmed" ở plan và
                // nhãn đọc thành tiếng ở renderer không lệch nhau.
                if strong_evidence && attribution >= 0.8 {
                    "confirmed"
                } else {
                    "probable"
                }
            } else if !speaker_track.is_empty() {
                "track_resolved"
            } else if !speaker_handle.is_empty() {
                "probable"
            } else {
                "unresolved"
            };
            let identity_confidence = if speaker_entity.is_empty() {
                0.0
            } else if strong_evidence {
                0.85
            } else {
                attribution
            };

            // ── Listener: chỉ cần track/handle, không phải danh tính xác nhận ──
            let listener_raw_ref = dialogue.listener_ref.trim().to_string();
            let listener_visual_ref = if listener_raw_ref.is_empty() {
                String::new()
            } else {
                format!("F{idx}:{listener_raw_ref}")
            };
            if !listener_raw_ref.is_empty() && !obs_refs.contains(&listener_raw_ref) {
                problems.push((
                    RC_INVALID_VISUAL_REF,
                    format!("listener_ref '{listener_raw_ref}' không có trong Observer frame"),
                ));
            }
            let mut listener_entity = String::new();
            if !dialogue.listener_id.trim().is_empty() {
                if let Some(id) = reg
                    .resolve_or_unknown(&dialogue.listener_id)
                    .filter(|id| reg.is_valid_id(id))
                {
                    listener_entity = id;
                }
            }
            let mut listener_handle = String::new();
            if !listener_entity.is_empty() {
                listener_handle = reg.display_name(&listener_entity).to_string();
            } else if let Some(character) = characters
                .iter()
                .find(|c| c.visual_ref == listener_visual_ref)
            {
                listener_handle = character.handle.clone();
            }
            let mut listener_track = String::new();
            if !listener_entity.is_empty() {
                listener_track = listener_entity.clone();
            } else if !listener_raw_ref.is_empty() {
                if let Some(track) = track_by_ref.get(&listener_raw_ref) {
                    listener_track = track.clone();
                }
            }
            if listener_track.is_empty() && !listener_handle.is_empty() {
                let key = name_key(&listener_handle);
                listener_track = state_by_handle
                    .get(&key)
                    .cloned()
                    .unwrap_or_else(|| format!("handle:{key}"));
            }

            let mut evidence_refs: Vec<String> = vec![format!("ocr:{}", ocr_id(idx, index))];
            if !speaker_visual_ref.is_empty() {
                push_unique(&mut evidence_refs, format!("visual:{speaker_visual_ref}"));
            }
            if !speaker_track.is_empty() {
                push_unique(&mut evidence_refs, format!("track:{speaker_track}"));
            }
            let reason_codes: Vec<String> = problems.iter().map(|(c, _)| c.to_string()).collect();
            for (code, detail) in &problems {
                frame_warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    code,
                    idx,
                    format!("OCR {index}: {detail}"),
                ));
            }
            dialogues.push(ResolvedDialogue {
                ocr_id: ocr_id(idx, index),
                ocr_index: index,
                dialogue_type: dtype,
                speaker_visual_ref,
                speaker_track_id: speaker_track,
                speaker_entity_id: speaker_entity,
                speaker_name,
                speaker_handle,
                speaker_attribution_confidence: attribution,
                identity_confidence,
                speaker_presence: canonical_presence(&dialogue.speaker_presence),
                evidence,
                listener_visual_ref,
                listener_track_id: listener_track,
                listener_entity_id: listener_entity,
                listener: listener_handle.clone(),
                listener_handle,
                resolution_status: resolution_status.to_string(),
                evidence_refs,
                reason_codes,
            });
        }
        dialogues.sort_by_key(|d| d.ocr_index);

        // ── Frame role vs narration mode: hai thuộc tính độc lập (SPEC §16) ──
        let has_speech = dialogues.iter().any(|d| is_speech_type(&d.dialogue_type));
        let mut role = match beats::canonical_role(&frame.frame_role) {
            Some(role) => role.to_string(),
            None => {
                let inferred = infer_frame_role(&ev, obs, idx, has_speech);
                frame_warnings.push(TraceWarning::frame(
                    STAGE_PLANNER_RESOLVE,
                    RC_INVALID_ROLE,
                    idx,
                    format!(
                        "frame_role '{}' không hợp lệ, suy ra {inferred}",
                        frame.frame_role
                    ),
                ));
                inferred
            }
        };
        if role == "SILENT" && has_speech {
            frame_warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_SILENT_WITH_SPEECH,
                idx,
                "role SILENT nhưng frame có lời thoại bắt buộc, đổi sang DIALOGUE",
            ));
            role = "DIALOGUE".to_string();
        }

        let core_message = frame.core_message.trim().to_string();
        let new_information: Vec<String> = frame
            .new_information
            .iter()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        let has_new_info = frame.narrative_plan.has_new_information
            || !core_message.is_empty()
            || !new_information.is_empty();
        let dialogue_text = dialogues
            .iter()
            .filter(|d| is_speech_type(&d.dialogue_type))
            .filter_map(|d| ev.ocr_typed.get(d.ocr_index))
            .map(|o| o.preferred_text().to_string())
            .collect::<Vec<_>>()
            .join(" ");
        let covered_by_dialogue = !core_message.is_empty()
            && rolling_state::text_overlap(&core_message, &dialogue_text) >= 0.8;

        let requested_mode = canonical_mode(&frame.narrative_plan.mode);
        let mut mode = match requested_mode {
            Some(mode) => mode.to_string(),
            None => {
                if !frame.narrative_plan.mode.trim().is_empty() {
                    frame_warnings.push(TraceWarning::frame(
                        STAGE_PLANNER_RESOLVE,
                        RC_INVALID_MODE,
                        idx,
                        format!(
                            "narration mode '{}' không hợp lệ, suy ra theo role/thông tin",
                            frame.narrative_plan.mode
                        ),
                    ));
                }
                derive_mode(&role, has_speech, has_new_info)
            }
        };
        if role == "SILENT"
            && has_new_info
            && !matches!(mode.as_str(), "NONE" | "DIALOGUE_ONLY")
            && frame.narrative_plan.must_include.iter().any(|item| !item.trim().is_empty())
        {
            role = "REACTION".to_string();
            frame_warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE, RC_SILENT_WITH_NEW_INFO, idx,
                "Plan yêu cầu kể chi tiết mới, đổi role SILENT sang REACTION",
            ));
        }
        let mut silence_reason = frame
            .narrative_plan
            .silence_reason
            .clone()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());

        if role == "CONTINUATION" && mode == "NONE" && silence_reason.is_none() {
            // CONTINUATION + NONE mà không nêu lý do = tự động coi CONTINUATION là
            // SILENT (SPEC §16 cấm). Có lý do rõ thì tôn trọng lựa chọn của Director.
            frame_warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_CONTINUATION_AUTO_SILENT,
                idx,
                "CONTINUATION chọn NONE mà không nêu lý do; không tự coi CONTINUATION là SILENT",
            ));
        }
        if matches!(mode.as_str(), "NONE" | "DIALOGUE_ONLY")
            && has_new_info
            && !covered_by_dialogue
            && silence_reason.is_none()
        {
            // Không có lý do im lặng + còn thông tin mới chưa nằm trong thoại:
            // không được để NONE nuốt thông tin (SPEC §16).
            frame_warnings.push(TraceWarning::frame(
                STAGE_PLANNER_RESOLVE,
                RC_NONE_WITH_NEW_INFO,
                idx,
                format!(
                    "mode {mode} bỏ mất thông tin mới chưa có trong thoại, nâng lên {}",
                    if mode == "NONE" { "SHORT" } else { "NORMAL" }
                ),
            ));
            mode = if mode == "NONE" {
                "SHORT".to_string()
            } else {
                "NORMAL".to_string()
            };
        }
        if matches!(mode.as_str(), "NONE" | "DIALOGUE_ONLY") && silence_reason.is_none() {
            // Không có thông tin mới (hoặc đã nằm trong thoại): ghi lý do tất định.
            silence_reason = Some(if !has_new_info {
                "không có thông tin mới".to_string()
            } else {
                "toàn bộ thông tin đã nằm trong thoại".to_string()
            });
        }

        // ── Narrative refs / action subjects / evidence refs ──
        let focus_text = format!(
            "{} {} {}",
            core_message,
            frame.narrative_plan.focus,
            new_information.join(" ")
        );
        let mut narrative_refs: Vec<String> = Vec::new();
        for rec in reg.resolve_token_in(&focus_text) {
            push_unique(&mut narrative_refs, rec.entity_id.clone());
        }
        let mut action_subject_tracks: Vec<String> = Vec::new();
        for character in &characters {
            let name = if !character.entity_id.is_empty() {
                character.display_name.as_str()
            } else {
                character.handle.as_str()
            };
            if !name.is_empty()
                && contains_alias(&core_message, name)
                && !character.track_id.is_empty()
            {
                push_unique(&mut action_subject_tracks, character.track_id.clone());
            }
        }
        for entity in &narrative_refs {
            push_unique(&mut action_subject_tracks, entity.clone());
        }
        let mut evidence_refs: Vec<String> = Vec::new();
        for character in &characters {
            if !character.visual_ref.is_empty() {
                push_unique(
                    &mut evidence_refs,
                    format!("visual:{}", character.visual_ref),
                );
            }
            if !character.track_id.is_empty() {
                push_unique(&mut evidence_refs, format!("track:{}", character.track_id));
            }
        }
        for dialogue in &dialogues {
            for reference in &dialogue.evidence_refs {
                push_unique(&mut evidence_refs, reference.clone());
            }
        }
        for intent in &frame.intent_evidence {
            push_unique(&mut evidence_refs, format!("ocr:{intent}"));
        }

        warnings.extend(frame_warnings.iter().cloned());
        frames.push(ResolvedFrame {
            frame_id: format!("F{idx}"),
            frame_index: idx,
            scene_id: frame.scene_id.clone(),
            event_id: frame.event_id.clone(),
            frame_role: role,
            characters,
            dialogues,
            core_message,
            new_information,
            intent: frame.intent.clone(),
            intent_evidence: frame.intent_evidence.clone(),
            evidence_refs,
            action_subject_tracks,
            narrative_refs,
            narrative_plan: ResolvedNarrativePlan {
                mode,
                focus: frame.narrative_plan.focus.trim().to_string(),
                tempo: frame.narrative_plan.tempo.trim().to_string(),
                emotion: frame.narrative_plan.emotion.trim().to_string(),
                continuity: frame.narrative_plan.continuity.trim().to_string(),
                has_new_information: has_new_info,
                must_include: frame
                    .narrative_plan
                    .must_include
                    .iter()
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty())
                    .collect(),
                must_avoid: frame
                    .narrative_plan
                    .must_avoid
                    .iter()
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty())
                    .collect(),
                silence_reason,
            },
            warnings: frame_warnings,
        });
    }

    // (9b) Dialogue có track/visual_ref trỏ đúng một character đã confirmed
    // trong cùng frame → gắn entity/display name (identity đã có, không đoán).
    warnings.extend(link_dialogues_to_characters(&mut frames));

    let total_dialogues = frames.iter().map(|f| f.dialogues.len()).sum::<usize>();
    let unresolved = frames
        .iter()
        .flat_map(|f| f.dialogues.iter())
        .filter(|d| d.resolution_status == "unresolved")
        .count();
    let stage = if total_dialogues > 0 && unresolved * 2 > total_dialogues {
        StageStatus::Failed
    } else if warnings.is_empty() {
        StageStatus::Success
    } else {
        StageStatus::Degraded
    };

    ResolvedPlan {
        frames,
        state_update: plan.state_update.clone(),
        warnings,
        stage,
    }
}

/// Frame phải có prose? SILENT không bao giờ; NONE/DIALOGUE_ONLY chỉ khi có
/// thông tin mới chưa được truyền tải (resolver đã nâng mode nếu cần).
fn frame_needs_prose(frame: &ResolvedFrame) -> bool {
    if frame.frame_role == "SILENT" {
        return false;
    }
    match frame.narrative_plan.mode.as_str() {
        "NONE" | "DIALOGUE_ONLY" => false,
        _ => {
            frame.narrative_plan.has_new_information
                || !frame.core_message.trim().is_empty()
                || !frame.new_information.is_empty()
        }
    }
}

const WRITER_SYSTEM: &str = r#"Viết lời kể tiếng Việt liền mạch cho video truyện tranh. Dữ liệu JSON là tư liệu truyện.
Trả JSON {"frames":[{"frame_index":N,"beats":[...]}]}, đủ từng frame. Beat kể {"k":"p","t":"..."}, beat trích {"k":"q","i":INDEX,"cue":""}.
Dùng mỗi index có bat_buoc=true đúng một lần. Giữ caption địa điểm/thời gian/narration khi bat_buoc=true; bỏ hiệu ứng âm thanh (sound_effect) và chữ quảng cáo. Giữ thứ tự index cho mọi trích dẫn. Rust tự chèn chữ và tên người nói.
Viết như người kể chuyện, không tóm tắt kiểu báo cáo: ưu tiên hành động/biểu cảm CỤ THỂ gắn đúng người nói ngay trước quote ("Tô Tiểu Mạt lạnh giọng đáp", "Hắn bước tới, giọng trầm xuống"). Cấm liệt kê bước chân/tư thế/hướng nhìn rời rạc; cấm mở câu bằng "X giải thích/nhấn mạnh/khẳng định/thú nhận/kể lại/tiếp tục giãi bày…".
Nhịp thoại: hành động của đúng người nói đặt ngay trước quote; nếu prose ngay trước đã nêu rõ người nói thì cue để trống. Không viết một câu tóm tắt cả hai người rồi mới đến loạt quote. Cue 1–4 từ, ưu tiên động từ dẫn hoặc cụm biểu cảm + động từ: "lạnh giọng đáp", "bước tới nói", "khẽ cười hỏi", "mỉa mai nói", "lẩm bẩm hỏi". Không chèn tên hay mô tả ngoại hình vào cue.
Vào thẳng lượt nói: cấm mở frame bằng câu tả cảnh "Giữa không gian…/Trên mặt đất…/Trong khung cảnh…/Trước tòa…" khi địa điểm không phải thông tin mới. Với frame có ≥2 lượt thoại, tối đa 1 câu dẫn ngắn gắn người nói đầu tiên; không tách thành prose tả cảnh + hai nhãn "X nói… Y nói…".
Ví dụ nhịp ĐÚNG: "Thủy Vân nhìn theo bóng lưng, khẽ gọi: \"TÔ… TÔ TIỂU MẠT?\" Hắn khựng lại, giọng trầm xuống: \"XIN LỖI, THỦY VÂN, TA… LÀ NẰM VÙNG.\"" — một câu dẫn ngắn, hai lượt thoại nối liền, không lặp tên sau câu kể.
Giữ đúng so_cau_ke. Câu kể chuyển tải thông tin còn thiếu hoặc nối hành động với lời thoại, tránh kể lại điều quote đã nói. Chỉ dùng hành động, biểu cảm, vị trí có trong quan_sat hoặc chi tiết có căn cứ trong OCR. Kế hoạch nêu trọng tâm và thứ tự kể. Không suy đoán giọng nói, động cơ, quan hệ hay kết quả.
Dùng tên đã xác nhận trong frame. Chưa rõ tên thì dùng vai tự nhiên theo ngữ cảnh (thanh niên, cô gái, ông lão…), không dùng "người đó/tên đó/kẻ đó", không mô tả tóc/áo/màu sắc. Đại từ chỉ dùng khi chủ thể rõ. Dùng câu trước để nối mạch, tránh lặp lại ý đã kể. Trần 240 ký tự cho lời kể thêm, giữ đủ quote."#;

fn writer_payload(
    plan: &ResolvedPlan,
    evidence: &[FrameEvidence],
    observer: &ObserverBatch,
    state: &RollingStoryState,
) -> Value {
    let frames: Vec<_> = plan.frames.iter().zip(evidence).map(|(frame, ev)| {
        debug_assert_eq!(frame.frame_index, ev.frame_index);
        let observation = observer.frame(frame.frame_index);
        let observed: Vec<_> = observation.into_iter().flat_map(|f| &f.characters)
            .map(|c| json!({
                "ref": format!("F{}:{}", frame.frame_index, c.ref_id),
                "hanh_dong": c.action,
                "chuyen_dong": c.motion,
                "bieu_cam": c.expression,
                "tuong_tac": c.interaction_target,
                "do_chac_chan": c.confidence,
            })).collect();
        let characters: Vec<_> = frame.characters.iter().map(|c| json!({
            "ref": c.visual_ref,
            "ten_xac_nhan": (c.identity_status == "confirmed").then_some(&c.display_name),
            "vai": c.role_in_frame,
            "hien_dien": c.presence,
        })).collect();
        let ocr: Vec<_> = ev.ocr_typed.iter().enumerate()
            .filter(|(_, item)| has_alnum(item.preferred_text()))
            .map(|(index, item)| {
                let speaker = frame.dialogues.iter().find(|d| d.ocr_index == index);
                json!({
                    "index": index,
                    "loai": item.kind,
                    "bat_buoc": item.is_must_include() || matches!(
                        item.kind.as_str(),
                        "narration" | "system" | "location" | "location_caption" | "time" | "time_caption"
                    ),
                    "chu": item.preferred_text(),
                    "nguoi_noi": speaker.map(|d| json!({
                        "ref": d.speaker_visual_ref,
                        "ten_xac_nhan": (d.resolution_status == "confirmed").then_some(&d.speaker_name),
                        "vai_goi_y": d.speaker_handle,
                        "hien_dien": d.speaker_presence,
                    })),
                })
            }).collect();
        json!({
            "frame_index": frame.frame_index,
            "vai_frame": frame.frame_role,
            "so_cau_ke": usize::from(frame_needs_prose(frame)),
            "trong_tam": frame.narrative_plan.focus,
            "y_nghia": frame.core_message,
            "thong_tin_moi": frame.new_information,
            "can_ke": frame.narrative_plan.must_include,
            "tranh": frame.narrative_plan.must_avoid,
            "noi_mach": frame.narrative_plan.continuity,
            "quan_sat": observed,
            "dia_diem_nhin_thay": observation.map(|f| &f.location_cue),
            "nhan_vat": characters,
            "ocr": ocr,
        })
    }).collect();
    json!({
        "cau_ke_da_xac_nhan_gan_nhat": state.confirmed_narration().next_back().map(|n| &n.text),
        "frames": frames,
    })
}


/// Validator Writer tất định (SPEC §18). Không sửa dữ liệu; trả lỗi có reason code.
/// Sửa lỗi Writer có thể xử lý tất định TRƯỚC validation:
/// - quote trỏ OCR không tồn tại mà không phải nội dung bắt buộc → bỏ beat;
/// - frame bắt buộc kể nhưng Writer không trả prose → dùng `core_message`.
/// Mọi sửa đều ghi warning và chỉ cho phép batch DEGRADED, không phải SUCCESS.
fn sanitize_writer_beats(
    resolved: &ResolvedPlan,
    evs: &[FrameEvidence],
    report: &mut beats_writer::WriterParseReport,
) -> Vec<TraceWarning> {
    let mut warnings = Vec::new();
    for fb in report.frames.iter_mut() {
        let Some(ev) = evs.iter().find(|e| e.frame_index == fb.frame_index) else {
            continue;
        };
        let before = fb.beats.len();
        fb.beats.retain(|beat| match beat {
            Beat::Quote { i, .. } => *i < ev.ocr_typed.len(),
            Beat::Prose { .. } => true,
        });
        if fb.beats.len() != before {
            warnings.push(TraceWarning::frame(
                STAGE_WRITER_VALIDATOR,
                RC_WRITER_BEAT_STYLE,
                fb.frame_index,
                format!(
                    "bỏ {} quote trỏ OCR không tồn tại (model bịa index)",
                    before - fb.beats.len()
                ),
            ));
        }
        let Some(frame) = resolved.frame(fb.frame_index) else {
            continue;
        };
        let has_prose = fb
            .beats
            .iter()
            .any(|beat| matches!(beat, Beat::Prose { t } if !t.trim().is_empty()));
        if frame_needs_prose(frame) && !has_prose {
            let core = frame.core_message.trim();
            if !core.is_empty() {
                fb.beats.push(Beat::Prose {
                    t: core.to_string(),
                });
                warnings.push(TraceWarning::frame(
                    STAGE_WRITER_VALIDATOR,
                    RC_WRITER_PROSE_FALLBACK,
                    fb.frame_index,
                    "Writer không trả prose; dùng core_message của Director (DEGRADED)",
                ));
            }
        }
    }
    warnings
}

fn validate_writer_output(
    plan: &ResolvedPlan,
    evs: &[FrameEvidence],
    report: &beats_writer::WriterParseReport,
) -> Vec<TraceWarning> {
    let mut problems: Vec<TraceWarning> = Vec::new();
    if report.parse_failed {
        problems.push(TraceWarning::batch(
            STAGE_WRITER,
            RC_WRITER_PARSE_FAILED,
            format!("không parse được JSON Writer ({} ký tự)", report.raw_chars),
        ));
    }
    for err in &report.malformed_frames {
        problems.push(TraceWarning::batch(
            STAGE_WRITER,
            RC_WRITER_FRAME_MALFORMED,
            err.clone(),
        ));
    }
    let expected: Vec<usize> = plan.frames.iter().map(|f| f.frame_index).collect();
    for idx in report.missing(&expected) {
        problems.push(TraceWarning::frame(
            STAGE_WRITER_VALIDATOR,
            RC_WRITER_FRAME_MISSING,
            idx,
            "Writer không trả frame này",
        ));
    }
    let mut seen: HashSet<usize> = HashSet::new();
    for fb in &report.frames {
        if !expected.contains(&fb.frame_index) {
            problems.push(TraceWarning::frame(
                STAGE_WRITER_VALIDATOR,
                RC_WRITER_FRAME_UNEXPECTED,
                fb.frame_index,
                "frame ngoài lô",
            ));
        } else if !seen.insert(fb.frame_index) {
            problems.push(TraceWarning::frame(
                STAGE_WRITER_VALIDATOR,
                RC_WRITER_FRAME_DUPLICATE,
                fb.frame_index,
                "frame bị trả hai lần",
            ));
        }
    }

    for frame in &plan.frames {
        let Some(fb) = report
            .frames
            .iter()
            .find(|fb| fb.frame_index == frame.frame_index)
        else {
            continue;
        };
        let Some(ev) = evs.iter().find(|e| e.frame_index == frame.frame_index) else {
            continue;
        };

        // Cấu trúc beat: mất/trùng dữ liệu OCR = FAILED; lỗi trình bày mà renderer
        // tất định sửa được (cue/thứ tự/prose) = DEGRADED, vẫn ghi trace.
        for (kind, problem) in beats::validate_classified(ev, fb) {
            if problem == "beats rỗng" {
                continue; // xử lý theo policy prose bên dưới
            }
            let code = if kind == beats::BeatProblemKind::DataLoss {
                RC_WRITER_BEAT_INVALID
            } else {
                RC_WRITER_BEAT_STYLE
            };
            problems.push(TraceWarning::frame(
                STAGE_WRITER_VALIDATOR,
                code,
                frame.frame_index,
                problem,
            ));
        }

        // Mọi OCR lời nói phải được tham chiếu đúng một lần (không đổi người nói
        // về mặt cấu trúc: quote chỉ có index, speaker lấy từ resolved plan).
        let speech: Vec<usize> = ev
            .ocr_typed
            .iter()
            .enumerate()
            .filter(|(_, item)| is_speech_kind(&item.kind) && has_alnum(item.preferred_text()))
            .map(|(index, _)| index)
            .collect();
        let quote_indices: Vec<usize> = fb
            .beats
            .iter()
            .filter_map(|beat| match beat {
                Beat::Quote { i, .. } => Some(*i),
                Beat::Prose { .. } => None,
            })
            .collect();
        for index in &speech {
            if !quote_indices.contains(index) {
                problems.push(TraceWarning::frame(
                    STAGE_WRITER_VALIDATOR,
                    RC_WRITER_QUOTE_MISSING,
                    frame.frame_index,
                    format!("thiếu quote OCR {index}"),
                ));
            }
        }
        let mut sorted = quote_indices.clone();
        sorted.sort_unstable();
        if quote_indices != sorted {
            problems.push(TraceWarning::frame(
                STAGE_WRITER_VALIDATOR,
                RC_WRITER_QUOTE_ORDER,
                frame.frame_index,
                "quote không đúng thứ tự OCR",
            ));
        }

        if frame_needs_prose(frame) {
            let has_prose = fb
                .beats
                .iter()
                .any(|beat| matches!(beat, Beat::Prose { t } if !t.trim().is_empty()));
            if !has_prose {
                problems.push(TraceWarning::frame(
                    STAGE_WRITER_VALIDATOR,
                    RC_WRITER_FRAME_NEEDS_PROSE,
                    frame.frame_index,
                    format!(
                        "frame cần prose (role {}, mode {}, có thông tin mới) nhưng không có câu kể",
                        frame.frame_role, frame.narrative_plan.mode
                    ),
                ));
            }
        }
    }
    problems
}
/// Lỗi Writer làm batch FAILED (mất dữ liệu/vi phạm schema). Các lỗi còn lại
/// (quote thiếu/thứ tự — renderer bù được) chỉ hạ DEGRADED.
fn writer_code_is_failure(code: &str) -> bool {
    matches!(
        code,
        RC_WRITER_PARSE_FAILED
            | RC_WRITER_FRAME_MALFORMED
            | RC_WRITER_FRAME_MISSING
            | RC_WRITER_FRAME_DUPLICATE
            | RC_WRITER_FRAME_UNEXPECTED
            | RC_WRITER_FRAME_NEEDS_PROSE
            | RC_WRITER_BEAT_INVALID
    )
}

/// Nguồn DUY NHẤT tạo `SpeakerNote` cho bench, theo từng OCR ID, từ resolved plan.
///
/// `SpeakerNote.name` mang display name khi `status = confirmed`; với trạng thái
/// khác nó mang **handle** (vai chung) để renderer không mất attribution
/// (SPEC §10/§19.1 — renderer đọc `name` làm handle khi chưa confirmed).
fn speaker_notes(
    plan: &ResolvedPlan,
    evs: &[FrameEvidence],
    reg: &EntityRegistry,
) -> Vec<(usize, Vec<SpeakerNote>)> {
    let mut out = Vec::new();
    for (pos, ev) in evs.iter().enumerate() {
        let Some(frame) = plan.frame(ev.frame_index) else {
            out.push((pos, Vec::new()));
            continue;
        };
        let mut notes: Vec<SpeakerNote> = Vec::new();
        for dialogue in &frame.dialogues {
            let index = dialogue.ocr_index;
            if index >= ev.ocr_typed.len() || !is_speech_kind(&ev.ocr_typed[index].kind) {
                continue;
            }
            if notes.iter().any(|n| n.index == index) {
                continue;
            }
            let name = if dialogue.speaker_entity_id.is_empty() {
                String::new()
            } else {
                reg.display_name(&dialogue.speaker_entity_id).to_string()
            };
            let handle = dialogue.speaker_handle.trim().to_string();
            let (status, note_name) = if !dialogue.speaker_entity_id.is_empty()
                && !name.is_empty()
                && dialogue.speaker_attribution_confidence >= 0.8
                && dialogue.resolution_status == "confirmed"
            {
                ("confirmed", name)
            } else if !handle.is_empty() {
                // Chưa xác nhận danh tính nhưng BIẾT là ai đang nói → giữ handle.
                ("probable", handle)
            } else {
                ("unknown", String::new())
            };
            notes.push(SpeakerNote {
                index,
                name: note_name,
                status: status.to_string(),
                source: dialogue.evidence.clone(),
                addressed: dialogue.listener_handle.clone(),
                char_id: if dialogue.speaker_entity_id.is_empty() {
                    dialogue.speaker_track_id.clone()
                } else {
                    dialogue.speaker_entity_id.clone()
                },
            });
        }
        notes.sort_by_key(|n| n.index);
        out.push((pos, notes));
    }
    out
}

// ═══════════════════════════ Scene / state helpers ═══════════════════════════

fn is_scene_break(obs: &ObserverBatch, ev: &FrameEvidence, frame: usize) -> bool {
    let cue = obs
        .frame(frame)
        .map(|f| f.scene_cue.trim().to_lowercase())
        .unwrap_or_default();
    matches!(cue.as_str(), "scene_break" | "time_skip" | "flashback")
        || matches!(ev.scene_transition.trim(), "scene_break" | "time_skip")
}

fn derive_scene_ids(
    batch: &[usize],
    evs: &[FrameEvidence],
    obs: &ObserverBatch,
    scene_seq: &mut usize,
    allow_first_break: bool,
) -> Vec<String> {
    let mut out = Vec::with_capacity(batch.len());
    for (pos, &idx) in batch.iter().enumerate() {
        if (pos > 0 || allow_first_break) && is_scene_break(obs, &evs[pos], idx) {
            *scene_seq += 1;
        }
        out.push(format!("S{scene_seq}"));
    }
    out
}

fn plan_to_batch(
    plan: &ResolvedPlan,
    evs: &[FrameEvidence],
    obs: &ObserverBatch,
    rendered: &HashMap<usize, String>,
) -> BatchPlan {
    let frames = plan
        .frames
        .iter()
        .map(|frame| {
            let idx = frame.frame_index;
            let ev = evs
                .iter()
                .find(|e| e.frame_index == idx)
                .cloned()
                .unwrap_or_default();
            let time_cue = obs
                .frame(idx)
                .map(|f| f.time_cue.clone())
                .unwrap_or_default();
            BatchFrame {
                frame_index: idx,
                scene_id: frame.scene_id.clone(),
                event_id: frame.event_id.clone(),
                frame_role: frame.frame_role.clone(),
                core_message: frame.core_message.clone(),
                location: if ev.location.trim().is_empty() {
                    obs.frame(idx)
                        .map(|f| f.location_cue.clone())
                        .unwrap_or_default()
                } else {
                    ev.location.clone()
                },
                time_cue,
                characters: frame
                    .characters
                    .iter()
                    .map(|c| BatchCharacter {
                        // entity_id rỗng khi chưa resolve; display_name giữ handle để
                        // rolling state dựng track `handle:<key>` (không dùng tên làm danh tính).
                        entity_id: c.entity_id.clone(),
                        display_name: if c.display_name.trim().is_empty() {
                            c.handle.clone()
                        } else {
                            c.display_name.clone()
                        },
                        handle: c.handle.clone(),
                        presence: c.presence.clone(),
                    })
                    .filter(|c| !c.entity_id.is_empty() || !c.display_name.is_empty())
                    .collect(),
                dialogues: frame
                    .dialogues
                    .iter()
                    .map(|d| BatchDialogue {
                        ocr_id: d.ocr_id.clone(),
                        // rolling_state tự dựng `handle:<key>` từ handle — không truyền
                        // track id dạng "handle:…" vào đây để tránh lồng khoá.
                        speaker_id: if d.speaker_entity_id.is_empty() {
                            d.speaker_handle.clone()
                        } else {
                            d.speaker_entity_id.clone()
                        },
                        listener_id: if d.listener_entity_id.is_empty() {
                            d.listener_handle.clone()
                        } else {
                            d.listener_entity_id.clone()
                        },
                        kind: ev
                            .ocr_typed
                            .get(d.ocr_index)
                            .map(|o| o.kind.clone())
                            .unwrap_or_else(|| d.dialogue_type.clone()),
                        text: ev
                            .ocr_typed
                            .get(d.ocr_index)
                            .map(|o| o.preferred_text().to_string())
                            .unwrap_or_default(),
                        speaker_handle: d.speaker_handle.clone(),
                    })
                    .collect(),
                narration: rendered.get(&idx).cloned().unwrap_or_default(),
            }
        })
        .collect();
    let update = &plan.state_update;
    BatchPlan {
        frames,
        state_update: BatchStateUpdate {
            active_scene_id: update.active_scene_id.clone(),
            active_event_id: update.active_event_id.clone(),
            narrative_progress: update.narrative_progress.clone(),
            character_updates: update
                .character_updates
                .iter()
                .map(|c| BatchCharacterUpdate {
                    entity_id: c.entity_id.clone(),
                    appearance_state: c.appearance_state.clone(),
                    location: c.location.clone(),
                    status: c.status.clone(),
                })
                .collect(),
            events_opened: update.events_opened.clone(),
            events_resolved: update.events_resolved.clone(),
            alias_additions: update.alias_additions.clone(),
        },
    }
}

// ═══════════════════════════ Prompt builders ═══════════════════════════

fn ocr_prompt_block(evs: &[FrameEvidence], batch: &[usize]) -> String {
    let mut out = String::new();
    for (pos, ev) in evs.iter().enumerate() {
        let idx = batch[pos];
        out.push_str(&format!("### FRAME {idx}\n"));
        if ev.visual_event.trim().is_empty() {
            out.push_str("visual_event: (trống)\n");
        } else {
            out.push_str(&format!(
                "visual_event: {}\n",
                cap_text(&ev.visual_event, 300)
            ));
        }
        if ev.ocr_typed.is_empty() {
            out.push_str("OCR: (không có)\n");
            continue;
        }
        out.push_str("OCR (nguyên văn, index bất biến):\n");
        for (i, item) in ev.ocr_typed.iter().enumerate() {
            let text = item.preferred_text().trim();
            if text.is_empty() {
                continue;
            }
            out.push_str(&format!(" [{}] {} | {}\n", ocr_id(idx, i), item.kind, text));
        }
    }
    out
}

fn observer_user_prompt(evs: &[FrameEvidence], batch: &[usize]) -> String {
    let list = batch
        .iter()
        .map(|i| format!("FRAME {i} → frame_index {i}"))
        .collect::<Vec<_>>()
        .join(", ");
    let mut ocr = String::new();
    for (pos, ev) in evs.iter().enumerate() {
        let idx = batch[pos];
        ocr.push_str(&format!("\n### FRAME {idx}\n"));
        for (i, item) in ev.ocr_typed.iter().enumerate() {
            let text = item.preferred_text().trim();
            if text.is_empty() {
                continue;
            }
            ocr.push_str(&format!(
                " [{id}] kind={kind} | {text}\n",
                id = ocr_id(idx, i),
                kind = item.kind
            ));
        }
    }
    format!(
        "Bạn nhận {n} ảnh theo đúng thứ tự: {list}.\n\
         Với mỗi frame trả ĐÚNG một mục trong `frames`, đúng `frame_index`. \
         Chép danh sách OCR bên dưới NGUYÊN VĂN, đúng thứ tự, đúng số lần (mỗi lần xuất hiện là một mục, kể cả hai bong bóng trùng chữ), \
         điền ocr_id/index/kind/text_class/bubble_tail_to/bubble_position/read_order/confidence.\n\
         Không gán tên, không gán người nói. Chỉ mô tả điều nhìn thấy.\n\
         OCR đã trích sẵn (nguồn chữ chính xác):{ocr}",
        n = evs.len(),
        list = list,
        ocr = ocr
    )
}

fn director_user_prompt(
    ctx: &Ctx,
    reg: &EntityRegistry,
    state: &RollingStoryState,
    obs_json: &str,
    ocr_block: &str,
    scene_ids: &[String],
    batch: &[usize],
) -> String {
    let mapping = batch
        .iter()
        .zip(scene_ids.iter())
        .map(|(f, s)| format!("F{f}={s}"))
        .collect::<Vec<_>>()
        .join(", ");
    format!(
        "=== STORY ART CANON ===\n{canon}\n\n\
         === CHARACTER BIBLE ===\n{bible}\n\n\
         === TÓM TẮT TRUYỆN ===\n{summary}\n\n\
         === DANH BẠ ENTITY (id + tên dài + bí danh) ===\n{glossary}\n\n\
         === TRẠNG THÁI TRUYỆN TÍCH LUỸ (từ các lô trước) ===\n{rolling}\n\n\
         === QUAN SÁT ẢNH (Observer) ===\n{obs}\n\n\
         === FRAME → SCENE ĐÃ CHỐT ===\n{mapping}\n\n\
         === OCR TỪNG FRAME ===\n{ocr}\n\
         === NHIỆM VỤ: STORY DIRECTOR ===\n\
         Bạn là Story Director. Trả đúng MỘT JSON, mỗi frame trong lô đúng một mục `frames`. KHÔNG thêm văn bản ngoài JSON.\n\
         Với mỗi frame:\n\
         - frame_id=\"F<frame_index>\", frame_index đúng số, scene_id dùng đúng scene đã chốt, event_id tự đặt (EV_…) cho sự kiện đang diễn ra.\n\
         - frame_role MỘT trong: ESTABLISHING, DIALOGUE, ACTION, REACTION, TRANSITION, REVEAL, CLIMAX, COMEDY, CONTINUATION, SILENT.\n\
         - core_message: một câu nêu Ý NGHĨA/diễn biến của frame (không phải caption tư thế, không chép thoại).\n\
         - new_information[]: thông tin MỚI frame này truyền tải (0-3 gạch đầu dòng, không trùng core_message); rỗng nếu không có gì mới.\n\
         - characters: mỗi người trong khung, entity_id LẤY ĐÚNG từ DANH BẠ (không bịa), display_name đúng tên dài, ref_id = ref_id của Observer, presence full|partial|offscreen|mentioned, role_in_frame ngắn. Người chưa biết tên: entity_id=\"\" + display_name = mô tả vai (ví dụ \"người râu bạc\"), KHÔNG bỏ khỏi danh sách.\n\
         - dialogues: MỌI OCR kind dialogue/inner_thought phải có đúng một entry, đúng ocr_id \"F<frame>:<index>\", type giữ nguyên kind. speaker_id = entity_id từ DANH BẠ nếu đủ bằng chứng, ngược lại \"\". listener_id nếu suy được. speaker_ref = ref_id Observer của người nói (nếu có). speaker_presence in_frame|partial|offscreen|unknown. speaker_evidence CHỈ một trong: bubble_tail (đuôi bubble chỉ đúng người), explicit_name (tên gọi rõ trong/ngoài thoại), vocative_cross (2 người gọi tên nhau), carry (trạng thái/ngoại hình đã xác nhận từ lô trước), context (yếu, giữ speaker_id rỗng), none. confidence 0..1.\n\
         - narrative_plan: mode (NONE|SHORT|NORMAL|DIALOGUE_ONLY|BRIDGE|EMPHASIS — ĐỘC LẬP với frame_role; CONTINUATION không mặc định là NONE), focus, tempo, emotion, continuity, has_new_information (true/false), must_include[], must_avoid[], silence_reason (BẮT BUỘC khi mode NONE/DIALOGUE_ONLY, nêu rõ thông tin đã nằm ở đâu).\n\
         - intent + intent_evidence[] CHỈ khi có bằng chứng OCR id cụ thể; không có thì để rỗng.\n\
         QUY TẮC NGƯỜI NÓI: tên được nhắc trong lời thoại là người ĐƯỢC gọi (listener), KHÔNG phải người nói — trừ khi câu văn nói rõ người đó đang nói. Không gán người nói cho caption/location/sfx/system. Chưa đủ căn cứ thì để speaker_id rỗng + speaker_handle (vai chung) + speaker_evidence context.\n\
         state_update: active_scene_id, active_event_id, narrative_progress (1-2 câu), character_updates[] (appearance_state/location/status), events_opened[] {{event_id,scene_id,summary}}, events_resolved[] (event_id), alias_additions[] CHỈ khi bí danh xuất hiện nguyên văn trong một OCR id cụ thể (kèm evidence_ocr_id).\n\
         JSON schema:\n\
         {{\"frames\":[{{\"frame_id\":\"F0\",\"frame_index\":0,\"scene_id\":\"S1\",\"event_id\":\"EV_S1\",\"frame_role\":\"DIALOGUE\",\"core_message\":\"\",\"new_information\":[],\"intent\":\"\",\"intent_evidence\":[],\"characters\":[{{\"entity_id\":\"\",\"display_name\":\"\",\"ref_id\":\"v1\",\"presence\":\"full\",\"role_in_frame\":\"\"}}],\"dialogues\":[{{\"ocr_id\":\"F0:0\",\"type\":\"dialogue\",\"speaker_id\":\"\",\"listener_id\":\"\",\"speaker_ref\":\"v1\",\"listener_ref\":\"\",\"speaker_handle\":\"\",\"speaker_presence\":\"in_frame\",\"speaker_evidence\":\"bubble_tail\",\"confidence\":0.0}}],\"narrative_plan\":{{\"mode\":\"SHORT\",\"focus\":\"\",\"tempo\":\"\",\"emotion\":\"\",\"continuity\":\"\",\"has_new_information\":true,\"must_include\":[],\"must_avoid\":[],\"silence_reason\":null}}}}],\"state_update\":{{\"active_scene_id\":\"S1\",\"active_event_id\":\"EV_S1\",\"narrative_progress\":\"\",\"character_updates\":[],\"events_opened\":[{{\"event_id\":\"EV_S1\",\"scene_id\":\"S1\",\"summary\":\"\"}}],\"events_resolved\":[],\"alias_additions\":[]}}}}",
        canon = ctx.canon,
        bible = ctx.bible,
        summary = ctx.summary,
        glossary = reg.glossary_block(1200),
        rolling = state.prompt_block(reg, 1800),
        obs = obs_json,
        mapping = mapping,
        ocr = ocr_block
    )
}

fn evidence_from_scene(scene: &Value, idx: usize) -> FrameEvidence {
    let ev = scene
        .get("pipeline_state")
        .and_then(|p| p.get("narration"))
        .and_then(|n| n.get("evidence"));
    let mut fe = ev
        .and_then(|e| serde_json::from_value::<FrameEvidence>(e.clone()).ok())
        .unwrap_or_default();
    if fe.ocr_typed.is_empty() {
        if let Some(arr) = ev
            .and_then(|e| e.get("ocr_typed"))
            .and_then(|v| v.as_array())
        {
            fe.ocr_typed = arr
                .iter()
                .filter_map(|o| serde_json::from_value::<OcrItem>(o.clone()).ok())
                .collect();
        }
    }
    if fe.visual_event.trim().is_empty() {
        fe.visual_event = ev
            .and_then(|e| e.get("visual_event"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
    }
    if fe.location.trim().is_empty() {
        fe.location = ev
            .and_then(|e| e.get("location"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
    }
    if fe.emotion.trim().is_empty() {
        fe.emotion = ev
            .and_then(|e| e.get("emotion"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
    }
    fe.frame_index = idx;
    fe.speaker_meta.clear();
    fe
}

// ═══════════ Trace artifacts (SPEC §6, §6.1, §6.2) ═══════════
//
// Layout: test_output/runs/<run_id>/… — raw response của từng Call, plan đã
// resolve, prompt Writer, output renderer, state trước/sau, timing, audit,
// comparison. Tuyệt đối không ghi api_key/token: chỉ provider_id + model.

const TRACE_SCHEMA: &str = "threecall_trace/v2.1";

fn ms_since(start: Instant) -> u64 {
    start.elapsed().as_millis() as u64
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    format!("{:x}", hasher.finalize())
}

/// `yyyyMMdd_HHmmss` UTC (crate không có chrono).
fn utc_stamp() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64;
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}{month:02}{day:02}_{:02}{:02}{:02}",
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    )
}

/// Hinnant `civil_from_days`: số ngày từ 1970-01-01 → (year, month, day).
fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let year = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if month <= 2 { year + 1 } else { year }, month, day)
}

fn sanitize_id(raw: &str, cap: usize) -> String {
    let mut out = String::new();
    for ch in raw.chars() {
        if out.chars().count() >= cap {
            break;
        }
        if ch.is_alphanumeric() {
            // Giữ chữ Unicode (tên truyện tiếng Việt) nhưng loại ký tự path/điều khiển.
            for lower in ch.to_lowercase() {
                out.push(lower);
            }
        } else if !out.ends_with('-') && !out.is_empty() {
            out.push('-');
        }
    }
    out.trim_matches('-').to_string()
}

fn write_json<T: Serialize + ?Sized>(path: &Path, value: &T) -> Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(path, serde_json::to_vec_pretty(value)?)?;
    Ok(())
}

fn write_text(path: &Path, text: &str) -> Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(path, text)?;
    Ok(())
}

fn git_commit() -> String {
    std::process::Command::new("git")
        .args(["rev-parse", "--short", "HEAD"])
        .current_dir(repo_root())
        .output()
        .ok()
        .filter(|output| output.status.success())
        .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
        .unwrap_or_default()
}

struct RunPaths {
    root: PathBuf,
}

impl RunPaths {
    fn batch(&self, batch_id: &str) -> PathBuf {
        self.root.join("batches").join(batch_id)
    }
}

// ── Audit nội bộ (tất định, không cần chạy python; cùng định nghĩa với
//    tools/audit_threecall.py để artifact tự mô tả chất lượng) ─────────────

fn audit_norm(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Chuẩn hoá so khớp quote: chỉ chữ/số, lowercase (giữ dấu tiếng Việt).
fn audit_key(text: &str) -> String {
    text.chars()
        .filter(|c| c.is_alphanumeric())
        .flat_map(|c| c.to_lowercase())
        .collect()
}

/// Tách lời thoại trong ngoặc kép ASCII do renderer xuất ra.
fn audit_quotes(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut current = String::new();
    let mut inside = false;
    for ch in text.chars() {
        match ch {
            '"' => {
                if inside {
                    let quote = audit_norm(&current);
                    if !quote.is_empty() {
                        out.push(quote);
                    }
                    current.clear();
                    inside = false;
                } else {
                    inside = true;
                }
            }
            _ if inside => current.push(ch),
            _ => {}
        }
    }
    out
}

fn speech_ocr_indexes(ev: &FrameEvidence) -> Vec<usize> {
    ev.ocr_typed
        .iter()
        .enumerate()
        .filter(|(_, item)| is_speech_kind(&item.kind) && has_alnum(item.preferred_text()))
        .map(|(index, _)| index)
        .collect()
}

fn evidence_trace(ev: &FrameEvidence) -> Value {
    json!({
        "frame_index": ev.frame_index,
        "visual_event": ev.visual_event,
        "location": ev.location,
        "emotion": ev.emotion,
        "scene_transition": ev.scene_transition,
        "ocr": ev.ocr_typed.iter().enumerate().map(|(index, item)| json!({
            "index": index,
            "ocr_id": ocr_id(ev.frame_index, index),
            "kind": item.kind,
            "text": item.text,
            "translated_vi": item.translated_vi,
            "speaker_id": item.speaker_id,
        })).collect::<Vec<_>>(),
    })
}

fn stage_status_from_str(raw: &str) -> StageStatus {
    match raw.trim() {
        "failed" => StageStatus::Failed,
        "degraded" => StageStatus::Degraded,
        _ => StageStatus::Success,
    }
}

fn worst_stage(batches: &[Value], stage: &str) -> StageStatus {
    batches.iter().fold(StageStatus::Success, |worst, batch| {
        worst.merge(stage_status_from_str(
            batch["stages"][stage].as_str().unwrap_or("success"),
        ))
    })
}

/// Provider fallback không được để batch SUCCESS (SPEC §6.2/§28):
/// hạ stage xuống tối thiểu DEGRADED, giữ nguyên nếu đã FAILED.
fn stage_with_provider_fallback(stage: StageStatus, fallbacks: usize) -> StageStatus {
    if fallbacks > 0 {
        stage.merge(StageStatus::Degraded)
    } else {
        stage
    }
}

fn counts_line(map: &HashMap<String, usize>) -> String {
    let mut pairs: Vec<(&String, &usize)> = map.iter().collect();
    pairs.sort_by(|a, b| a.0.cmp(b.0));
    pairs
        .iter()
        .map(|(key, value)| format!("{key}={value}"))
        .collect::<Vec<_>>()
        .join(", ")
}

fn counts_json(map: &HashMap<String, usize>) -> Value {
    let mut pairs: Vec<(&String, &usize)> = map.iter().collect();
    pairs.sort_by(|a, b| a.0.cmp(b.0));
    let mut out = serde_json::Map::new();
    for (key, value) in pairs {
        out.insert(key.clone(), json!(value));
    }
    Value::Object(out)
}

/// Tổng hợp audit cấp run, cộng dồn trong lúc render.
#[derive(Default)]
struct AuditAccum {
    frames_expected: usize,
    frames_output: usize,
    quotes: usize,
    missing: usize,
    duplicate: usize,
    order_bad: Vec<usize>,
    speech_expected: usize,
    speech_unrendered: usize,
    silent_with_speech: Vec<usize>,
    dispositions: HashMap<String, usize>,
    dialogue_types: HashMap<String, usize>,
    dialogues: usize,
    dialogues_with_track: usize,
    dialogues_with_entity: usize,
    dialogues_with_handle: usize,
    unresolved_speakers: usize,
    frames_with_visual: usize,
    frames_with_track: usize,
    frames_with_named: usize,
    /// track_id → có entity hay không (để đếm track chưa resolve theo track, không theo lần thấy).
    tracks: HashMap<String, bool>,
    silent_frames: usize,
    emergency_frames: usize,
    backfill_frames: usize,
    prose_dropped_frames: usize,
    stage_counts: HashMap<String, usize>,
    failed_batches: usize,
    degraded_batches: usize,
}

impl AuditAccum {
    #[allow(clippy::too_many_arguments)]
    fn observe_frame(
        &mut self,
        ev: &FrameEvidence,
        frame: &ResolvedFrame,
        rendered: &beats::Rendered,
        stage: StageStatus,
        emergency: bool,
        backfill: bool,
        prose_dropped: bool,
    ) {
        let idx = ev.frame_index;
        self.frames_output += 1;
        *self
            .stage_counts
            .entry(stage.as_str().to_string())
            .or_default() += 1;

        let expected: Vec<(usize, String)> = speech_ocr_indexes(ev)
            .into_iter()
            .map(|index| (index, audit_norm(ev.ocr_typed[index].preferred_text())))
            .collect();
        self.speech_expected += expected.len();
        let keys: Vec<String> = expected.iter().map(|(_, text)| audit_key(text)).collect();
        let quotes = audit_quotes(&rendered.text);
        self.quotes += quotes.len();
        let mut used = vec![false; expected.len()];
        let mut positions: Vec<usize> = Vec::new();
        for quote in &quotes {
            let key = audit_key(quote);
            match keys
                .iter()
                .enumerate()
                .position(|(pos, candidate)| !used[pos] && candidate == &key)
            {
                Some(pos) => {
                    used[pos] = true;
                    positions.push(expected[pos].0);
                }
                // Cùng nội dung đã dùng hết → quote lặp (trùng nguồn).
                None if keys.iter().any(|candidate| candidate == &key) => self.duplicate += 1,
                None => self.missing += 1,
            }
        }
        for (pos, _) in expected.iter().enumerate() {
            if !used[pos] {
                self.missing += 1;
                self.speech_unrendered += 1;
            }
        }
        let mut sorted = positions.clone();
        sorted.sort_unstable();
        if positions != sorted {
            self.order_bad.push(idx);
        }
        if rendered.text.trim().is_empty() {
            self.silent_frames += 1;
            if !expected.is_empty() {
                self.silent_with_speech.push(idx);
            }
        }
        for disposition in &rendered.ocr_dispositions {
            *self
                .dispositions
                .entry(disposition.disposition.clone())
                .or_default() += 1;
        }

        for character in &frame.characters {
            if matches!(character.presence.as_str(), "in_frame" | "partial") {
                self.frames_with_visual += 1;
                break;
            }
        }
        if !frame.characters.is_empty() {
            self.frames_with_track += 1;
            if frame
                .characters
                .iter()
                .any(|character| !character.entity_id.is_empty())
            {
                self.frames_with_named += 1;
            }
        }
        for character in &frame.characters {
            if !character.track_id.is_empty() {
                self.tracks
                    .entry(character.track_id.clone())
                    .and_modify(|has_entity| *has_entity |= !character.entity_id.is_empty())
                    .or_insert(!character.entity_id.is_empty());
            }
        }
        for dialogue in &frame.dialogues {
            self.dialogues += 1;
            *self
                .dialogue_types
                .entry(dialogue.dialogue_type.clone())
                .or_default() += 1;
            if !dialogue.speaker_track_id.is_empty() {
                self.dialogues_with_track += 1;
            }
            if !dialogue.speaker_entity_id.is_empty() {
                self.dialogues_with_entity += 1;
            }
            if !dialogue.speaker_handle.is_empty() {
                self.dialogues_with_handle += 1;
            }
            if dialogue.resolution_status == "unresolved" {
                self.unresolved_speakers += 1;
            }
        }

        if emergency {
            self.emergency_frames += 1;
        }
        if backfill {
            self.backfill_frames += 1;
        }
        if prose_dropped {
            self.prose_dropped_frames += 1;
        }
    }

    fn metrics(&self) -> Value {
        json!({
            "frames_expected": self.frames_expected,
            "frames_output": self.frames_output,
            "quotes": self.quotes,
            "missing": self.missing,
            "duplicate": self.duplicate,
            "order_bad": self.order_bad,
            "speech_expected": self.speech_expected,
            "speech_unrendered": self.speech_unrendered,
            "silent_with_speech": self.silent_with_speech,
            "dispositions": counts_json(&self.dispositions),
            "dialogue_types": counts_json(&self.dialogue_types),
            "identity": {
                "frames_with_visual": self.frames_with_visual,
                "frames_with_track": self.frames_with_track,
                "frames_with_named": self.frames_with_named,
                "tracks": self.tracks.len(),
                "tracks_unresolved": self.tracks.values().filter(|has_entity| !**has_entity).count(),
            },
            "speaker": {
                "dialogues": self.dialogues,
                "with_track": self.dialogues_with_track,
                "with_entity": self.dialogues_with_entity,
                "with_handle": self.dialogues_with_handle,
                "unresolved": self.unresolved_speakers,
            },
            "renderer": {
                "silent_frames": self.silent_frames,
                "emergency_frames": self.emergency_frames,
                "backfill_frames": self.backfill_frames,
                "prose_dropped_frames": self.prose_dropped_frames,
            },
            "stages": counts_json(&self.stage_counts),
            "batches": {"failed": self.failed_batches, "degraded": self.degraded_batches},
        })
    }
}

/// Kết quả audit tất định + lý do. Không tuyên bố "đúng nội dung" khi không có
/// ground truth ảnh: chỉ kiểm tính toàn vẹn quote/OCR/frame.
fn audit_verdict(accum: &AuditAccum) -> (StageStatus, Vec<String>) {
    let mut reasons: Vec<String> = Vec::new();
    if accum.frames_output != accum.frames_expected {
        reasons.push(format!(
            "frames_output {} != frames_expected {}",
            accum.frames_output, accum.frames_expected
        ));
    }
    if accum.missing > 0 {
        reasons.push(format!("missing OCR/quote: {}", accum.missing));
    }
    if accum.duplicate > 0 {
        reasons.push(format!("duplicate quote: {}", accum.duplicate));
    }
    if !accum.order_bad.is_empty() {
        reasons.push(format!("quote sai thứ tự: {:?}", accum.order_bad));
    }
    if accum.failed_batches > 0 {
        reasons.push(format!("batch FAILED: {}", accum.failed_batches));
    }
    if !reasons.is_empty() {
        return (StageStatus::Failed, reasons);
    }
    if accum.degraded_batches > 0
        || accum.emergency_frames > 0
        || accum.backfill_frames > 0
        || accum.prose_dropped_frames > 0
    {
        reasons.push(format!(
            "degraded_batches={} emergency_frames={} backfill_frames={} prose_dropped_frames={}",
            accum.degraded_batches,
            accum.emergency_frames,
            accum.backfill_frames,
            accum.prose_dropped_frames
        ));
        return (StageStatus::Degraded, reasons);
    }
    (StageStatus::Success, reasons)
}

/// Metrics văn bản của một artifact cũ (để so sánh với run hiện tại).
fn artifact_text_metrics(frames: &[Value]) -> Value {
    let mut quotes = 0usize;
    let mut prose_frames = 0usize;
    let mut named_frames = 0usize;
    for frame in frames {
        let text = frame["text"].as_str().unwrap_or("");
        quotes += audit_quotes(text).len();
        let prose = frame["prose"].as_str().unwrap_or("").trim();
        if !prose.is_empty() {
            prose_frames += 1;
        }
        let named = frame["dialogues"]
            .as_array()
            .map(|dialogues| {
                dialogues.iter().any(|dialogue| {
                    dialogue["speaker_status"] == "confirmed"
                        && !dialogue["speaker_name"]
                            .as_str()
                            .unwrap_or("")
                            .trim()
                            .is_empty()
                })
            })
            .unwrap_or_else(|| {
                frame["speakers"]
                    .as_array()
                    .map(|speakers| {
                        speakers.iter().any(|speaker| {
                            speaker["status"] == "confirmed"
                                && !speaker["name"].as_str().unwrap_or("").trim().is_empty()
                        })
                    })
                    .unwrap_or(false)
            });
        if named {
            named_frames += 1;
        }
    }
    json!({
        "frames": frames.len(),
        "quotes": quotes,
        "prose_frames": prose_frames,
        "frames_named": named_frames,
    })
}

fn comparison_value(
    baseline_path: &Path,
    baseline: Option<&Value>,
    current: &AuditAccum,
    current_frames_named: usize,
) -> Value {
    let current_metrics = json!({
        "frames": current.frames_output,
        "quotes": current.quotes,
        "prose_frames": current.frames_output.saturating_sub(current.silent_frames),
        "frames_named": current_frames_named,
        "missing": current.missing,
        "duplicate": current.duplicate,
    });
    let Some(baseline) = baseline else {
        return json!({
            "status": "no_baseline",
            "baseline_path": baseline_path.display().to_string(),
            "note": "không tìm thấy artifact baseline để so sánh",
            "current": current_metrics,
        });
    };
    let baseline_frames = baseline["frames"].as_array().cloned().unwrap_or_default();
    let baseline_metrics = artifact_text_metrics(&baseline_frames);
    let delta = json!({
        "frames": current_metrics["frames"].as_u64().unwrap_or(0) as i64 - baseline_metrics["frames"].as_u64().unwrap_or(0) as i64,
        "quotes": current.quotes as i64 - baseline_metrics["quotes"].as_u64().unwrap_or(0) as i64,
        "frames_named": current_frames_named as i64 - baseline_metrics["frames_named"].as_u64().unwrap_or(0) as i64,
    });
    json!({
        "status": "compared",
        "baseline_path": baseline_path.display().to_string(),
        "baseline_meta": baseline.get("meta").cloned().unwrap_or(Value::Null),
        "current": current_metrics,
        "baseline": baseline_metrics,
        "delta": delta,
        "note": "baseline chỉ so sánh số liệu văn bản; danh tính/speaker không có ground truth ảnh",
    })
}

// ═══════════════════════════ Main ═══════════════════════════

#[derive(Default)]
struct Ctx {
    bible: String,
    canon: String,
    summary: String,
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .to_path_buf()
}

fn read_json(path: &Path) -> Result<Value> {
    Ok(serde_json::from_slice(&std::fs::read(path)?)?)
}

/// Một stage AI qua router; đếm số lần router phải ĐỔI TẦNG (fallback).
/// Router không expose số HTTP request của từng lần retry cùng tầng, nên
/// `provider_requests` trong timing là lower bound = call logic + fallback.
async fn call_stage(
    client: &reqwest::Client,
    targets: &[TierTarget],
    messages: &[ChatMessage],
    max_tokens: Option<u32>,
    fallback_total: &Arc<AtomicUsize>,
    correlation: &str,
) -> Result<(String, String, usize)> {
    let before = fallback_total.load(Ordering::Relaxed);
    let on_fallback = |_from: &str, _to: &str, _message: &str| {
        fallback_total.fetch_add(1, Ordering::Relaxed);
    };
    let (content, label) = chat_complete_tiered_with_validator(
        client,
        targets,
        None,
        Duration::from_secs(DEFAULT_TIER_COOLDOWN_SECS),
        messages,
        None,
        180,
        max_tokens,
        |_| Ok(()),
        Some(&on_fallback),
        Some(correlation),
    )
    .await?;
    Ok((
        content,
        label,
        fallback_total.load(Ordering::Relaxed) - before,
    ))
}

async fn harness_stage(
    replay_batch: Option<&Path>,
    stage: &str,
    client: &reqwest::Client,
    target: Option<&TierTarget>,
    messages: &[ChatMessage],
    max_tokens: u32,
) -> Result<(String, String, usize)> {
    if let Some(batch) = replay_batch {
        let trace = read_json(&batch.join(format!("{stage}_raw.json")))?;
        let raw = trace["raw"].as_str().filter(|raw| !raw.trim().is_empty())
            .ok_or_else(|| anyhow::anyhow!("{stage}: trace không có phản hồi"))?;
        return Ok((raw.to_string(), "replay".into(), 0));
    }
    let target = target.ok_or_else(|| anyhow::anyhow!("Thiếu model Narration phù hợp trong Settings"))?;
    let raw = chat_single(
        client, &target.base_url, &target.api_key, &target.model, messages,
        None, Duration::from_secs(75), Some(max_tokens),
    ).await.map_err(|err| anyhow::anyhow!("{stage}: {err}"))?;
    Ok((raw, target.label.clone(), 0))
}

fn harness_target(targets: &[TierTarget]) -> Option<&TierTarget> {
    // The sample has a single attempt and uses the first configured Gemini tier.
    targets.iter().find(|target| {
        let model = target.model.to_ascii_lowercase();
        model.split('/').next_back().is_some_and(|id| id.starts_with("gemini-"))
    })
}

#[tokio::main]
async fn main() -> Result<()> {
    let run_started = Instant::now();
    let mut args = std::env::args().skip(1);
    let mut mk_path = PathBuf::new();
    let mut limit = None;
    let mut model = "gemini-3.8-flash-medium".to_string();
    let mut out_path = repo_root().join("test_output/threecall_v2.json");
    let mut state_out_path = repo_root().join("test_output/threecall_state_v2.json");
    let mut state_in_path: Option<PathBuf> = None;
    let mut baseline_path: Option<PathBuf> = None;
    let mut sheet_start: Option<usize> = None;
    let mut replay_run: Option<PathBuf> = None;
    while let Some(a) = args.next() {
        match a.as_str() {
            "--mk" => mk_path = PathBuf::from(args.next().unwrap()),
            "--limit" => limit = Some(args.next().unwrap().parse::<usize>()?),
            "--model" => model = args.next().unwrap(),
            "--out" => out_path = PathBuf::from(args.next().unwrap()),
            "--state-out" => state_out_path = PathBuf::from(args.next().unwrap()),
            "--state-in" => state_in_path = Some(PathBuf::from(args.next().unwrap())),
            "--baseline" => baseline_path = Some(PathBuf::from(args.next().unwrap())),
            "--sheet-start" => sheet_start = Some(args.next().ok_or_else(|| anyhow::anyhow!("Thiếu --sheet-start"))?.parse()?),
            "--replay-run" => replay_run = Some(PathBuf::from(args.next().ok_or_else(|| anyhow::anyhow!("Thiếu --replay-run"))?)),
            _ => {}
        }
    }
    anyhow::ensure!(!mk_path.as_os_str().is_empty(), "thiếu --mk");
    // Baseline cho comparison.json: đọc TRƯỚC khi ghi artifact mới (mặc định là
    // chính --out của lần chạy trước).
    let baseline_path =
        baseline_path.unwrap_or_else(|| repo_root().join("test_output/threecall_v2.json"));
    let baseline_value: Option<Value> = if baseline_path.exists() {
        read_json(&baseline_path).ok()
    } else {
        None
    };
    // Nguồn dự án phải là đường dẫn tuyệt đối trong manifest để audit không nhầm project.
    let mk_source = std::fs::canonicalize(&mk_path).unwrap_or_else(|_| mk_path.clone());
    let mk_bytes = std::fs::read(&mk_path)?;
    let mk_sha256 = sha256_hex(&mk_bytes);
    let doc: Value = serde_json::from_slice(&mk_bytes)?;
    let story_id = doc["story_id"].as_str().unwrap_or("").to_string();
    let project_id = doc["project_id"].as_str().unwrap_or("").to_string();
    let scenes = doc["chapters"][0]["scenes"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let chapter_index = 0usize;
    anyhow::ensure!(replay_run.is_none() || sheet_start.is_some(), "--replay-run cần --sheet-start");
    let start = sheet_start.unwrap_or(0);
    anyhow::ensure!(sheet_start.is_none() || start < scenes.len(), "Sheet bắt đầu ngoài chương");
    let limit = limit.unwrap_or(if sheet_start.is_some() { 6 } else { 12 });
    let end = start.saturating_add(limit).min(scenes.len());
    let frame_order: Vec<usize> = (start..end).collect();
    let frame_count = frame_order.len();
    let replay_batches = if let Some(root) = &replay_run {
        let manifest = read_json(&root.join("manifest.json"))?;
        anyhow::ensure!(manifest["source"]["mk_sha256"] == mk_sha256, "Trace khác dự án nguồn");
        let mut by_frames = HashMap::new();
        for entry in std::fs::read_dir(root.join("batches"))? {
            let path = entry?.path();
            if !path.join("input.json").is_file() {
                continue;
            }
            let input = read_json(&path.join("input.json"))?;
            let frames: Vec<usize> = serde_json::from_value(input["frames"].clone())?;
            anyhow::ensure!(by_frames.insert(frames, path).is_none(), "Trace trùng batch");
        }
        for chunk in frame_order.chunks(6) {
            anyhow::ensure!(by_frames.contains_key(chunk), "Thiếu trace cho frame {chunk:?}");
        }
        Some(by_frames)
    } else {
        None
    };
    let frame_order_sha256 = sha256_hex(
        frame_order
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(",")
            .as_bytes(),
    );

    let story_slug = {
        let slug = sanitize_id(&story_id, 40);
        if slug.is_empty() {
            "story".to_string()
        } else {
            slug
        }
    };
    let run_id = format!(
        "{story_slug}-ch{chapter_index}-{}-{}",
        utc_stamp(),
        &mk_sha256[..8.min(mk_sha256.len())]
    );
    let run_paths = RunPaths {
        root: repo_root().join("test_output/runs").join(&run_id),
    };
    if let Some(parent) = run_paths.root.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::create_dir_all(&run_paths.root)?;
    write_text(
        &repo_root().join("test_output/latest_run.txt"),
        &format!("{}\n", run_paths.root.display()),
    )?;
    println!("run: {}", run_paths.root.display());

    let settings: GlobalSettings = serde_json::from_slice(&std::fs::read(
        PathBuf::from(std::env::var("APPDATA").unwrap()).join("mk-studio-v2/settings.json"),
    )?)?;
    let ai: AiSettings = settings.ai.clone();
    let legacy_provider = ai.providers.iter().find(|p| p.id == "server_hub_cloud");
    let targets: Vec<TierTarget> = if sheet_start.is_some() {
        resolve_tiers(
            &ai.narration_engine_v2.analyst.tiers, &ai.providers, "", "", "",
        )
    } else {
        let provider = legacy_provider.ok_or_else(|| anyhow::anyhow!("thiếu server_hub_cloud"))?;
        resolve_tiers(
            &[NarrationTier { provider_id: provider.id.clone(), model: model.clone() }],
            &ai.providers, &provider.base_url, &provider.api_key, &ai.models.main_model,
        )
    };
    let sheet_target = harness_target(&targets).filter(|target| {
        ai.narration_engine_v2.analyst.tiers.iter().any(|tier| {
            tier.provider_id == target.provider_id && tier.model.trim() == target.model
        }) && ai.providers.iter().any(|provider| {
            provider.enabled && provider.id == target.provider_id
                && provider.base_url == target.base_url
        })
    });
    if sheet_start.is_some() && replay_batches.is_none() {
        anyhow::ensure!(sheet_target.is_some(), "Settings chưa có tier Gemini cho mẫu giới hạn quota");
    }
    let recorded_targets: Vec<_> = if sheet_start.is_some() {
        sheet_target.filter(|_| replay_batches.is_none()).into_iter().collect()
    } else { targets.iter().collect() };

    // ── Context từ Story Art + bible + Story Memory ──
    let db_file =
        PathBuf::from(std::env::var("APPDATA").unwrap()).join("mk-studio-v2/story_context.db");
    let db = Arc::new(StoryDb::new(&db_file)?);
    let mut ctx = Ctx::default();
    if let Ok(profile) = db.get_story_profile(&story_id) {
        if let Some(pc) = profile
            .project_contexts
            .iter()
            .find(|c| c.project_id == project_id)
        {
            ctx.summary = pc.summary.clone();
        }
        if ctx.summary.trim().is_empty() {
            ctx.summary = profile.summary.clone();
        }
    }
    let chars: Vec<CharacterProfile> = db.list_characters(&story_id).unwrap_or_default();
    let mems: Vec<CharacterMemory> = chars
        .iter()
        .map(|c| CharacterMemory {
            name: c.canonical_name.clone(),
            aliases: c.aliases.clone(),
            gender: c.gender.clone(),
            role: c.role.clone(),
            appearance: c.appearance.clone(),
            speech_style: c.speech_style.clone(),
            description: c.description.clone(),
        })
        .collect();
    ctx.bible = format_character_bible(&mems);

    let mut registry = EntityRegistry::from_character_profiles(&chars);
    if let Ok(full) = db.story_memory_snapshot(&story_id, None, None) {
        ctx.canon = cap_text(&full.render(""), 16000);
        registry.merge_story_memory(&full);
        let mut lines = Vec::new();
        let mut seen: HashSet<String> = HashSet::new();
        for e in full
            .entities
            .iter()
            .filter(|e| e.status == "confirmed" && e.name.trim().chars().count() >= 2)
        {
            let name = e.name.trim().to_string();
            if seen.insert(name.clone()) {
                lines.push(format!(
                    "- {name} | ngoại hình: {}",
                    cap_text(&e.appearance, 90)
                ));
            }
        }
        if !lines.is_empty() {
            ctx.bible.push_str("\n\n=== DANH BẠ TÊN STORY ART ===\n");
            ctx.bible.push_str(&lines.join("\n"));
        }
    }

    // ── State resume ──
    let mut state = RollingStoryState::default();
    let mut resumed = false;
    if let Some(path) = state_in_path.as_ref().filter(|p| p.exists()) {
        let text = std::fs::read_to_string(path)?;
        if let Some(loaded) = RollingStoryState::load_state_file(&text, &mut registry) {
            state = loaded;
            resumed = true;
            println!(
                "state-in: cursor {:?} · tracks {} · scenes {} · aliases {}",
                state.cursor,
                state.character_tracks.len(),
                state.scenes.len(),
                registry
                    .records()
                    .iter()
                    .filter(|r| !r.aliases.is_empty())
                    .count()
            );
        } else {
            println!("state-in: version không khớp, bỏ qua");
        }
    }
    if !resumed {
        let merged = registry.derive_token_suffix_aliases();
        for action in &merged {
            println!("alias: {action}");
        }
    }
    println!(
        "ctx: bible {} · canon {} · summary {} · entities {} · scene_seq {}",
        ctx.bible.chars().count(),
        ctx.canon.chars().count(),
        ctx.summary.chars().count(),
        registry.records().len(),
        state.scenes.len() + 1
    );

    // ── Trace: context.json + manifest.json (SPEC §6) ──
    let glossary_text = registry.glossary_block(1200);
    let glossary_ids: Vec<String> = glossary_text
        .split('[')
        .skip(1)
        .filter_map(|part| part.split(']').next())
        .map(str::trim)
        .filter(|id| !id.is_empty())
        .map(str::to_string)
        .collect();
    let mut role_values: Vec<String> = registry
        .records()
        .iter()
        .map(|record| record.role.trim().to_string())
        .collect();
    role_values.sort();
    role_values.dedup();
    let context_json = json!({
        "run_id": run_id,
        "trace_schema": TRACE_SCHEMA,
        "context": {
            "canon_chars": ctx.canon.chars().count(),
            "bible_chars": ctx.bible.chars().count(),
            "summary_chars": ctx.summary.chars().count(),
            "story_art_cap": 16000,
        },
        "registry": {
            "entities_total": registry.records().len(),
            "entities_with_alias": registry.records().iter().filter(|r| !r.aliases.is_empty()).count(),
            "glossary_cap_chars": 1200,
            "glossary_text": glossary_text,
            "glossary_entity_ids": glossary_ids,
            "glossary_entities_included": glossary_ids.len(),
            "glossary_truncated": glossary_ids.len() < registry.records().iter().filter(|r| !r.display_name.trim().is_empty()).count(),
            "role_values": role_values,
            "note": "`role` của EntityRecord hiện là trạng thái xác minh ở nguồn story_memory; trace chỉ ghi lại giá trị thực tế, không sửa registry.",
        },
        "rolling_state": {
            "resumed": resumed,
        "replay_run": replay_run,
        "sheet_start": sheet_start,
            "state_in": state_in_path.as_ref().map(|p| p.display().to_string()),
            "cursor": state.cursor,
            "scenes": state.scenes.len(),
            "tracks": state.character_tracks.len(),
            "events": state.event_archive.len(),
            "unresolved_events": state.unresolved_events.len(),
        },
        "director_inputs": {
            "rolling_prompt_cap_chars": 1800,
            "glossary_cap_chars": 1200,
            "observer_json_included": true,
            "ocr_block_included": true,
        },
    });
    write_json(&run_paths.root.join("context.json"), &context_json)?;

    let manifest_json = json!({
        "run_id": run_id,
        "trace_schema": TRACE_SCHEMA,
        "app_version": env!("CARGO_PKG_VERSION"),
        "git_commit": git_commit(),
        "started_at_utc": utc_stamp(),
        "source": {
            "mk_path": mk_source.display().to_string(),
            "mk_bytes": mk_bytes.len(),
            "mk_sha256": mk_sha256,
            "story_id": story_id,
            "project_id": project_id,
            "chapter_index": chapter_index,
        },
        "frames": {
            "limit": limit,
            "frame_count": frame_count,
            "frame_order": frame_order,
            "frame_order_sha256": frame_order_sha256,
            "scene_count_total": scenes.len(),
            "chunk_size": 6,
        },
        "provider": {
            "provider_id": recorded_targets.first().map(|target| &target.provider_id),
            "models": recorded_targets.iter().map(|target| &target.model).collect::<Vec<_>>(),
            "labels": recorded_targets.iter().map(|target| &target.label).collect::<Vec<_>>(),
            "tier_count": recorded_targets.len(),
            "api_key_recorded": false,
        },
        "state_in": state_in_path.as_ref().map(|p| p.display().to_string()),
        "resumed": resumed,
        "expectation": {
            "ai_calls_logic": "3 × số lô (observer + planner + writer)",
            "stage_status": "SUCCESS|DEGRADED|FAILED cho từng stage trong timing.json/meta",
        },
    });
    write_json(&run_paths.root.join("manifest.json"), &manifest_json)?;

    let client = reqwest::Client::new();
    let mut out: Vec<Value> = Vec::new();
    let mut t_obs = 0u64;
    let mut t_plan = 0u64;
    let mut t_write = 0u64;
    let mut calls = 0u32;
    let mut confirmed_names = 0usize;
    let mut frames_named = 0usize;
    let mut scene_seq = if sheet_start.is_some() {
        state.active_scene.as_ref()
            .and_then(|scene| scene.scene_id.strip_prefix('S'))
            .and_then(|number| number.parse().ok())
            .unwrap_or(1)
    } else {
        state.scenes.len() + 1
    };
    let mut batches_meta: Vec<Value> = Vec::new();

    // ── Timing + audit + trace accumulators ──
    let context_init_ms = ms_since(run_started);
    let mut t_parse_obs = 0u64;
    let mut t_parse_plan = 0u64;
    let mut t_parse_write = 0u64;
    let mut t_resolve = 0u64;
    let mut t_validate = 0u64;
    let mut t_render = 0u64;
    let mut t_state = 0u64;
    let mut t_batch_total = 0u64;
    let fallback_total = Arc::new(AtomicUsize::new(0));
    let mut provider_requests_lower_bound = 0usize;
    let mut provider_fallback_events = 0usize;
    let mut batch_timings: Vec<Value> = Vec::new();

    let chunks: Vec<Vec<usize>> = frame_order
        .chunks(6)
        .map(|c| c.to_vec())
        .collect();
    let chunk_count = chunks.len();
    // Frame thực sự được xử lý trong run này (bỏ phần đã nằm trước cursor khi resume).
    let resume_cursor = state.cursor;
    let expected_frames: usize = chunks
        .iter()
        .filter(|chunk| {
            !(resume_cursor.is_some() && chunk.iter().all(|f| Some(*f) < resume_cursor))
        })
        .map(Vec::len)
        .sum();
    let mut audit_accum = AuditAccum {
        frames_expected: expected_frames,
        ..Default::default()
    };

    for (batch_no, chunk) in chunks.into_iter().enumerate() {
        let replay_batch = replay_batches.as_ref().map(|batches| batches[&chunk].as_path());
        let batch_started = Instant::now();
        if let Some(cursor) = state.cursor {
            if chunk.iter().all(|f| *f < cursor) {
                println!(
                    "frames {}..{} skip (đã có trong state, cursor {cursor})",
                    chunk[0],
                    chunk.last().unwrap()
                );
                continue;
            }
        }
        let evs: Vec<FrameEvidence> = chunk
            .iter()
            .map(|&i| evidence_from_scene(&scenes[i], i))
            .collect();

        // ===== CALL 1: Observer (ảnh, KHÔNG context) =====
        let batch_id = format!("batch_{batch_no:03}");
        let batch_dir = run_paths.batch(&batch_id);
        let mut observer_prompt = observer_user_prompt(&evs, &chunk);
        let mut images = Vec::new();
        if sheet_start.is_some() {
            let paths: Vec<_> = chunk.iter().map(|&i| PathBuf::from(scenes[i]["image_path"].as_str().unwrap_or(""))).collect();
            let sheet = mk_studio_lib::narration_v2::vision_sheet::build_indexed_sheet(&paths, &format!("{run_id}_{batch_id}"))?;
            std::fs::create_dir_all(&batch_dir)?;
            let sheet_path = batch_dir.join("sheet.jpg");
            std::fs::copy(sheet, &sheet_path)?;
            let slots: Vec<_> = chunk.iter().enumerate().map(|(slot, frame)| json!({
                "index": slot + 1, "hang": slot / 3 + 1, "cot": slot % 3 + 1, "frame_index": frame,
            })).collect();
            write_json(&batch_dir.join("sheet_map.json"), &json!(slots))?;
            observer_prompt.push_str(&format!("\nChỉ có một ảnh lưới 3 cột. Đọc từ trái sang phải, hàng trên trước. Số trên ảnh là số ô, không phải frame_index. Map ô bắt buộc: {}. Ghép diễn biến giữa các ô qua ref; chỉ gán đuôi bong bóng từ chính ô đó, mờ thì để trống.", json!(slots)));
            if replay_batch.is_none() {
                use base64::Engine as _;
                images.push(("image/jpeg".into(), base64::engine::general_purpose::STANDARD.encode(std::fs::read(&sheet_path)?)));
            }
        } else {
            for &i in &chunk {
                let path = scenes[i]["image_path"].as_str().unwrap_or("");
                if let Some(img) = encode_image_base64(path) {
                    images.push(img);
                }
            }
        }
        let obs_msgs = vec![
            ChatMessage::system(analyst::observer_system_prompt_v2()),
            ChatMessage::user_multimodal(observer_prompt, images),
        ];
        let mut batch_warnings: Vec<TraceWarning> = Vec::new();

        let started = Instant::now();
        let (obs_raw, obs_label, obs_fallbacks) = if sheet_start.is_some() {
            harness_stage(replay_batch, "observer", &client, sheet_target, &obs_msgs, 8000).await?
        } else {
            call_stage(
            &client,
            &targets,
            &obs_msgs,
            Some(8000),
            &fallback_total,
            &format!("{run_id}/{batch_id}/observer"),
        )
        .await?
        };
        let observer_ms = ms_since(started);
        t_obs += observer_ms;
        calls += u32::from(replay_batch.is_none());
        provider_fallback_events += obs_fallbacks;
        let parse_started = Instant::now();
        let (mut obs, mut obs_report) = ObserverBatch::parse_report(&obs_raw);
        obs_report.reindexed_frames = obs.anchor(&chunk);
        let observer_parse_ms = ms_since(parse_started);
        t_parse_obs += observer_parse_ms;
        let missing_obs_frames: Vec<usize> = chunk
            .iter()
            .copied()
            .filter(|index| obs.frame(*index).is_none())
            .collect();
        let missing_obs = missing_obs_frames.len();

        if obs_report.parse_failed {
            batch_warnings.push(TraceWarning::batch(
                STAGE_OBSERVER,
                RC_OBSERVER_PARSE_FAILED,
                format!(
                    "không parse được JSON Observer ({} ký tự)",
                    obs_report.raw_chars
                ),
            ));
        }
        for err in &obs_report.malformed_frames {
            batch_warnings.push(TraceWarning::batch(
                STAGE_OBSERVER,
                RC_OBSERVER_FRAME_MALFORMED,
                err.clone(),
            ));
        }
        for idx in &obs_report.reindexed_frames {
            batch_warnings.push(TraceWarning::frame(
                STAGE_OBSERVER,
                RC_OBSERVER_FRAME_REINDEXED,
                *idx,
                "frame_index của Observer không thuộc lô, đã gán lại theo vị trí",
            ));
        }
        for idx in chunk.iter().filter(|i| obs.frame(**i).is_none()) {
            batch_warnings.push(TraceWarning::frame(
                STAGE_OBSERVER,
                RC_OBSERVER_FRAME_MISSING,
                *idx,
                "Observer không trả frame này",
            ));
        }
        let mut empty_obs_frames: Vec<usize> = Vec::new();
        for idx in &chunk {
            if let Some(of) = obs.frame(*idx) {
                if of.characters.is_empty() && of.ocr.is_empty() {
                    empty_obs_frames.push(*idx);
                    batch_warnings.push(TraceWarning::frame(
                        STAGE_OBSERVER,
                        RC_OBSERVER_FRAME_EMPTY,
                        *idx,
                        "Observer trả frame rỗng (không nhân vật, không OCR)",
                    ));
                }
            }
        }
        let observer_stage = if obs_report.parse_failed
            || !obs_report.malformed_frames.is_empty()
            || (obs_report.frames_in_raw == 0 && !chunk.is_empty())
        {
            StageStatus::Failed
        } else if missing_obs > 0
            || !obs_report.reindexed_frames.is_empty()
            || !empty_obs_frames.is_empty()
        {
            StageStatus::Degraded
        } else {
            StageStatus::Success
        };
        // Router phải đổi tầng = chất lượng không do tầng chính tạo ra; batch không
        // được coi là SUCCESS (SPEC §6.2/§28 hidden fallback).
        if obs_fallbacks > 0 {
            batch_warnings.push(TraceWarning::batch(
                STAGE_OBSERVER,
                RC_PROVIDER_FALLBACK,
                format!("router đổi tầng {obs_fallbacks} lần khi gọi Observer"),
            ));
        }
        let observer_stage = stage_with_provider_fallback(observer_stage, obs_fallbacks);
        println!(
            "observer: {} frame / {} ký tự JSON · lô {} frame · {}",
            obs.frames.len(),
            obs_report.raw_chars,
            chunk.len(),
            observer_stage.as_str()
        );

        // Trace Call 1 (raw + parsed) — không có api key trong nội dung.
        write_json(
            &batch_dir.join("observer_raw.json"),
            &json!({
                "run_id": run_id,
                "batch_id": batch_id,
                "model_label": obs_label,
                "chars": obs_raw.chars().count(),
                "elapsed_ms": observer_ms,
                "fallback_events": obs_fallbacks,
                "raw": obs_raw,
            }),
        )?;
        write_json(
            &batch_dir.join("observer_parsed.json"),
            &json!({
                "batch_id": batch_id,
                "frames": obs.frames,
                "report": {
                    "raw_chars": obs_report.raw_chars,
                    "parse_failed": obs_report.parse_failed,
                    "frames_in_raw": obs_report.frames_in_raw,
                    "frames_kept": obs_report.frames_kept,
                    "malformed_frames": obs_report.malformed_frames,
                    "reindexed_frames": obs_report.reindexed_frames,
                    "missing_frames": missing_obs_frames,
                    "empty_frames": empty_obs_frames,
                },
                "stage": observer_stage.as_str(),
            }),
        )?;

        // Scene id tất định trước Call 2 (model dùng lại).
        let allow_first_break = scene_seq > 1 || (sheet_start.is_some() && resumed);
        let scene_ids = derive_scene_ids(&chunk, &evs, &obs, &mut scene_seq, allow_first_break);
        write_json(
            &batch_dir.join("input.json"),
            &json!({
                "run_id": run_id,
                "batch_id": batch_id,
                "frames": chunk,
                "scene_ids": scene_ids,
                "chunk_size": chunk.len(),
                "evidence": evs.iter().map(evidence_trace).collect::<Vec<_>>(),
            }),
        )?;
        let ocr_block = ocr_prompt_block(&evs, &chunk);
        let obs_json = match serde_json::to_string(&obs) {
            Ok(json) => json,
            Err(err) => {
                batch_warnings.push(TraceWarning::batch(
                    STAGE_OBSERVER,
                    RC_OBSERVER_PARSE_FAILED,
                    format!("serialize Observer cho prompt lỗi: {err}"),
                ));
                String::new()
            }
        };

        // ===== CALL 2: Story Director =====
        let plan_user = director_user_prompt(
            &ctx, &registry, &state, &obs_json, &ocr_block, &scene_ids, &chunk,
        );
        let plan_system =
            "Bạn là Story Director cho truyện tranh. Chỉ dùng entity_id/tên dài trong danh bạ, \
                 không bịa danh tính, không suy diễn thiếu bằng chứng. Trả JSON thuần."
                .to_string();
        let plan_msgs = vec![
            ChatMessage::system(plan_system.clone()),
            ChatMessage::user_text(plan_user.clone()),
        ];
        let started = Instant::now();
        let (plan_raw, plan_label, plan_fallbacks) = if sheet_start.is_some() {
            harness_stage(replay_batch, "planner", &client, sheet_target, &plan_msgs, 6000).await?
        } else {
            call_stage(
            &client,
            &targets,
            &plan_msgs,
            Some(6000),
            &fallback_total,
            &format!("{run_id}/{batch_id}/planner"),
        )
        .await?
        };
        let planner_ms = ms_since(started);
        t_plan += planner_ms;
        calls += u32::from(replay_batch.is_none());
        provider_fallback_events += plan_fallbacks;
        let parse_started = Instant::now();
        let (mut plan, plan_report) = DirectorPlan::parse_report(&plan_raw);
        let planner_parse_ms = ms_since(parse_started);
        t_parse_plan += planner_parse_ms;
        // Snapshot TRƯỚC normalize/resolve — planner_parsed phải là raw model, không
        // phải frame đã được dựng lại từ evidence.
        let plan_before = plan.clone();
        write_json(
            &batch_dir.join("planner_raw.json"),
            &json!({
                "run_id": run_id,
                "batch_id": batch_id,
                "model_label": plan_label,
                "chars": plan_raw.chars().count(),
                "elapsed_ms": planner_ms,
                "fallback_events": plan_fallbacks,
                "raw": plan_raw,
            }),
        )?;
        write_json(
            &batch_dir.join("planner_parsed.json"),
            &json!({
                "batch_id": batch_id,
                "frames": plan_before.frames,
                "report": {
                    "raw_chars": plan_report.raw_chars,
                    "frames_in_raw": plan_report.frames_in_raw,
                    "frames_parsed": plan_report.frames_parsed,
                    "parse_failed": plan_report.parse_failed,
                    "errors": plan_report.errors,
                    "repaired_object_closes": plan_report.repaired_object_closes,
                    "repaired_array_closes": plan_report.repaired_array_closes,
                },
            }),
        )?;
        let resolve_started = Instant::now();
        let mut plan_warnings =
            normalize_plan(&mut plan, &evs, &chunk, &scene_ids, &mut obs, &mut registry);
        if plan_report.parse_failed {
            plan_warnings.push(TraceWarning::batch(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_PARSE_FAILED,
                format!(
                    "không parse được JSON Director ({} ký tự)",
                    plan_report.raw_chars
                ),
            ));
        }
        if plan_report.repaired_object_closes + plan_report.repaired_array_closes > 0 {
            plan_warnings.push(TraceWarning::batch(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_JSON_REPAIRED,
                format!(
                    "JSON Director hỏng cấu trúc (thiếu {} `}}`, {} `]` ở ranh giới frame/mảng), đã chèn lại — giữ nguyên nội dung",
                    plan_report.repaired_object_closes, plan_report.repaired_array_closes
                ),
            ));
        }
        for err in &plan_report.errors {
            plan_warnings.push(TraceWarning::batch(
                STAGE_PLANNER_PARSE,
                RC_PLANNER_FRAME_MALFORMED,
                err.clone(),
            ));
        }
        let planner_parse_stage = if plan_report.parse_failed
            || !plan_report.errors.is_empty()
            || plan_warnings
                .iter()
                .any(|w| w.code == RC_PLANNER_FRAME_MISSING)
        {
            StageStatus::Failed
        } else if plan_warnings.iter().any(|w| {
            matches!(
                w.code,
                RC_PLANNER_CORE_FALLBACK
                    | RC_PLANNER_EVENT_ID_DEFAULT
                    | RC_PLANNER_DIALOGUE_ADDED
                    | RC_PLANNER_DIALOGUE_DROPPED
                    | RC_PLANNER_JSON_REPAIRED
            )
        }) {
            StageStatus::Degraded
        } else {
            StageStatus::Success
        };
        if plan_fallbacks > 0 {
            batch_warnings.push(TraceWarning::batch(
                STAGE_PLANNER_PARSE,
                RC_PROVIDER_FALLBACK,
                format!("router đổi tầng {plan_fallbacks} lần khi gọi Story Director"),
            ));
        }
        let planner_parse_stage =
            stage_with_provider_fallback(planner_parse_stage, plan_fallbacks);

        // ===== PRE-WRITER RESOLVER (deterministic, sau Call 2 trước Call 3) =====
        let resolved = resolve_plan(&mut plan, &evs, &chunk, &obs, &state, &registry);
        let resolve_ms = ms_since(resolve_started);
        t_resolve += resolve_ms;
        batch_warnings.extend(plan_warnings);
        batch_warnings.extend(resolved.warnings.iter().cloned());
        write_json(
            &batch_dir.join("planner_resolved.json"),
            &json!({
                "batch_id": batch_id,
                "frames": resolved.frames,
                "warnings": resolved.warnings,
                "stage": resolved.stage.as_str(),
                "elapsed_ms": resolve_ms,
            }),
        )?;

        // SpeakerNote theo từng OCR ID (nguồn duy nhất, từ resolved plan).
        let mut evs = evs;
        for (pos, notes) in speaker_notes(&resolved, &evs, &registry) {
            for note in &notes {
                if note.status == "unknown" {
                    evs[pos].ocr_typed[note.index].speaker_id.clear();
                }
            }
            evs[pos].speaker_meta = notes;
        }

        // ===== CALL 3: Writer V2 (resolved plan + frame_role + rolling state) =====
        let writer_user = serde_json::to_string(&writer_payload(&resolved, &evs, &obs, &state))?;
        let writer_system = WRITER_SYSTEM.to_string();
        let w_msgs = vec![
            ChatMessage::system(writer_system.clone()),
            ChatMessage::user_text(writer_user.clone()),
        ];
        write_json(
            &batch_dir.join("writer_input.json"),
            &json!({
                "batch_id": batch_id,
                "frame_ids": resolved.frames.iter().map(|f| f.frame_id.clone()).collect::<Vec<_>>(),
                "system": writer_system,
                "user": writer_user,
                "system_chars": writer_system.chars().count(),
                "user_chars": writer_user.chars().count(),
            }),
        )?;
        let started = Instant::now();
        let (w_raw, w_label, w_fallbacks) = if sheet_start.is_some() {
            harness_stage(replay_batch, "writer", &client, sheet_target, &w_msgs, 5000).await?
        } else {
            call_stage(
            &client,
            &targets,
            &w_msgs,
            Some(5000),
            &fallback_total,
            &format!("{run_id}/{batch_id}/writer"),
        )
        .await?
        };
        let writer_ms = ms_since(started);
        t_write += writer_ms;
        calls += u32::from(replay_batch.is_none());
        provider_fallback_events += w_fallbacks;

        // Parse + validate KHÔNG nuốt lỗi (SPEC §18): frame rỗng/sai schema/lỗi
        // parse đều có reason code; batch lỗi bị đánh FAILED.
        let parse_started = Instant::now();
        let mut writer_report = beats_writer::parse_response_report(&w_raw);
        let sanitize_warnings = sanitize_writer_beats(&resolved, &evs, &mut writer_report);
        let writer_parse_ms = ms_since(parse_started);
        t_parse_write += writer_parse_ms;
        write_json(
            &batch_dir.join("writer_raw.json"),
            &json!({
                "run_id": run_id,
                "batch_id": batch_id,
                "model_label": w_label,
                "chars": w_raw.chars().count(),
                "elapsed_ms": writer_ms,
                "fallback_events": w_fallbacks,
                "raw": w_raw,
            }),
        )?;
        write_json(
            &batch_dir.join("writer_parsed.json"),
            &json!({
                "batch_id": batch_id,
                "frames": writer_report.frames.iter().map(|frame| json!({
                    "frame_index": frame.frame_index,
                    "beats": serde_json::to_value(&frame.beats)
                        .unwrap_or_else(|err| json!({"serialize_error": err.to_string()})),
                })).collect::<Vec<_>>(),
                "report": {
                    "raw_chars": writer_report.raw_chars,
                    "parse_failed": writer_report.parse_failed,
                    "empty_frames": writer_report.empty_frames,
                    "malformed_frames": writer_report.malformed_frames,
                },
                "elapsed_ms": writer_parse_ms,
            }),
        )?;
        let sanitize_problems = sanitize_warnings.clone();
        batch_warnings.extend(sanitize_warnings);
        let validate_started = Instant::now();
        let mut writer_problems = validate_writer_output(&resolved, &evs, &writer_report);
        writer_problems.extend(sanitize_problems);
        let validate_ms = ms_since(validate_started);
        t_validate += validate_ms;
        batch_warnings.extend(writer_problems.iter().cloned());
        // `writer` = parse/khung frame; `writer_validator` = schema/prose/quote.
        let writer_stage = if writer_problems.iter().any(|w| {
            matches!(
                w.code,
                RC_WRITER_PARSE_FAILED
                    | RC_WRITER_FRAME_MALFORMED
                    | RC_WRITER_FRAME_MISSING
                    | RC_WRITER_FRAME_DUPLICATE
                    | RC_WRITER_FRAME_UNEXPECTED
            )
        }) {
            StageStatus::Failed
        } else {
            StageStatus::Success
        };
        let writer_validator_stage = if writer_problems
            .iter()
            .any(|w| matches!(w.code, RC_WRITER_FRAME_NEEDS_PROSE | RC_WRITER_BEAT_INVALID))
        {
            StageStatus::Failed
        } else if writer_problems.iter().any(|w| {
            matches!(
                w.code,
                RC_WRITER_QUOTE_MISSING
                    | RC_WRITER_QUOTE_ORDER
                    | RC_WRITER_BEAT_STYLE
                    | RC_WRITER_PROSE_FALLBACK
            )
        }) {
            StageStatus::Degraded
        } else {
            StageStatus::Success
        };
        if w_fallbacks > 0 {
            batch_warnings.push(TraceWarning::batch(
                STAGE_WRITER,
                RC_PROVIDER_FALLBACK,
                format!("router đổi tầng {w_fallbacks} lần khi gọi Writer"),
            ));
        }
        let writer_stage = stage_with_provider_fallback(writer_stage, w_fallbacks);
        println!(
            "writer: {} frame parse được · writer {} · validator {} · {} vấn đề",
            writer_report.frames.len(),
            writer_stage.as_str(),
            writer_validator_stage.as_str(),
            writer_problems.len()
        );

        write_json(
            &batch_dir.join("writer_validated.json"),
            &json!({
                "batch_id": batch_id,
                "writer_stage": writer_stage.as_str(),
                "validator_stage": writer_validator_stage.as_str(),
                "needs_prose_frames": resolved
                    .frames
                    .iter()
                    .filter(|frame| frame_needs_prose(frame))
                    .map(|frame| frame.frame_index)
                    .collect::<Vec<_>>(),
                "problems": writer_problems,
                "elapsed_ms": validate_ms,
            }),
        )?;

        // Lọc lặp LỜI KỂ xuyên batch (chỉ prose; quote không bao giờ bị lọc).
        // Mỗi lần xoá đều có warning — không xoá im lặng (SPEC §18/§27).
        let writer_frame_present: HashSet<usize> = writer_report
            .frames
            .iter()
            .map(|fb| fb.frame_index)
            .collect();
        let mut parsed = writer_report.frames;
        let mut repeat_dropped: HashSet<usize> = HashSet::new();
        for fb in parsed.iter_mut() {
            let scene = resolved
                .frame(fb.frame_index)
                .map(|f| f.scene_id.clone())
                .unwrap_or_default();
            let before = fb.beats.len();
            fb.beats.retain(|beat| match beat {
                Beat::Prose { t } => !state.is_narration_repeat(&scene, t),
                Beat::Quote { .. } => true,
            });
            if fb.beats.len() != before {
                let dropped = before - fb.beats.len();
                repeat_dropped.insert(fb.frame_index);
                batch_warnings.push(TraceWarning::frame(
                    STAGE_RENDERER,
                    RC_RENDERER_PROSE_DROPPED,
                    fb.frame_index,
                    format!("bỏ {dropped} câu kể lặp ý với lô trước"),
                ));
            }
        }

        let cfg = RenderConfig {
            max_chars: 240,
            options: RenderOptions {
                preserve_speaker_change: true,
                drop_unlinked_setup_prose: false,
                ..Default::default()
            },
            ..Default::default()
        };
        let render_started = Instant::now();
        let mut rendered_texts: HashMap<usize, String> = HashMap::new();
        let mut renderer_stage = StageStatus::Success;
        let mut batch_emergency = 0usize;
        let mut renderer_trace_frames: Vec<Value> = Vec::new();
        for (pos, ev) in evs.iter().enumerate() {
            let idx = ev.frame_index;
            let Some(resolved_frame) = resolved.frame(idx) else {
                continue;
            };
            let fb = parsed
                .iter()
                .find(|f| f.frame_index == idx)
                .cloned()
                .unwrap_or_else(|| FrameBeats {
                    frame_index: idx,
                    beats: vec![],
                });
            let meta = FramePlanMeta {
                role: Some(resolved_frame.frame_role.clone()),
                scene_id: resolved_frame.scene_id.clone(),
                event_id: resolved_frame.event_id.clone(),
                core_message: resolved_frame.core_message.clone(),
                allow_empty: true,
            };
            let rendered = beats::render_planned(ev, &fb, &meta, &cfg);
            rendered_texts.insert(idx, rendered.text.clone());
            let confirmed: Vec<&SpeakerNote> = ev
                .speaker_meta
                .iter()
                .filter(|n| n.status == "confirmed" && !n.name.trim().is_empty())
                .collect();
            if !confirmed.is_empty() {
                frames_named += 1;
                confirmed_names += confirmed.len();
            }
            let quote_count = rendered.text.matches('"').count() / 2;
            let silent = rendered.text.trim().is_empty();
            // Prose thực sự Writer viết (không gồm nhãn/cue/quote) — audit dùng
            // cho kiểm lặp ý, tránh false positive vì tên người nói.
            let prose_text = fb
                .beats
                .iter()
                .filter_map(|beat| match beat {
                    Beat::Prose { t } => Some(t.trim()),
                    Beat::Quote { .. } => None,
                })
                .filter(|t| !t.is_empty())
                .collect::<Vec<_>>()
                .join(" ");

            // Trạng thái frame = worst của writer problem + renderer data loss.
            let mut frame_status = StageStatus::Success;
            let mut frame_codes: Vec<String> = Vec::new();
            for problem in writer_problems
                .iter()
                .filter(|w| w.frame_index == Some(idx))
            {
                frame_status = frame_status.merge(if writer_code_is_failure(problem.code) {
                    StageStatus::Failed
                } else {
                    StageStatus::Degraded
                });
                push_unique(&mut frame_codes, problem.code);
            }
            let backfilled = rendered
                .warnings
                .iter()
                .any(|w| w.starts_with("thiếu quote index"));
            if backfilled {
                frame_status = frame_status.merge(StageStatus::Degraded);
                push_unique(&mut frame_codes, RC_RENDERER_QUOTE_BACKFILL);
                batch_warnings.push(TraceWarning::frame(
                    STAGE_RENDERER,
                    RC_RENDERER_QUOTE_BACKFILL,
                    idx,
                    "renderer phải bù quote từ OCR (Writer thiếu)",
                ));
            }
            if repeat_dropped.contains(&idx) {
                frame_status = frame_status.merge(StageStatus::Degraded);
                push_unique(&mut frame_codes, RC_RENDERER_PROSE_DROPPED);
            }
            let missing_rendered_prose = frame_needs_prose(resolved_frame) && !rendered.has_prose;
            if missing_rendered_prose {
                frame_status = StageStatus::Failed;
                push_unique(&mut frame_codes, RC_WRITER_FRAME_NEEDS_PROSE);
                batch_warnings.push(TraceWarning::frame(
                    STAGE_RENDERER, RC_WRITER_FRAME_NEEDS_PROSE, idx,
                    "Bản render thiếu lời kể bắt buộc",
                ));
            }
            renderer_stage = renderer_stage.merge(frame_status);

            // Emergency = Writer không trả frame, hoặc frame cần prose mà beats rỗng
            // (renderer chỉ bù quote từ OCR — SPEC §18, không tính là Writer SUCCESS).
            let emergency = !writer_frame_present.contains(&idx)
                || missing_rendered_prose;
            if emergency {
                batch_emergency += 1;
            }
            audit_accum.observe_frame(
                ev,
                resolved_frame,
                &rendered,
                frame_status,
                emergency,
                backfilled,
                repeat_dropped.contains(&idx),
            );
            renderer_trace_frames.push(json!({
                "frame_id": resolved_frame.frame_id,
                "frame_index": idx,
                "stage": frame_status.as_str(),
                "emergency": emergency,
                "writer_frame_present": writer_frame_present.contains(&idx),
                "text": rendered.text,
                "raw_text": rendered.raw_text,
                "tts_text": rendered.tts_text,
                "duration_status": rendered.duration_status,
                "est_ms": rendered.est_ms,
                "warnings": rendered.warnings,
                "ocr_dispositions": rendered.ocr_dispositions,
                "unresolved_speakers": rendered.unresolved_speakers,
                "speaker_metadata_coverage": rendered.speaker_metadata_coverage,
                "spoken_label_coverage": rendered.spoken_label_coverage,
                "speaker_change_label_coverage": rendered.speaker_change_label_coverage,
                "writer_beats": serde_json::to_value(&fb.beats)
                    .unwrap_or_else(|err| json!({"serialize_error": err.to_string()})),
            }));

            let mut frame_warnings: Vec<String> = resolved_frame
                .warnings
                .iter()
                .map(TraceWarning::line)
                .collect();
            frame_warnings.extend(rendered.warnings.iter().cloned());
            let legacy_plan = legacy_plan_value(resolved_frame, ev, &registry);
            let resolved_value = serde_json::to_value(resolved_frame)
                .unwrap_or_else(|err| json!({"serialize_error": err.to_string()}));
            out.push(json!({
                "frame_index": idx,
                "frame_id": resolved_frame.frame_id,
                "batch_id": batch_id,
                "text": rendered.text,
                "raw_text": rendered.raw_text,
                "tts_text": rendered.tts_text,
                "writer_beats": serde_json::to_value(&fb.beats)
                    .unwrap_or_else(|err| json!({"serialize_error": err.to_string()})),
                "tracks": resolved_frame.characters.iter().map(|c| json!({
                    "track_id": c.track_id,
                    "entity_id": c.entity_id,
                    "display_name": c.display_name,
                    "handle": c.handle,
                    "identity_status": c.identity_status,
                    "presence": c.presence,
                })).collect::<Vec<_>>(),
                "speakers": ev.speaker_meta.iter().map(|n| json!({
                    "index": n.index,
                    "name": if n.status == "confirmed" { n.name.clone() } else { String::new() },
                    "handle": if n.status == "confirmed" { String::new() } else { n.name.clone() },
                    "status": n.status,
                    "source": n.source,
                    "char_id": n.char_id,
                })).collect::<Vec<_>>(),
                "plan": legacy_plan,
                "resolved_plan": resolved_value,
                "stage": frame_status.as_str(),
                "silent": silent,
                "frame_role": resolved_frame.frame_role,
                "scene_id": resolved_frame.scene_id,
                "event_id": resolved_frame.event_id,
                "core_message": resolved_frame.core_message,
                "new_information": resolved_frame.new_information,
                "narrative_plan": resolved_frame.narrative_plan,
                "intent": resolved_frame.intent,
                "characters": resolved_frame.characters.iter().map(|c| json!({
                    "entity_id": c.entity_id,
                    "display_name": c.display_name,
                    "track_id": c.track_id,
                    "visual_ref": c.visual_ref,
                    "handle": c.handle,
                    "identity_status": c.identity_status,
                    "identity_confidence": c.identity_confidence,
                    "presence": c.presence,
                    "role_in_frame": c.role_in_frame,
                    "reason_codes": c.reason_codes,
                })).collect::<Vec<_>>(),
                "dialogues": resolved_frame.dialogues.iter().map(|d| {
                    let note = ev.speaker_meta.iter().find(|n| n.index == d.ocr_index);
                    json!({
                        "ocr_id": d.ocr_id,
                        "ocr_index": d.ocr_index,
                        "type": ev.ocr_typed.get(d.ocr_index).map(|o| o.kind.clone()).unwrap_or_else(|| d.dialogue_type.clone()),
                        "dialogue_type": d.dialogue_type,
                        "speaker_id": d.speaker_entity_id,
                        "speaker_entity_id": d.speaker_entity_id,
                        "speaker_track_id": d.speaker_track_id,
                        "speaker_visual_ref": d.speaker_visual_ref,
                        "speaker_name": d.speaker_name,
                        "speaker_handle": d.speaker_handle,
                        "speaker_presence": d.speaker_presence,
                        "speaker_status": note.map(|n| n.status.clone()).unwrap_or_else(|| "unknown".to_string()),
                        "listener_id": d.listener_entity_id,
                        "listener_track_id": d.listener_track_id,
                        "listener_handle": d.listener_handle,
                        "listener": d.listener_handle,
                        "resolution_status": d.resolution_status,
                        "evidence": d.evidence,
                        "confidence": d.speaker_attribution_confidence,
                        "attribution_confidence": d.speaker_attribution_confidence,
                        "identity_confidence": d.identity_confidence,
                        "reason_codes": d.reason_codes,
                    })
                }).collect::<Vec<_>>(),
                "prose": prose_text,
                "quote_count": quote_count,
                "warnings": frame_warnings,
                "warning_codes": frame_codes,
                "_pos": pos,
            }));
        }

        // Trạng thái lô: FAILED nếu parse/validator Writer hoặc planner parse hỏng;
        // planner_resolve chỉ ghi trace (danh tính chưa resolve là hợp lệ, SPEC §10).
        let batch_stage = observer_stage
            .merge(planner_parse_stage)
            .merge(writer_stage)
            .merge(writer_validator_stage)
            .merge(renderer_stage);

        // Cập nhật state xuyên batch (sau khi đã render lời kể). Batch FAILED
        // không được tiến cursor / không xác nhận narration (SPEC §21, RCA-22).
        let render_ms = ms_since(render_started);
        t_render += render_ms;
        write_json(
            &batch_dir.join("renderer_output.json"),
            &json!({
                "batch_id": batch_id,
                "frames": renderer_trace_frames,
                "stage": renderer_stage.as_str(),
                "elapsed_ms": render_ms,
            }),
        )?;

        let state_started = Instant::now();
        write_json(
            &batch_dir.join("state_before.json"),
            &state.state_file(&registry),
        )?;
        let batch_plan = plan_to_batch(&resolved, &evs, &obs, &rendered_texts);
        let commit =
            state.apply_batch_with_status(&batch_plan, &mut registry, batch_stage.batch_status());
        // state_commit: scene/event dùng trong lô phải có trong state_after (SPEC §6.2).
        let mut state_commit_stage = batch_stage;
        for scene in &scene_ids {
            if !commit.committed_scenes.iter().any(|s| s == scene) {
                state_commit_stage = StageStatus::Failed;
                batch_warnings.push(TraceWarning::batch(
                    STAGE_STATE_COMMIT,
                    RC_STATE_SCENE_MISSING,
                    format!("scene '{scene}' dùng trong lô nhưng không có trong state_after"),
                ));
            }
        }
        for frame in &resolved.frames {
            let event_id = frame.event_id.trim();
            if !event_id.is_empty() && !commit.committed_events.iter().any(|e| e == event_id) {
                state_commit_stage = StageStatus::Failed;
                batch_warnings.push(TraceWarning::frame(
                    STAGE_STATE_COMMIT,
                    RC_STATE_EVENT_MISSING,
                    frame.frame_index,
                    format!("event '{event_id}' dùng trong lô nhưng không có trong state_after"),
                ));
            }
        }
        let state_commit_ms = ms_since(state_started);
        t_state += state_commit_ms;
        write_json(
            &batch_dir.join("state_after.json"),
            &state.state_file(&registry),
        )?;

        // Đếm batch FAILED/DEGRADED cho audit + metrics.
        let batch_stage = batch_stage.merge(state_commit_stage);
        match batch_stage {
            StageStatus::Failed => audit_accum.failed_batches += 1,
            StageStatus::Degraded => audit_accum.degraded_batches += 1,
            StageStatus::Success => {}
        }

        let batch_total_ms = ms_since(batch_started);
        t_batch_total += batch_total_ms;
        let requests = if replay_batch.is_some() { 0 } else { 3 + obs_fallbacks + plan_fallbacks + w_fallbacks };
        provider_requests_lower_bound += requests;
        let measured_ms = observer_ms
            + planner_ms
            + writer_ms
            + observer_parse_ms
            + planner_parse_ms
            + writer_parse_ms
            + resolve_ms
            + validate_ms
            + render_ms
            + state_commit_ms;
        let batch_timing = json!({
            "batch_id": batch_id,
            "frames": [chunk.first(), chunk.last()],
            "observer_ms": observer_ms,
            "planner_ms": planner_ms,
            "writer_ms": writer_ms,
            "observer_parse_ms": observer_parse_ms,
            "planner_parse_ms": planner_parse_ms,
            "writer_parse_ms": writer_parse_ms,
            "resolve_ms": resolve_ms,
            "validate_ms": validate_ms,
            "render_ms": render_ms,
            "state_commit_ms": state_commit_ms,
            "batch_total_ms": batch_total_ms,
            "trace_and_overhead_ms": batch_total_ms.saturating_sub(measured_ms),
            "ai_calls_logic": 3,
            "provider_fallback_events": obs_fallbacks + plan_fallbacks + w_fallbacks,
            "provider_requests_lower_bound": requests,
            "stages": {
                "observer": observer_stage.as_str(),
                "planner_parse": planner_parse_stage.as_str(),
                "planner_resolve": resolved.stage.as_str(),
                "writer": writer_stage.as_str(),
                "writer_validator": writer_validator_stage.as_str(),
                "renderer": renderer_stage.as_str(),
                "state_commit": state_commit_stage.as_str(),
            },
            "batch_stage": batch_stage.as_str(),
            "emergency_frames": batch_emergency,
            "note": "provider_requests_lower_bound = 3 call logic + số lần router đổi tầng; router không expose retry cùng tầng.",
        });
        batch_timings.push(batch_timing.clone());

        write_json(
            &batch_dir.join("warnings.json"),
            &json!({
                "batch_id": batch_id,
                "warnings": batch_warnings,
                "stages": batch_timing["stages"],
                "batch_stage": batch_stage.as_str(),
            }),
        )?;
        for warning in &batch_warnings {
            println!("{batch_id} {}: {}", warning.stage, warning.line());
        }
        batches_meta.push(json!({
            "batch_id": batch_id,
            "frames": [chunk.first(), chunk.last()],
            "stage": batch_stage.as_str(),
            "stages": {
                "observer": observer_stage.as_str(),
                "planner_parse": planner_parse_stage.as_str(),
                "planner_resolve": resolved.stage.as_str(),
                "writer": writer_stage.as_str(),
                "writer_validator": writer_validator_stage.as_str(),
                "renderer": renderer_stage.as_str(),
                "state_commit": state_commit_stage.as_str(),
            },
            "cursor_before": commit.cursor_before,
            "cursor_after": commit.cursor_after,
            "committed_scenes": commit.committed_scenes,
            "committed_events": commit.committed_events,
            "timing": batch_timing,
            "warnings": batch_warnings,
        }));
        println!(
            "frames {}..{} {} · scenes {:?} · tracks {} · unresolved {} · cursor {:?}",
            chunk[0],
            chunk.last().unwrap(),
            batch_stage.as_str(),
            scene_ids,
            state.character_tracks.len(),
            state.unresolved_events.len(),
            state.cursor
        );
    }

    // `_pos` chỉ dùng lúc build; bỏ khỏi output.
    for frame in out.iter_mut() {
        if let Some(obj) = frame.as_object_mut() {
            obj.remove("_pos");
        }
    }

    println!(
        "TỔNG {} frame · observer {}ms · planner {}ms · writer {}ms · calls {} · frames_named {} · confirmed {}",
        out.len(),
        t_obs,
        t_plan,
        t_write,
        calls,
        frames_named,
        confirmed_names
    );

    // ── final_output.json (mỗi frame đủ frame/scene/event/characters/tracks/
    //    resolved dialogues/narrative_plan/writer beats/text/tts/warnings/stage) ──
    let audit_metrics = audit_accum.metrics();
    let (audit_stage, audit_reasons) = audit_verdict(&audit_accum);
    let final_output = json!({
        "run_id": run_id,
        "schema": "threecall_final/v1",
        "frames": out,
        "metrics": audit_metrics,
        "meta": {
            "calls": calls,
            "chunks": chunk_count,
            "batch_count": batches_meta.len(),
            "batches": batches_meta,
            "schema": "resolved_plan/v1",
            "run_dir": run_paths.root.display().to_string(),
        },
    });
    write_json(&run_paths.root.join("final_output.json"), &final_output)?;

    // ── final_narration.txt: LUÔN đủ F0..F(N-1), kể cả frame im lặng/skip ──
    let mut narration_by_index: HashMap<usize, String> = HashMap::new();
    for frame in &out {
        if let Some(index) = frame["frame_index"].as_u64() {
            narration_by_index.insert(
                index as usize,
                frame["text"].as_str().unwrap_or("").trim().to_string(),
            );
        }
    }
    let mut narration_text = String::new();
    for &index in &frame_order {
        match narration_by_index.get(&index) {
            Some(text) if !text.is_empty() => {
                narration_text.push_str(&format!("F{index}: {text}\n\n"));
            }
            Some(_) => narration_text.push_str(&format!("F{index}: (không có lời kể)\n\n")),
            None => narration_text.push_str(&format!(
                "F{index}: (không có trong run này — state đã xử lý hoặc frame không render)\n\n"
            )),
        }
    }
    write_text(&run_paths.root.join("final_narration.txt"), &narration_text)?;

    // ── Artifact gốc --out: giữ shape cũ cho tools/audit_threecall.py ──
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let payload = json!({
        "frames": out,
        "entities": registry.snapshot(),
        "state": state,
        "meta": {
            "calls": calls,
            "chunks": chunk_count,
            "batches": batches_meta,
            "schema": "resolved_plan/v1",
            "run_id": run_id,
            "run_dir": run_paths.root.display().to_string(),
            "audit_stage": audit_stage.as_str(),
            "audit_reasons": audit_reasons,
            "metrics": audit_metrics,
        },
    });
    std::fs::write(&out_path, serde_json::to_string_pretty(&payload)?)?;
    println!("output: {}", out_path.display());

    if let Some(parent) = state_out_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let state_file = state.state_file(&registry);
    std::fs::write(&state_out_path, serde_json::to_string_pretty(&state_file)?)?;
    println!("state: {}", state_out_path.display());

    // ── audit.json / audit.txt (tất định, cùng định nghĩa với audit_threecall.py) ──
    let fingerprint = json!({
        "mk_sha256": mk_sha256,
        "mk_path": mk_source.display().to_string(),
        "story_id": story_id,
        "project_id": project_id,
        "chapter_index": chapter_index,
        "frame_count": frame_count,
        "frame_order_sha256": frame_order_sha256,
    });
    let audit_json = json!({
        "run_id": run_id,
        "trace_schema": TRACE_SCHEMA,
        "generated_at_utc": utc_stamp(),
        "fingerprint": fingerprint,
        "stage": audit_stage.as_str(),
        "reasons": audit_reasons,
        "metrics": audit_metrics,
        "ground_truth_note": "không có ground truth ảnh cho run này → không tuyên bố accuracy danh tính; audit chỉ kiểm toàn vẹn frame/OCR/quote/thứ tự và trạng thái stage",
    });
    write_json(&run_paths.root.join("audit.json"), &audit_json)?;
    let audit_txt = format!(
        "frames {} | quotes {} | missing {} | dup {} | order_bad {}\n\
         frames_named {}/{}\n\
         speech_expected {} | speech_unrendered {} | silent_with_speech {}\n\
         dispositions: {}\n\
         dialogue_types: {}\n\
         identity: frames_with_visual {} | frames_with_track {} | frames_with_named {} | tracks {} | tracks_unresolved {}\n\
         speaker: dialogues {} | with_track {} | with_entity {} | with_handle {} | unresolved {}\n\
         renderer: silent_frames {} | emergency_frames {} | backfill_frames {} | prose_dropped_frames {}\n\
         stages: {}\n\
         batches: failed {} | degraded {}\n\
         verdict: {} {:?}\n",
        audit_metrics["frames_output"],
        audit_metrics["quotes"],
        audit_metrics["missing"],
        audit_metrics["duplicate"],
        audit_metrics["order_bad"],
        frames_named,
        frame_count,
        audit_metrics["speech_expected"],
        audit_metrics["speech_unrendered"],
        audit_metrics["silent_with_speech"],
        counts_line(&audit_accum.dispositions),
        counts_line(&audit_accum.dialogue_types),
        audit_metrics["identity"]["frames_with_visual"],
        audit_metrics["identity"]["frames_with_track"],
        audit_metrics["identity"]["frames_with_named"],
        audit_metrics["identity"]["tracks"],
        audit_metrics["identity"]["tracks_unresolved"],
        audit_metrics["speaker"]["dialogues"],
        audit_metrics["speaker"]["with_track"],
        audit_metrics["speaker"]["with_entity"],
        audit_metrics["speaker"]["with_handle"],
        audit_metrics["speaker"]["unresolved"],
        audit_metrics["renderer"]["silent_frames"],
        audit_metrics["renderer"]["emergency_frames"],
        audit_metrics["renderer"]["backfill_frames"],
        audit_metrics["renderer"]["prose_dropped_frames"],
        counts_line(&audit_accum.stage_counts),
        audit_accum.failed_batches,
        audit_accum.degraded_batches,
        audit_stage.as_str(),
        audit_reasons,
    );
    write_text(&run_paths.root.join("audit.txt"), &audit_txt)?;

    // ── comparison.json: so với artifact baseline (mặc định run trước) ──
    let comparison = comparison_value(
        &baseline_path,
        baseline_value.as_ref(),
        &audit_accum,
        frames_named,
    );
    write_json(&run_paths.root.join("comparison.json"), &comparison)?;

    // ── timing.json (ghi CUỐI để run_total_ms bao gồm cả trace/audit) ──
    let timing = json!({
        "run_id": run_id,
        "trace_schema": TRACE_SCHEMA,
        "run": {
            "context_init_ms": context_init_ms,
            "observer_ms": t_obs,
            "planner_ms": t_plan,
            "writer_ms": t_write,
            "parse_ms": t_parse_obs + t_parse_plan + t_parse_write,
            "observer_parse_ms": t_parse_obs,
            "planner_parse_ms": t_parse_plan,
            "writer_parse_ms": t_parse_write,
            "resolve_ms": t_resolve,
            "validate_ms": t_validate,
            "render_ms": t_render,
            "state_commit_ms": t_state,
            "batch_total_ms": t_batch_total,
            "run_total_ms": ms_since(run_started),
            "ai_calls_logic": calls,
            "provider_fallback_events": provider_fallback_events,
            "provider_requests_lower_bound": provider_requests_lower_bound,
            "provider_requests_exact": false,
            "provider_requests_note": "router không expose số HTTP request từng tầng/retry; lower bound = call logic + số lần đổi tầng. chat_single không retry, retry nằm trong router (tối đa 3 lần/tầng/vòng) và không có counter công khai.",
        },
        "stages": {
            "observer": worst_stage(&batches_meta, "observer").as_str(),
            "planner_parse": worst_stage(&batches_meta, "planner_parse").as_str(),
            "planner_resolve": worst_stage(&batches_meta, "planner_resolve").as_str(),
            "writer": worst_stage(&batches_meta, "writer").as_str(),
            "writer_validator": worst_stage(&batches_meta, "writer_validator").as_str(),
            "renderer": worst_stage(&batches_meta, "renderer").as_str(),
            "state_commit": worst_stage(&batches_meta, "state_commit").as_str(),
        },
        "batches": batch_timings,
        "notes": {
            "observer": "Call 1 inference (vision)",
            "planner": "Call 2 inference (Director)",
            "writer": "Call 3 inference (Writer)",
            "resolve": "normalize_plan + Pre-Writer Resolver (tất định, không gọi AI)",
            "validate": "validate_writer_output (SPEC §18)",
            "render": "render_planned cho mọi frame + emergency/backfill",
            "state_commit": "plan_to_batch + apply_batch_with_status + kiểm scene/event",
        },
    });
    write_json(&run_paths.root.join("timing.json"), &timing)?;

    println!("run dir: {}", run_paths.root.display());

    for f in &payload["frames"].as_array().cloned().unwrap_or_default() {
        let names: Vec<String> = f["speakers"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .iter()
            .filter(|s| s["status"] == "confirmed" && !s["name"].as_str().unwrap_or("").is_empty())
            .map(|s| s["name"].as_str().unwrap_or("").to_string())
            .collect::<Vec<_>>();
        let mut uniq: Vec<String> = Vec::new();
        for n in names {
            if !uniq.contains(&n) {
                uniq.push(n);
            }
        }
        let role = f["frame_role"].as_str().unwrap_or("");
        if uniq.is_empty() {
            println!(
                "F{} [{}]: {}",
                f["frame_index"],
                role,
                f["text"].as_str().unwrap_or("")
            );
        } else {
            println!(
                "F{} [{}|{}]: {}",
                f["frame_index"],
                role,
                uniq.join(", "),
                f["text"].as_str().unwrap_or("")
            );
        }
    }
    Ok(())
}

/// Plan kiểu cũ để audit/tooling cũ vẫn đọc được `plan.present/speakers`.
///
/// CHỈ là view phụ: `resolved_plan` mới là nguồn sự thật (SPEC §12). Field `ref`
/// ở đây là visual ref có prefix frame; tên chỉ điền khi danh tính đã resolve.
fn legacy_plan_value(frame: &ResolvedFrame, ev: &FrameEvidence, reg: &EntityRegistry) -> Value {
    let present: Vec<Value> = frame
        .characters
        .iter()
        .map(|c| {
            let name = if c.entity_id.is_empty() {
                String::new()
            } else {
                reg.display_name(&c.entity_id).to_string()
            };
            let confidence = if !c.entity_id.is_empty() && !name.is_empty() {
                0.85
            } else {
                0.0
            };
            json!({
                "ref": c.visual_ref,
                "name": name,
                "handle": if c.handle.trim().is_empty() { c.display_name.clone() } else { c.handle.clone() },
                "track_id": c.track_id,
                "confidence": confidence,
            })
        })
        .collect();
    let speakers: Vec<Value> = frame
        .dialogues
        .iter()
        .map(|d| {
            json!({
                "ocr": d.ocr_index,
                "ref": d.speaker_visual_ref,
                "name": d.speaker_name,
                "handle": d.speaker_handle,
                "confidence": d.speaker_attribution_confidence,
            })
        })
        .collect();
    json!({
        "legacy": true,
        "frame_index": frame.frame_index,
        "action": cap_text(&ev.visual_event, 200),
        "location": ev.location,
        "time": "",
        "continuity": frame.narrative_plan.continuity,
        "present": present,
        "speakers": speakers,
    })
}

// ═══════════ Tests: resolved plan schema + Pre-Writer Resolver + validator ═══════════

#[cfg(test)]
mod tests {
    use super::*;

    fn registry() -> EntityRegistry {
        let mut reg = EntityRegistry::new();
        reg.insert_record("Thủy Vân", &[], "", "nữ", "", "story_art");
        reg.insert_record("Lý Thanh Dương", &[], "", "nam", "", "story_art");
        reg
    }

    fn ocr(kind: &str, text: &str) -> OcrItem {
        OcrItem {
            text: text.to_string(),
            kind: kind.to_string(),
            speaker_id: String::new(),
            translated_vi: text.to_string(),
            bbox_2d: None,
        }
    }

    fn evidence(items: Vec<OcrItem>, visual_event: &str) -> FrameEvidence {
        FrameEvidence {
            frame_index: 0,
            visual_event: visual_event.to_string(),
            ocr_typed: items,
            ..Default::default()
        }
    }

    fn observer(refs: &[(&str, &str)]) -> ObserverBatch {
        ObserverBatch {
            frames: vec![ObserverFrame {
                frame_index: 0,
                characters: refs
                    .iter()
                    .map(|(r, look)| ObserverCharacter {
                        ref_id: (*r).to_string(),
                        appearance: (*look).to_string(),
                        ..Default::default()
                    })
                    .collect(),
                ..Default::default()
            }],
        }
    }

    fn character(ref_id: &str, display: &str, entity_id: &str) -> DirectorCharacter {
        DirectorCharacter {
            entity_id: entity_id.to_string(),
            display_name: display.to_string(),
            ref_id: ref_id.to_string(),
            presence: "full".to_string(),
            ..Default::default()
        }
    }

    fn dialogue(
        index: usize,
        speaker_ref: &str,
        handle: &str,
        evidence_kind: &str,
    ) -> DirectorDialogue {
        DirectorDialogue {
            ocr_id: format!("F0:{index}"),
            ocr_index: Some(index),
            kind: "dialogue".to_string(),
            speaker_ref: speaker_ref.to_string(),
            speaker_handle: handle.to_string(),
            speaker_evidence: evidence_kind.to_string(),
            speaker_presence: "in_frame".to_string(),
            confidence: 0.9,
            ..Default::default()
        }
    }

    fn frame(
        role: &str,
        characters: Vec<DirectorCharacter>,
        dialogues: Vec<DirectorDialogue>,
    ) -> DirectorFrame {
        DirectorFrame {
            frame_id: "F0".to_string(),
            frame_index: Some(0),
            scene_id: "S1".to_string(),
            event_id: "EV_S1".to_string(),
            frame_role: role.to_string(),
            core_message: "Nhân vật phát hiện dấu vết lạ trong sân.".to_string(),
            characters,
            dialogues,
            ..Default::default()
        }
    }

    fn resolve(
        director_frame: DirectorFrame,
        ev: FrameEvidence,
        obs: &ObserverBatch,
        reg: &EntityRegistry,
    ) -> ResolvedPlan {
        let mut plan = DirectorPlan {
            frames: vec![director_frame],
            state_update: StateUpdate::default(),
        };
        resolve_plan(
            &mut plan,
            &[ev],
            &[0],
            obs,
            &RollingStoryState::default(),
            reg,
        )
    }

    fn codes(plan: &ResolvedPlan, frame: &ResolvedFrame) -> Vec<&'static str> {
        frame
            .warnings
            .iter()
            .map(|w| w.code)
            .chain(plan.warnings.iter().map(|w| w.code))
            .collect()
    }

    #[test]
    fn writer_payload_keeps_ocr_occurrences_and_uses_confirmed_continuity() {
        let ev = evidence(
            vec![ocr("dialogue", "Đi."), ocr("dialogue", "Đi."), ocr("sound_effect", "Rầm!")],
            "",
        );
        let plan = ResolvedPlan {
            frames: vec![ResolvedFrame {
                frame_role: "CONTINUATION".into(),
                core_message: "Lời thoại đã đủ.".into(),
                narrative_plan: ResolvedNarrativePlan {
                    mode: "DIALOGUE_ONLY".into(),
                    ..Default::default()
                },
                dialogues: vec![ResolvedDialogue {
                    speaker_name: "Tên chưa xác nhận".into(),
                    resolution_status: "probable".into(),
                    ..Default::default()
                }],
                ..Default::default()
            }],
            ..Default::default()
        };
        let observer = ObserverBatch {
            frames: vec![ObserverFrame {
                characters: vec![ObserverCharacter {
                    ref_id: "v1".into(),
                    action: "giơ tay".into(),
                    ..Default::default()
                }],
                ..Default::default()
            }],
        };
        let mut state = RollingStoryState::default();
        state.note_narration_flagged(0, "S1", "Câu đã xác nhận.", true);
        state.note_narration_flagged(1, "S1", "Câu chưa xác nhận.", false);

        let input = writer_payload(&plan, &[ev], &observer, &state);
        let frame = &input["frames"][0];
        assert_eq!(input["cau_ke_da_xac_nhan_gan_nhat"], "Câu đã xác nhận.");
        assert_eq!(frame["so_cau_ke"], 0);
        assert_eq!(frame["quan_sat"][0]["hanh_dong"], "giơ tay");
        let ocr = frame["ocr"].as_array().unwrap();
        assert_eq!(ocr.len(), 3);
        assert_eq!(ocr[0]["bat_buoc"], true);
        assert_eq!(ocr[2]["bat_buoc"], false);
        assert_eq!(ocr[0]["index"], 0);
        assert_eq!(ocr[1]["index"], 1);
        assert_eq!(ocr[0]["chu"], ocr[1]["chu"]);
        assert!(ocr[0]["nguoi_noi"]["ten_xac_nhan"].is_null());
    }

    #[test]
    fn normalize_frame_value_maps_null_strings_and_keeps_content() {
        // Ca thật: Director trả `ref_id: null` → frame vẫn phải parse đủ nội dung,
        // không bị dựng emergency từ evidence (batch FAILED oan).
        let raw = r#"{"frames":[{"frame_id":"F28","frame_index":28,"scene_id":"S3",
            "event_id":"EV_S3","frame_role":"ACTION","core_message":"Nhóm kêu gọi xông lên.",
            "characters":[{"entity_id":"","display_name":"người râu dài","ref_id":null,
            "presence":"full","role_in_frame":"nói lớn"}],
            "dialogues":[{"ocr_id":"F28:0","type":"dialogue","speaker_id":"","listener_id":"",
            "speaker_ref":"v1","listener_ref":null,"speaker_handle":"người râu dài",
            "speaker_presence":"in_frame","speaker_evidence":"bubble_tail","confidence":null}],
            "narrative_plan":{"mode":"NORMAL","focus":null,"tempo":"","emotion":"","continuity":"",
            "has_new_information":true,"must_include":[],"must_avoid":[],"silence_reason":null}}],
            "state_update":{"active_scene_id":"S3"}}"#;
        let v: Value = serde_json::from_str(raw).unwrap();
        let report = DirectorParseReport::default();
        let mut report = report;
        let plan = DirectorPlan::from_value_report(&v, &mut report);
        assert_eq!(report.frames_parsed, 1, "{:?}", report.errors);
        assert!(report.errors.is_empty(), "{:?}", report.errors);
        let f = &plan.frames[0];
        assert_eq!(f.frame_index, Some(28));
        assert_eq!(f.characters.len(), 1);
        assert_eq!(f.characters[0].ref_id, "");
        assert_eq!(f.characters[0].display_name, "người râu dài");
        assert_eq!(f.dialogues.len(), 1);
        assert_eq!(f.dialogues[0].listener_ref, "");
        assert_eq!(f.narrative_plan.focus, "");
    }

    #[test]
    fn resolver_keeps_three_id_levels() {
        let reg = registry();
        let entity_id = reg.resolve_or_unknown("Thủy Vân").unwrap();
        let ev = evidence(
            vec![ocr("dialogue", "Ngươi là ai?")],
            "Thủy Vân quay lại nhìn.",
        );
        let obs = observer(&[("v1", "cô gái tóc dài")]);
        let mut d = dialogue(0, "v1", "", "bubble_tail");
        d.speaker_id = entity_id.clone();
        let plan = resolve(
            frame("DIALOGUE", vec![character("v1", "Thủy Vân", "")], vec![d]),
            ev,
            &obs,
            &reg,
        );
        let rf = &plan.frames[0];
        let c = &rf.characters[0];
        assert_eq!(c.visual_ref, "F0:v1");
        assert_eq!(c.track_id, entity_id);
        assert_eq!(c.entity_id, entity_id);
        assert_eq!(c.identity_status, "confirmed");
        assert_eq!(c.display_name, "Thủy Vân");
        let d = &rf.dialogues[0];
        assert_eq!(d.speaker_visual_ref, "F0:v1");
        assert_eq!(d.speaker_track_id, entity_id);
        assert_eq!(d.speaker_entity_id, entity_id);
        assert_eq!(d.speaker_name, "Thủy Vân");
        assert_eq!(d.resolution_status, "confirmed");
        assert_eq!(d.dialogue_type, "speech");
    }

    #[test]
    fn invalid_visual_ref_is_kept_with_reason_code() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Ai đó?")], "Có người trong bóng tối.");
        let obs = observer(&[("v1", "người đàn ông")]);
        let mut d = dialogue(0, "v9", "người đàn ông", "context");
        d.speaker_presence = "offscreen".to_string();
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![character("v9", "người đàn ông", "")],
                vec![d],
            ),
            ev,
            &obs,
            &reg,
        );
        let rf = &plan.frames[0];
        assert_eq!(
            rf.characters[0].visual_ref, "F0:v9",
            "raw ref phải được giữ"
        );
        assert!(codes(&plan, rf).contains(&RC_INVALID_VISUAL_REF));
        assert!(rf.dialogues[0].speaker_visual_ref.is_empty());
        assert_eq!(rf.dialogues[0].speaker_presence, "offscreen");
        assert!(rf.dialogues[0].speaker_handle.is_empty());
        assert_eq!(rf.dialogues[0].resolution_status, "unresolved");
    }

    #[test]
    fn context_alone_cannot_assign_two_visible_speakers_to_one_person() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Một."), ocr("dialogue", "Hai.")], "");
        let obs = observer(&[("v1", "cô gái"), ("v2", "ông lão")]);
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![character("v1", "Thủy Vân", ""), character("v2", "ông lão", "")],
                vec![dialogue(0, "v1", "Thủy Vân", "context"), dialogue(1, "v1", "Thủy Vân", "context")],
            ),
            ev,
            &obs,
            &reg,
        );
        for dialogue in &plan.frames[0].dialogues {
            assert_eq!(dialogue.resolution_status, "unresolved");
            assert!(dialogue.speaker_entity_id.is_empty());
            assert!(dialogue.speaker_handle.is_empty());
            assert!(dialogue.speaker_track_id.is_empty());
        }
    }

    #[test]
    fn unresolved_speaker_keeps_handle_and_track() {
        let reg = registry();
        let ev = evidence(
            vec![ocr("dialogue", "Đứng lại!")],
            "Thanh niên tóc cam quát lớn.",
        );
        let obs = observer(&[("v2", "thanh niên tóc cam")]);
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![],
                vec![dialogue(0, "v2", "thanh niên tóc cam", "context")],
            ),
            ev,
            &obs,
            &reg,
        );
        let d = &plan.frames[0].dialogues[0];
        assert_eq!(d.resolution_status, "track_resolved");
        assert!(d.speaker_entity_id.is_empty());
        assert_eq!(d.speaker_handle, "thanh niên tóc cam");
        assert!(d.speaker_track_id.starts_with("handle:"));
        assert!(codes(&plan, &plan.frames[0]).contains(&RC_ENTITY_NOT_FOUND));
    }

    #[test]
    fn display_name_is_not_an_identity_key() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Ta đi đây.")], "");
        let obs = observer(&[("v1", "")]);
        let mut d = dialogue(0, "v1", "", "context");
        d.speaker_id = "Thủy".to_string(); // khớp một phần tên, không được coi là danh tính
        let plan = resolve(
            frame("DIALOGUE", vec![character("v1", "Thủy", "")], vec![d]),
            ev,
            &obs,
            &reg,
        );
        let rf = &plan.frames[0];
        assert!(rf.characters[0].entity_id.is_empty());
        assert_eq!(rf.characters[0].track_id, "handle:thủy");
        assert!(rf.dialogues[0].speaker_entity_id.is_empty());
    }

    #[test]
    fn continuation_with_new_info_is_not_silent() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Đi thôi.")], "Cả nhóm rời sân.");
        let obs = observer(&[]);
        let mut f = frame("CONTINUATION", vec![], vec![]);
        f.narrative_plan.mode = "NONE".to_string();
        let plan = resolve(f, ev, &obs, &reg);
        let rf = &plan.frames[0];
        assert_eq!(rf.narrative_plan.mode, "SHORT");
        assert!(codes(&plan, rf).contains(&RC_CONTINUATION_AUTO_SILENT));
        assert!(frame_needs_prose(rf));
    }

    #[test]
    fn explicit_silence_reason_is_honored() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Đi thôi.")], "Cả nhóm rời sân.");
        let obs = observer(&[]);
        let mut f = frame("CONTINUATION", vec![], vec![]);
        f.narrative_plan.mode = "NONE".to_string();
        f.narrative_plan.silence_reason = Some("nhịp chậm sau cao trào".to_string());
        let plan = resolve(f, ev, &obs, &reg);
        let rf = &plan.frames[0];
        assert_eq!(rf.narrative_plan.mode, "NONE");
        assert_eq!(
            rf.narrative_plan.silence_reason.as_deref(),
            Some("nhịp chậm sau cao trào")
        );
        assert!(!frame_needs_prose(rf));
        assert!(!codes(&plan, rf).contains(&RC_NONE_WITH_NEW_INFO));
    }

    #[test]
    fn silent_role_with_speech_is_reclassified() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Không thể nào!")], "");
        let obs = observer(&[("v1", "")]);
        let plan = resolve(
            frame(
                "SILENT",
                vec![],
                vec![dialogue(0, "v1", "kẻ lạ", "context")],
            ),
            ev,
            &obs,
            &reg,
        );
        let rf = &plan.frames[0];
        assert_eq!(rf.frame_role, "DIALOGUE");
        assert!(codes(&plan, rf).contains(&RC_SILENT_WITH_SPEECH));
    }

    #[test]
    fn inner_thought_and_listener_are_resolved() {
        let reg = registry();
        let entity_id = reg.resolve_or_unknown("Lý Thanh Dương").unwrap();
        let ev = evidence(vec![ocr("inner_thought", "Hắn mạnh hơn ta.")], "");
        let obs = observer(&[("v1", "thiếu niên"), ("v2", "người râu bạc")]);
        let mut d = dialogue(0, "v1", "thiếu niên", "context");
        d.kind = "inner_thought".to_string();
        d.listener_id = entity_id.clone();
        d.listener_ref = "v2".to_string();
        let plan = resolve(
            frame(
                "REACTION",
                vec![
                    character("v1", "", ""),
                    character("v2", "Lý Thanh Dương", ""),
                ],
                vec![d],
            ),
            ev,
            &obs,
            &reg,
        );
        let d = &plan.frames[0].dialogues[0];
        assert_eq!(d.dialogue_type, "inner_thought");
        assert_eq!(d.listener_visual_ref, "F0:v2");
        assert_eq!(d.listener_entity_id, entity_id);
        assert_eq!(d.listener_track_id, entity_id);
        assert_eq!(d.listener_handle, "Lý Thanh Dương");
    }

    #[test]
    fn resolved_frame_matches_contract_schema() {
        let reg = registry();
        let entity_id = reg.resolve_or_unknown("Thủy Vân").unwrap();
        let ev = evidence(
            vec![ocr("dialogue", "Ngươi là ai?")],
            "Thủy Vân quay lại nhìn.",
        );
        let obs = observer(&[("v1", "cô gái tóc dài")]);
        let mut d = dialogue(0, "v1", "", "bubble_tail");
        d.speaker_id = entity_id.clone();
        let plan = resolve(
            frame("DIALOGUE", vec![character("v1", "Thủy Vân", "")], vec![d]),
            ev,
            &obs,
            &reg,
        );
        let value = serde_json::to_value(&plan.frames[0]).unwrap();
        for key in [
            "frame_id",
            "scene_id",
            "event_id",
            "frame_role",
            "characters",
            "dialogues",
            "core_message",
            "new_information",
            "evidence_refs",
            "narrative_plan",
        ] {
            assert!(value.get(key).is_some(), "thiếu field {key}");
        }
        let np = &value["narrative_plan"];
        for key in [
            "mode",
            "focus",
            "tempo",
            "emotion",
            "continuity",
            "has_new_information",
            "must_include",
            "must_avoid",
            "silence_reason",
        ] {
            assert!(np.get(key).is_some(), "narrative_plan thiếu {key}");
        }
        let c = &value["characters"][0];
        assert!(c.get("visual_ref").is_some());
        assert!(c.get("track_id").is_some());
        assert!(c.get("entity_id").is_some());
        let d = &value["dialogues"][0];
        for key in [
            "ocr_id",
            "speaker_visual_ref",
            "speaker_track_id",
            "speaker_entity_id",
            "speaker_name",
            "speaker_handle",
            "attribution_confidence",
            "identity_confidence",
            "listener",
            "listener_track_id",
            "dialogue_type",
            "resolution_status",
            "reason_codes",
        ] {
            assert!(d.get(key).is_some(), "dialogue thiếu {key}");
        }
        let refs = value["evidence_refs"].as_array().unwrap();
        assert!(refs.iter().any(|r| r == "ocr:F0:0"));
        assert!(refs
            .iter()
            .any(|r| r.as_str().unwrap_or("").starts_with("visual:F0:v1")));
    }

    #[test]
    fn action_subjects_and_evidence_refs_are_typed() {
        let reg = registry();
        let entity_id = reg.resolve_or_unknown("Thủy Vân").unwrap();
        let ev = evidence(vec![ocr("dialogue", "Ngươi là ai?")], "");
        let obs = observer(&[("v1", "")]);
        let mut d = dialogue(0, "v1", "", "context");
        d.speaker_id = entity_id.clone();
        let mut f = frame("DIALOGUE", vec![character("v1", "Thủy Vân", "")], vec![d]);
        f.core_message = "Thủy Vân phát hiện dấu vết lạ trong sân.".to_string();
        let plan = resolve(f, ev, &obs, &reg);
        let rf = &plan.frames[0];
        assert_eq!(rf.action_subject_tracks, vec![entity_id.clone()]);
        assert!(rf.narrative_refs.contains(&entity_id));
        assert!(rf.evidence_refs.iter().all(|r| r.contains(':')));
    }

    #[test]
    fn writer_validator_flags_missing_prose_and_quote() {
        let reg = registry();
        let ev = evidence(
            vec![ocr("dialogue", "Câu một."), ocr("dialogue", "Câu hai.")],
            "Hai người đối mặt.",
        );
        let obs = observer(&[("v1", ""), ("v2", "")]);
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![],
                vec![
                    dialogue(0, "v1", "kẻ lạ", "context"),
                    dialogue(1, "v2", "người đàn ông", "context"),
                ],
            ),
            ev.clone(),
            &obs,
            &reg,
        );
        let report = beats_writer::WriterParseReport {
            frames: vec![FrameBeats {
                frame_index: 0,
                beats: vec![Beat::Quote {
                    i: 0,
                    cue: String::new(),
                }],
            }],
            ..Default::default()
        };
        let problems = validate_writer_output(&plan, &[ev], &report);
        let found: Vec<&'static str> = problems.iter().map(|p| p.code).collect();
        assert!(found.contains(&RC_WRITER_QUOTE_MISSING), "{found:?}");
        assert!(found.contains(&RC_WRITER_FRAME_NEEDS_PROSE), "{found:?}");
        assert!(problems.iter().all(|p| p.frame_index == Some(0)));
    }

    #[test]
    fn writer_parse_failure_is_failure_not_degraded() {
        let report = beats_writer::WriterParseReport {
            parse_failed: true,
            raw_chars: 12,
            ..Default::default()
        };
        let plan = ResolvedPlan::default();
        let problems = validate_writer_output(&plan, &[], &report);
        assert!(problems.iter().any(|p| p.code == RC_WRITER_PARSE_FAILED));
        assert!(writer_code_is_failure(RC_WRITER_PARSE_FAILED));
        assert!(writer_code_is_failure(RC_WRITER_FRAME_NEEDS_PROSE));
        assert!(!writer_code_is_failure(RC_WRITER_QUOTE_MISSING));
    }

    #[test]
    fn director_parse_report_records_malformed_frame() {
        let (plan, report) =
            DirectorPlan::parse_report(r#"{"frames":[{"frame_index":0,"characters":5}]}"#);
        assert!(plan.frames.is_empty());
        assert_eq!(report.frames_in_raw, 1);
        assert_eq!(report.frames_parsed, 0);
        assert!(!report.errors.is_empty());
        let (_, failed) = DirectorPlan::parse_report("không phải json");
        assert!(failed.parse_failed);
    }

    #[test]
    fn observer_parse_keeps_empty_frames() {
        let (obs, report) = ObserverBatch::parse_report(r#"{"frames":[{"frame_index":3}]}"#);
        assert_eq!(report.frames_in_raw, 1);
        assert_eq!(obs.frames.len(), 1, "frame rỗng không được bị drop im lặng");
        assert_eq!(obs.frames[0].frame_index, 3);
    }

    #[test]
    fn derived_mode_for_continuation_with_info_is_not_none() {
        let reg = registry();
        let ev = evidence(vec![], "Mặt đất nứt ra.");
        let obs = observer(&[]);
        let plan = resolve(frame("CONTINUATION", vec![], vec![]), ev, &obs, &reg);
        let rf = &plan.frames[0];
        assert_ne!(rf.narrative_plan.mode, "NONE");
        assert!(rf.narrative_plan.has_new_information);
        assert!(frame_needs_prose(rf));
    }

    #[test]
    fn director_json_repairs_missing_object_and_array_closes() {
        // Ca thật 1: Director quên `}` cuối F0 rồi mở F1 cùng cấp mảng frames.
        let raw = concat!(
            r#"{"frames":[{"frame_id":"F0","frame_index":0,"x":1"#,
            r#",{"frame_id":"F1","frame_index":1,"x":2}],"#,
            r#""state_update":{"active_scene_id":"S1"}}"#
        );
        let (fixed, object_closes, array_closes) = repair_director_json(&raw);
        assert_eq!((object_closes, array_closes), (1, 0), "{fixed}");
        let v: Value = serde_json::from_str(&fixed).unwrap();
        let ids: Vec<&str> = v["frames"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| f["frame_id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, vec!["F0", "F1"]);
        assert_eq!(v["state_update"]["active_scene_id"], "S1");

        // Ca thật 2 (`},{"narrative_plan":...` trong dialogues): thiếu `]`
        // đóng dialogues + `{` thừa; phải cứu đủ frame và narrative_plan.
        let raw2 = concat!(
            r#"{"frames":[{"frame_id":"F0","dialogues":[{"ocr_id":"F0:0"}"#,
            r#",{"narrative_plan":{"mode":"NORMAL"}}}],"#,
            r#""state_update":{"active_scene_id":"S1"}}"#
        );
        let (fixed2, _o, a) = repair_director_json(&raw2);
        assert_eq!(a, 1, "{fixed2}");
        let v2: Value = serde_json::from_str(&fixed2).unwrap();
        assert_eq!(v2["frames"][0]["narrative_plan"]["mode"], "NORMAL");
        assert_eq!(v2["frames"][0]["dialogues"].as_array().unwrap().len(), 1);

        // JSON đúng sẵn thì không sửa gì.
        let (same, o, a) = repair_director_json(r#"{"frames":[{"frame_id":"F0"}]}"#);
        assert_eq!((o, a), (0, 0));
        assert_eq!(same, r#"{"frames":[{"frame_id":"F0"}]}"#);

        // state_update.events_opened có key `event_id` trùng tên key cấp frame —
        // không được coi là ranh giới frame (false positive đã từng xảy ra).
        let valid = concat!(
            r#"{"frames":[{"frame_id":"F0","characters":[],"dialogues":[]}],"#,
            r#""state_update":{"events_opened":[{"event_id":"E1","scene_id":"S1"}],"events_resolved":[]}}"#
        );
        let (untouched, o, a) = repair_director_json(valid);
        assert_eq!((o, a), (0, 0), "{untouched}");
        assert_eq!(untouched, valid);
    }

    #[test]
    fn provider_fallback_forces_degraded_batch_stage() {
        // Batch do tầng dự phòng tạo ra không được tính SUCCESS.
        assert_eq!(
            stage_with_provider_fallback(StageStatus::Success, 0),
            StageStatus::Success
        );
        assert_eq!(
            stage_with_provider_fallback(StageStatus::Success, 1),
            StageStatus::Degraded
        );
        assert_eq!(
            stage_with_provider_fallback(StageStatus::Failed, 1),
            StageStatus::Failed
        );
    }

    #[test]
    fn dialogue_handle_carries_confirmed_identity_to_next_frame() {
        // F0 đã resolve Thủy Vân qua thoại; F1 chỉ lặp lại đúng handle quan sát
        // (không có tên trong OCR) → track phải giữ danh tính (SPEC §7-§10 carry).
        let mut reg = EntityRegistry::new();
        let thuy = reg.insert_record("Thủy Vân", &[], "", "", "", "test");
        let mut state = RollingStoryState::default();
        let mut track = rolling_state::CharacterTrack::default();
        track.entity_id = thuy.clone();
        track.display_name = "Thủy Vân".to_string();
        track.last_scene_id = "S1".to_string();
        track.last_seen_frame = 0;
        track.handles = vec!["cô gái tóc dài sáng màu".to_string()];
        state.character_tracks.insert(thuy.clone(), track);

        let mut d = dialogue(0, "v2", "cô gái tóc dài sáng màu", "bubble_tail");
        d.confidence = 0.9;
        let mut f = frame(
            "DIALOGUE",
            vec![character("v2", "cô gái tóc dài sáng màu cài phụ kiện", "")],
            vec![d],
        );
        f.frame_index = Some(1);
        f.frame_id = "F1".to_string();
        f.scene_id = "S1".to_string();
        let ev = FrameEvidence {
            frame_index: 1,
            visual_event: "cô gái khóc".to_string(),
            ocr_typed: vec![OcrItem {
                text: "VẬY…".to_string(),
                translated_vi: "VẬY…".to_string(),
                kind: "dialogue".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let obs = ObserverBatch {
            frames: vec![ObserverFrame {
                frame_index: 1,
                characters: vec![ObserverCharacter {
                    ref_id: "v2".to_string(),
                    appearance: "cô gái tóc dài sáng màu".to_string(),
                    ..Default::default()
                }],
                ..Default::default()
            }],
        };
        let plan = resolve_plan(
            &mut DirectorPlan {
                frames: vec![f],
                state_update: StateUpdate::default(),
            },
            &[ev],
            &[1],
            &obs,
            &state,
            &reg,
        );
        let d0 = &plan.frames[0].dialogues[0];
        assert_eq!(d0.speaker_entity_id, thuy);
        assert_eq!(d0.speaker_name, "Thủy Vân");
        assert_eq!(d0.resolution_status, "confirmed");
        assert!(codes(&plan, &plan.frames[0]).contains(&RC_IDENTITY_CARRY));
    }

    #[test]
    fn identity_carries_within_the_same_batch_and_beats_wrong_speaker_id() {
        // F0 xác nhận Thủy Vân với handle "Thủy Vân". F1 (CÙNG lô) lặp handle đó
        // nhưng model gán nhầm speaker_id của Lý Thanh Dương → phải carry đúng
        // Thủy Vân, không đọc sai tên, và ghi CONFLICTING_IDENTITY.
        let mut reg = EntityRegistry::new();
        let thuy = reg.insert_record("Thủy Vân", &[], "", "", "", "test");
        let ly = reg.insert_record("Lý Thanh Dương", &[], "", "", "", "test");
        let mut f0 = frame(
            "DIALOGUE",
            vec![character("v2", "Thủy Vân", &thuy)],
            vec![dialogue(0, "v2", "Thủy Vân", "explicit_name")],
        );
        f0.frame_index = Some(0);
        f0.frame_id = "F0".to_string();
        f0.scene_id = "S1".to_string();
        f0.dialogues[0].speaker_id = thuy.clone();
        let mut f1 = frame(
            "DIALOGUE",
            vec![character("v2", "người đang nói", "")],
            vec![dialogue(0, "v2", "Thủy Vân", "explicit_name")],
        );
        f1.frame_index = Some(1);
        f1.frame_id = "F1".to_string();
        f1.scene_id = "S1".to_string();
        f1.dialogues[0].speaker_id = ly.clone();
        let ev = |idx: usize| FrameEvidence {
            frame_index: idx,
            visual_event: "cô gái khóc".to_string(),
            ocr_typed: vec![OcrItem {
                text: "VẬY…".to_string(),
                translated_vi: "VẬY…".to_string(),
                kind: "dialogue".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let obs = ObserverBatch {
            frames: vec![
                ObserverFrame {
                    frame_index: 0,
                    characters: vec![ObserverCharacter {
                        ref_id: "v2".to_string(),
                        appearance: "cô gái tóc dài".to_string(),
                        ..Default::default()
                    }],
                    ..Default::default()
                },
                ObserverFrame {
                    frame_index: 1,
                    characters: vec![ObserverCharacter {
                        ref_id: "v2".to_string(),
                        appearance: "cô gái tóc dài".to_string(),
                        ..Default::default()
                    }],
                    ..Default::default()
                },
            ],
        };
        let plan = resolve_plan(
            &mut DirectorPlan {
                frames: vec![f0, f1],
                state_update: StateUpdate::default(),
            },
            &[ev(0), ev(1)],
            &[0, 1],
            &obs,
            &RollingStoryState::default(),
            &reg,
        );
        let d = &plan.frames[1].dialogues[0];
        assert_eq!(d.speaker_entity_id, thuy);
        assert_eq!(d.speaker_name, "Thủy Vân");
        assert!(codes(&plan, &plan.frames[1]).contains(&RC_CONFLICTING_IDENTITY));
        assert!(codes(&plan, &plan.frames[1]).contains(&RC_IDENTITY_CARRY));
    }

    #[test]
    fn ambiguous_handle_does_not_carry_identity() {
        // Cùng một handle gắn với hai entity → mơ hồ, không được đoán danh tính.
        let mut reg = EntityRegistry::new();
        let a = reg.insert_record("Thủy Vân", &[], "", "", "", "test");
        let b = reg.insert_record("Lục Thiên Thiên", &[], "", "", "", "test");
        let mut state = RollingStoryState::default();
        for (id, name) in [(&a, "Thủy Vân"), (&b, "Lục Thiên Thiên")] {
            let mut track = rolling_state::CharacterTrack::default();
            track.entity_id = id.clone();
            track.display_name = name.to_string();
            track.last_scene_id = "S1".to_string();
            track.last_seen_frame = 0;
            track.handles = vec!["cô gái tóc dài sáng màu".to_string()];
            state.character_tracks.insert(id.clone(), track);
        }
        let mut d = dialogue(0, "v2", "cô gái tóc dài sáng màu", "bubble_tail");
        d.confidence = 0.9;
        let mut f = frame(
            "DIALOGUE",
            vec![character("v2", "cô gái tóc dài sáng màu cài phụ kiện", "")],
            vec![d],
        );
        f.frame_index = Some(1);
        f.frame_id = "F1".to_string();
        f.scene_id = "S1".to_string();
        let ev = FrameEvidence {
            frame_index: 1,
            visual_event: "cô gái khóc".to_string(),
            ocr_typed: vec![OcrItem {
                text: "VẬY…".to_string(),
                translated_vi: "VẬY…".to_string(),
                kind: "dialogue".to_string(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let obs = ObserverBatch {
            frames: vec![ObserverFrame {
                frame_index: 1,
                characters: vec![ObserverCharacter {
                    ref_id: "v2".to_string(),
                    appearance: "cô gái tóc dài sáng màu".to_string(),
                    ..Default::default()
                }],
                ..Default::default()
            }],
        };
        let plan = resolve_plan(
            &mut DirectorPlan {
                frames: vec![f],
                state_update: StateUpdate::default(),
            },
            &[ev],
            &[1],
            &obs,
            &state,
            &reg,
        );
        let d0 = &plan.frames[0].dialogues[0];
        assert!(d0.speaker_entity_id.is_empty(), "{}", d0.speaker_entity_id);
        assert!(!codes(&plan, &plan.frames[0]).contains(&RC_IDENTITY_CARRY));
    }

    #[test]
    fn resolver_stage_fails_when_most_dialogues_unresolved() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Ai đó?")], "");
        let obs = observer(&[]);
        let plan = resolve(
            frame("DIALOGUE", vec![], vec![dialogue(0, "", "", "none")]),
            ev,
            &obs,
            &reg,
        );
        // 1/1 dialogue mất attribution (>50%) → planner_resolve FAILED.
        assert_eq!(plan.stage, StageStatus::Failed);
        assert_eq!(plan.frames[0].dialogues[0].resolution_status, "unresolved");
        assert!(codes(&plan, &plan.frames[0]).contains(&RC_MISSING_SPEAKER_EVIDENCE));
    }

    #[test]
    fn resolver_stage_degrades_when_minority_unresolved() {
        let reg = registry();
        let ev = evidence(
            vec![ocr("dialogue", "Ai đó?"), ocr("dialogue", "Đứng lại!")],
            "",
        );
        let obs = observer(&[("v2", "thanh niên tóc cam")]);
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![],
                vec![
                    dialogue(0, "", "", "none"),
                    dialogue(1, "v2", "thanh niên tóc cam", "context"),
                ],
            ),
            ev,
            &obs,
            &reg,
        );
        // 1/2 dialogue mất attribution (không >50%) → DEGRADED, attribution còn lại giữ track.
        assert_eq!(plan.stage, StageStatus::Degraded);
        assert_eq!(
            plan.frames[0].dialogues[1].resolution_status,
            "track_resolved"
        );
    }

    #[test]
    fn speaker_notes_carry_handle_not_fake_name() {
        let reg = registry();
        let ev = evidence(vec![ocr("dialogue", "Đứng lại!")], "");
        let obs = observer(&[("v2", "thanh niên tóc cam")]);
        let plan = resolve(
            frame(
                "DIALOGUE",
                vec![],
                vec![dialogue(0, "v2", "thanh niên tóc cam", "context")],
            ),
            ev.clone(),
            &obs,
            &reg,
        );
        let notes = speaker_notes(&plan, &[ev], &reg);
        let note = &notes[0].1[0];
        assert_eq!(note.status, "probable");
        assert_eq!(note.name, "thanh niên tóc cam");
        assert!(note.char_id.starts_with("handle:"));
    }

    // ── Phase 2: trace layout, timing, audit, comparison ──

    fn rendered_text(text: &str) -> beats::Rendered {
        beats::Rendered {
            text: text.to_string(),
            has_prose: false,
            raw_text: text.to_string(),
            tts_text: text.to_string(),
            warnings: Vec::new(),
            duration_status: "ok".to_string(),
            est_ms: 0,
            ocr_dispositions: Vec::new(),
            unresolved_speakers: Vec::new(),
            speaker_metadata_coverage: 0.0,
            spoken_label_coverage: 0.0,
            speaker_change_label_coverage: 0.0,
        }
    }

    fn audit_frame(
        ev: &FrameEvidence,
        text: &str,
        stage: StageStatus,
        emergency: bool,
    ) -> AuditAccum {
        let mut accum = AuditAccum {
            frames_expected: 1,
            ..Default::default()
        };
        accum.observe_frame(
            ev,
            &ResolvedFrame::default(),
            &rendered_text(text),
            stage,
            emergency,
            false,
            false,
        );
        accum
    }

    #[test]
    fn audit_quotes_are_normalized_and_ordered() {
        assert_eq!(
            audit_quotes("A \" Câu  một. \" B \"Hai\""),
            vec!["Câu một.".to_string(), "Hai".to_string()]
        );
        assert_eq!(audit_key("Câu Một!"), "câumột");
        assert!(audit_quotes("không có quote").is_empty());
    }

    #[test]
    fn audit_detects_missing_duplicate_and_order() {
        let ev = evidence(
            vec![ocr("dialogue", "Câu một."), ocr("dialogue", "Câu hai.")],
            "",
        );
        let missing = audit_frame(&ev, "Anh nói: \"Câu một.\"", StageStatus::Success, false);
        assert_eq!(
            (missing.quotes, missing.missing, missing.duplicate),
            (1, 1, 0)
        );
        let duplicate = audit_frame(
            &ev,
            "\"Câu một.\" \"Câu một.\"",
            StageStatus::Success,
            false,
        );
        assert_eq!(
            (duplicate.quotes, duplicate.missing, duplicate.duplicate),
            (2, 1, 1)
        );
        let order = audit_frame(
            &ev,
            "\"Câu hai.\" \"Câu một.\"",
            StageStatus::Success,
            false,
        );
        assert_eq!(order.order_bad, vec![0]);
        let silent = audit_frame(&ev, "", StageStatus::Success, false);
        assert_eq!(silent.silent_with_speech, vec![0]);
        assert_eq!(silent.missing, 2);
    }

    #[test]
    fn audit_verdict_gates_on_missing_and_emergency() {
        let ev = evidence(vec![ocr("dialogue", "Câu một.")], "");
        let ok = audit_frame(&ev, "\"Câu một.\"", StageStatus::Success, false);
        assert_eq!(audit_verdict(&ok).0, StageStatus::Success);
        let degraded = audit_frame(&ev, "\"Câu một.\"", StageStatus::Degraded, true);
        assert_eq!(audit_verdict(&degraded).0, StageStatus::Degraded);
        let failed = audit_frame(&ev, "", StageStatus::Failed, false);
        assert_eq!(audit_verdict(&failed).0, StageStatus::Failed);
    }

    #[test]
    fn audit_metrics_expose_identity_and_speaker_counts() {
        let ev = evidence(vec![ocr("dialogue", "Câu một.")], "");
        let mut frame = ResolvedFrame::default();
        frame.frame_index = 0;
        frame.characters.push(ResolvedCharacter {
            track_id: "handle:kẻ lạ".to_string(),
            handle: "kẻ lạ".to_string(),
            presence: "in_frame".to_string(),
            ..Default::default()
        });
        frame.dialogues.push(ResolvedDialogue {
            ocr_id: "F0:0".to_string(),
            ocr_index: 0,
            dialogue_type: "speech".to_string(),
            speaker_track_id: "handle:kẻ lạ".to_string(),
            speaker_handle: "kẻ lạ".to_string(),
            resolution_status: "track_resolved".to_string(),
            ..Default::default()
        });
        let mut accum = AuditAccum {
            frames_expected: 1,
            ..Default::default()
        };
        accum.observe_frame(
            &ev,
            &frame,
            &rendered_text("\"Câu một.\""),
            StageStatus::Success,
            false,
            false,
            false,
        );
        let metrics = accum.metrics();
        assert_eq!(metrics["identity"]["frames_with_visual"], 1);
        assert_eq!(metrics["identity"]["tracks_unresolved"], 1);
        assert_eq!(metrics["speaker"]["with_track"], 1);
        assert_eq!(metrics["speaker"]["unresolved"], 0);
    }

    #[test]
    fn run_id_and_stamp_are_filesystem_safe() {
        assert_eq!(sanitize_id("Tô Tiểu Mạt / Arc 1", 40), "tô-tiểu-mạt-arc-1");
        assert_eq!(sanitize_id("...", 10), "");
        let stamp = utc_stamp();
        assert_eq!(stamp.len(), 15);
        assert_eq!(stamp.chars().nth(8), Some('_'));
        assert_eq!(stamp.chars().filter(|ch| ch.is_ascii_digit()).count(), 14);
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(20_782), (2026, 11, 25));
    }

    #[test]
    fn worst_stage_takes_the_most_severe() {
        let batches = vec![
            json!({"stages": {"writer": "success"}}),
            json!({"stages": {"writer": "degraded"}}),
            json!({"stages": {"writer": "failed"}}),
        ];
        assert_eq!(worst_stage(&batches, "writer"), StageStatus::Failed);
        assert_eq!(worst_stage(&batches[..2], "writer"), StageStatus::Degraded);
        assert_eq!(worst_stage(&batches[..1], "missing"), StageStatus::Success);
    }

    #[test]
    fn comparison_reports_delta_and_no_baseline() {
        let ev = evidence(vec![ocr("dialogue", "Câu một.")], "");
        let mut accum = AuditAccum {
            frames_expected: 1,
            ..Default::default()
        };
        accum.observe_frame(
            &ev,
            &ResolvedFrame::default(),
            &rendered_text("\"Câu một.\""),
            StageStatus::Success,
            false,
            false,
            false,
        );
        let none = comparison_value(Path::new("test_output/threecall_v2.json"), None, &accum, 0);
        assert_eq!(none["status"], "no_baseline");
        let baseline = json!({"frames": [
            {"frame_index": 0, "text": "\"Câu một.\"", "prose": "", "speakers": [], "dialogues": []},
            {"frame_index": 1, "text": "", "prose": "kể", "speakers": [], "dialogues": []}
        ]});
        let compared = comparison_value(Path::new("baseline.json"), Some(&baseline), &accum, 1);
        assert_eq!(compared["status"], "compared");
        assert_eq!(compared["baseline"]["frames"], 2);
        assert_eq!(compared["baseline"]["quotes"], 1);
        assert_eq!(compared["baseline"]["prose_frames"], 1);
        assert_eq!(compared["delta"]["frames"], -1);
    }

    #[test]
    fn trace_json_writer_creates_run_layout() {
        let root = std::env::temp_dir().join(format!("mk_threecall_trace_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let paths = RunPaths {
            root: root.join("run_x"),
        };
        write_json(
            &paths.batch("batch_000").join("input.json"),
            &json!({"frames": [0, 1]}),
        )
        .unwrap();
        write_text(&paths.root.join("final_narration.txt"), "F0: a\n").unwrap();
        let written = std::fs::read_to_string(paths.batch("batch_000").join("input.json")).unwrap();
        assert!(written.contains("\"frames\""));
        assert!(paths.root.join("final_narration.txt").exists());
        let _ = std::fs::remove_dir_all(&root);
    }
}

#[cfg(test)]
mod carry_handle_tests {
    use super::{carry_lookup, name_key};
    use std::collections::HashMap;

    #[test]
    fn fuzzy_handle_carries_same_track_across_batches() {
        // State lưu handle dài của batch trước; model batch sau gọi ngắn hơn.
        let mut hits: HashMap<String, Vec<(String, String, usize)>> = HashMap::new();
        hits.insert(
            name_key("người tóc ngắn màu nâu cam áo choàng xanh lam"),
            vec![("ent_9d020".to_string(), "S1".to_string(), 5)],
        );
        let got = carry_lookup(&hits, "người tóc ngắn màu cam", "S1", 6);
        assert_eq!(got.as_deref(), Some("ent_9d020"));
    }

    #[test]
    fn fuzzy_handle_does_not_carry_across_far_scene() {
        let mut hits: HashMap<String, Vec<(String, String, usize)>> = HashMap::new();
        hits.insert(
            name_key("người tóc ngắn màu nâu cam áo choàng xanh lam"),
            vec![("ent_9d020".to_string(), "S3".to_string(), 5)],
        );
        assert!(carry_lookup(&hits, "người tóc ngắn màu cam", "S9", 40).is_none());
    }
}
