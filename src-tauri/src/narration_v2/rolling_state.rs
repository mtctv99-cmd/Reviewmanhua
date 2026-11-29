//! Rolling story state xuyên batch (không chỉ 2 frame cuối).
//!
//! Toàn bộ state serialize được để resume (`StateFile` gói cả registry + state).
//! Module này KHÔNG gọi model: bench/director đổ dữ liệu đã normalize vào
//! `BatchPlan` rồi gọi `apply_batch`. Mọi luật (archive, cửa sổ context, cursor)
//! là tất định.
//!
//! Nguyên tắc SPEC §20/§21/§22:
//! - L2 archive (scene/event/dialogue/track/frame status) KHÔNG bao giờ bị cap.
//!   Cửa sổ nhỏ (`recent_*`) chỉ dùng để giới hạn context đưa vào AI.
//! - Batch FAILED không ghi narration/attribution thành confirmed và không đẩy
//!   cursor; scene/event/chỉ dấu cấu trúc vẫn được archive.
//! - Track nhân vật giữ nguyên khi vắng mặt; không merge track theo ngoại hình.
//! - §22 state: `last_narrative_subject_track`, `last_speaker_track`,
//!   `recent_named_entities`, `active_scene_tracks`, `recent_narration`,
//!   `unresolved_references`.
//!
//! `ROLLING_VERSION` giữ nguyên 1: mọi field mới đều có `serde(default)` nên
//! state file cũ vẫn load được (field mới = rỗng).

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::narration_v2::entity_registry::{name_key, AliasAddition, EntityRecord, EntityRegistry};

pub const ROLLING_VERSION: u32 = 1;

/// Cửa sổ context cho prompt — KHÔNG phải trần archive.
pub const RECENT_SCENE_WINDOW: usize = 8;
/// Số handle tối đa giữ cho mỗi track entity (carry identity qua handle cũ).
pub const MAX_TRACK_HANDLES: usize = 8;
pub const RECENT_EVENT_WINDOW: usize = 12;
pub const RECENT_DIALOGUE_WINDOW: usize = 40;
pub const RECENT_NARRATION_WINDOW: usize = 8;
pub const NAMED_ENTITY_WINDOW: usize = 24;
pub const UNRESOLVED_REF_WINDOW: usize = 40;
/// Trần số track in vào prompt (archive vẫn giữ tất cả).
pub const PROMPT_TRACK_LIMIT: usize = 30;

/// Trạng thái stage của batch (SPEC §6.2). Chỉ SUCCESS mới sinh confirmed state.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum BatchStatus {
    #[default]
    Success,
    Degraded,
    Failed,
}

impl BatchStatus {
    pub fn is_confirmed(self) -> bool {
        matches!(self, BatchStatus::Success)
    }

    /// Frame đã xử lý xong (kể cả DEGRADED) mới được vượt qua khi tiến cursor.
    pub fn advances_cursor(self) -> bool {
        matches!(self, BatchStatus::Success | BatchStatus::Degraded)
    }

    pub fn as_str(self) -> &'static str {
        match self {
            BatchStatus::Success => "success",
            BatchStatus::Degraded => "degraded",
            BatchStatus::Failed => "failed",
        }
    }
}

/// Kết quả commit để ghi trace `state_commit` (SPEC §6). Bench cũ bỏ qua.
#[derive(Debug, Clone, Default)]
pub struct BatchCommitReport {
    pub status: BatchStatus,
    /// scene_id đã commit trong batch (tất cả, không chỉ scene cuối).
    pub committed_scenes: Vec<String>,
    /// event_id đã commit trong batch.
    pub committed_events: Vec<String>,
    pub frame_statuses: BTreeMap<usize, String>,
    pub cursor_before: Option<usize>,
    pub cursor_after: Option<usize>,
    pub narration_confirmed: usize,
    pub narration_unconfirmed: usize,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct SceneState {
    pub scene_id: String,
    pub location: String,
    pub time_cue: String,
    pub start_frame: usize,
    pub last_frame: usize,
    /// active | ended
    pub status: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct AppearanceState {
    pub scene_id: String,
    pub frame: usize,
    pub appearance: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct CharacterTrack {
    /// Entity canonical khi đã resolve; RỖNG với track chưa có danh tính
    /// (track được giữ bằng `display_name`/handle, không bị xoá).
    pub entity_id: String,
    pub display_name: String,
    pub first_seen_frame: usize,
    pub last_seen_frame: usize,
    /// Scene gần nhất nhân vật được quan sát (dùng cho `active_scene_tracks`).
    pub last_scene_id: String,
    pub location: String,
    /// active | partial | offscreen | absent | unknown
    pub status: String,
    /// Tối đa 3 hành động gần nhất.
    pub recent_actions: Vec<String>,
    pub last_spoke_frame: Option<usize>,
    /// Handle/ngoại hình đã được gán cho track này khi resolve (carry evidence
    /// SPEC §7–§10). Frame sau dùng lại đúng handle đó vẫn giữ được danh tính
    /// mà không phải gọi tên lại trong OCR. Tối đa `MAX_TRACK_HANDLES`.
    pub handles: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct DialogueTrace {
    pub ocr_id: String,
    pub frame_index: usize,
    /// Track id của người nói (entity id hoặc `handle:...`), rỗng nếu chưa rõ.
    pub speaker_id: String,
    pub listener_id: String,
    /// dialogue | inner_thought | narration | system | sound_effect | location | caption
    pub kind: String,
    pub excerpt: String,
    /// true = attribution từ batch SUCCESS; false = batch FAILED (chưa xác nhận).
    #[serde(default = "default_true")]
    pub confirmed: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct EventTrace {
    pub event_id: String,
    pub scene_id: String,
    pub start_frame: usize,
    pub last_frame: usize,
    pub summary: String,
    /// open | resolved | unresolved
    pub status: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct NarrationTrace {
    pub frame_index: usize,
    pub scene_id: String,
    pub text: String,
    /// true = batch SUCCESS. Narration của batch DEGRADED/FAILED không bao giờ
    /// được coi là đã xác nhận (SPEC §21).
    #[serde(default = "default_true")]
    pub confirmed: bool,
}

fn default_true() -> bool {
    true
}

// ── Đầu vào trung lập (bench map từ DirectorPlan) ──────────────────────────

#[derive(Debug, Clone, Default)]
pub struct BatchCharacter {
    pub entity_id: String,
    pub display_name: String,
    /// Handle/ngoại hình đã quan sát khi resolve (kể cả khi đã có entity).
    /// Track entity ghi nhớ để lô sau gọi lại bằng handle đó vẫn giữ danh tính.
    pub handle: String,
    /// full | partial | offscreen | mentioned
    pub presence: String,
}

#[derive(Debug, Clone, Default)]
pub struct BatchDialogue {
    pub ocr_id: String,
    pub speaker_id: String,
    pub listener_id: String,
    pub kind: String,
    pub text: String,
    /// Handle quan sát được của người nói lúc resolve; rỗng khi không có.
    /// Chỉ để track entity nhớ handle → các lô sau dùng lại đúng handle vẫn
    /// giữ danh tính (carry), không phải danh tính mới.
    pub speaker_handle: String,
}

#[derive(Debug, Clone, Default)]
pub struct BatchFrame {
    pub frame_index: usize,
    pub scene_id: String,
    pub event_id: String,
    pub frame_role: String,
    pub core_message: String,
    pub location: String,
    pub time_cue: String,
    pub characters: Vec<BatchCharacter>,
    pub dialogues: Vec<BatchDialogue>,
    /// Lời kể đã render của frame (rỗng = chưa có).
    pub narration: String,
}

#[derive(Debug, Clone, Default)]
pub struct BatchCharacterUpdate {
    pub entity_id: String,
    pub appearance_state: String,
    pub location: String,
    pub status: String,
}

#[derive(Debug, Clone, Default)]
pub struct BatchStateUpdate {
    pub active_scene_id: String,
    pub active_event_id: String,
    pub narrative_progress: String,
    pub character_updates: Vec<BatchCharacterUpdate>,
    pub events_opened: Vec<EventTrace>,
    pub events_resolved: Vec<String>,
    pub alias_additions: Vec<AliasAddition>,
}

#[derive(Debug, Clone, Default)]
pub struct BatchPlan {
    pub frames: Vec<BatchFrame>,
    pub state_update: BatchStateUpdate,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct RollingStoryState {
    pub version: u32,
    /// Frame kế tiếp chưa xử lý (xem `recompute_cursor`).
    pub cursor: Option<usize>,
    pub active_scene: Option<SceneState>,
    /// ARCHIVE toàn bộ scene đã commit (không cap). Active/ended phân biệt bằng
    /// `SceneState.status`; xem `active_scenes()` / `archived_scenes()`.
    pub scenes: Vec<SceneState>,
    pub active_event: Option<EventTrace>,
    pub active_characters: Vec<String>,
    /// KHÔNG evict: nhân vật xuất hiện ở batch xa vẫn giữ (kể cả khi vắng mặt).
    /// Khóa = track id (entity id, hoặc `handle:<name_key>` khi chưa có entity).
    pub character_tracks: BTreeMap<String, CharacterTrack>,
    /// Lịch sử tối đa 3 trạng thái/track, mới nhất ở cuối.
    pub character_appearance_states: BTreeMap<String, Vec<AppearanceState>>,
    /// Cửa sổ 40 dòng thoại gần nhất cho prompt.
    pub recent_dialogues: Vec<DialogueTrace>,
    /// ARCHIVE toàn bộ dòng thoại đã commit (không cap) — L2 chapter memory.
    pub dialogue_archive: Vec<DialogueTrace>,
    /// Cửa sổ 12 event gần nhất cho prompt.
    pub recent_events: Vec<EventTrace>,
    /// ARCHIVE toàn bộ event đã commit (không cap).
    pub event_archive: Vec<EventTrace>,
    /// Mọi event_id chưa ngã ngũ — không evict id chưa resolved.
    pub unresolved_events: Vec<String>,
    pub narrative_progress: String,
    /// Cửa sổ 8 lời kể gần nhất (có cờ `confirmed`).
    pub recent_narration: Vec<NarrationTrace>,
    /// display_name (entity) đã giới thiệu ở lần đầu xuất hiện.
    pub introduced: Vec<String>,

    // ── §22 Pronoun & continuity guard ────────────────────────────────────
    /// Track của chủ thể kể chuyện gần nhất; None = mơ hồ (nhiều chủ thể).
    pub last_narrative_subject_track: Option<String>,
    pub last_speaker_track: Option<String>,
    /// entity_id đã xuất hiện gần đây, cũ → mới.
    pub recent_named_entities: Vec<String>,
    /// Track đang có mặt trong scene hiện tại (không gồm absent/offscreen).
    pub active_scene_tracks: Vec<String>,
    /// Tham chiếu chưa resolve được danh tính (speaker handle, frame...).
    pub unresolved_references: Vec<String>,

    // ── Trace/state commit (SPEC §21, RCA-22) ─────────────────────────────
    /// Trạng thái từng frame đã commit: success | degraded | failed.
    pub frame_status: BTreeMap<usize, String>,
}

impl Default for RollingStoryState {
    fn default() -> Self {
        Self {
            version: ROLLING_VERSION,
            cursor: None,
            active_scene: None,
            scenes: Vec::new(),
            active_event: None,
            active_characters: Vec::new(),
            character_tracks: BTreeMap::new(),
            character_appearance_states: BTreeMap::new(),
            recent_dialogues: Vec::new(),
            dialogue_archive: Vec::new(),
            recent_events: Vec::new(),
            event_archive: Vec::new(),
            unresolved_events: Vec::new(),
            narrative_progress: String::new(),
            recent_narration: Vec::new(),
            introduced: Vec::new(),
            last_narrative_subject_track: None,
            last_speaker_track: None,
            recent_named_entities: Vec::new(),
            active_scene_tracks: Vec::new(),
            unresolved_references: Vec::new(),
            frame_status: BTreeMap::new(),
        }
    }
}

/// File resume: registry đi cùng state để không mất alias học được ở batch trước.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct StateFile {
    pub version: u32,
    pub registry: Vec<EntityRecord>,
    /// id cũ -> id chuẩn (redirect), cần để resolve lại id cũ sau resume.
    pub redirects: BTreeMap<String, String>,
    pub state: RollingStoryState,
}

/// Tham chiếu track tất định: entity nếu resolve được, ngược lại handle ổn định.
struct TrackRef {
    track_id: String,
    entity_id: String,
    display_name: String,
    is_entity: bool,
}

fn track_ref(reg: &EntityRegistry, raw_id: &str, display_name: &str) -> Option<TrackRef> {
    if let Some(id) = reg.resolve_or_unknown(raw_id) {
        let canonical = reg.display_name(&id);
        let name = if canonical.trim().is_empty() {
            display_name.trim().to_string()
        } else {
            canonical.to_string()
        };
        return Some(TrackRef {
            track_id: id.clone(),
            entity_id: id,
            display_name: name,
            is_entity: true,
        });
    }
    // Chưa có entity: giữ track theo handle mô tả. Không merge theo ngoại hình —
    // khóa là chính chuỗi handle đã ổn định; việc gộp danh tính thuộc registry.
    let handle = if display_name.trim().is_empty() {
        raw_id.trim()
    } else {
        display_name.trim()
    };
    let key = name_key(handle);
    if key.is_empty() {
        return None;
    }
    Some(TrackRef {
        track_id: format!("handle:{key}"),
        entity_id: String::new(),
        display_name: handle.to_string(),
        is_entity: false,
    })
}

fn handle_track_key(raw: &str) -> Option<String> {
    let key = name_key(raw);
    if key.is_empty() {
        None
    } else {
        Some(format!("handle:{key}"))
    }
}

impl RollingStoryState {
    pub fn new() -> Self {
        Self::default()
    }

    /// Commit batch SUCCESS (giữ nguyên API cũ cho bench/replay cũ).
    pub fn apply_batch(&mut self, plan: &BatchPlan, reg: &mut EntityRegistry) {
        let _ = self.apply_batch_with_status(plan, reg, BatchStatus::Success);
    }

    /// Commit batch kèm trạng thái stage (SPEC §6.2/§21).
    ///
    /// - SUCCESS: mọi thứ thành confirmed.
    /// - DEGRADED: scene/event/track/dialogue vẫn commit; narration ghi nhưng
    ///   `confirmed = false`; cursor vẫn tiến (frame đã xử lý).
    /// - FAILED: scene/event/track/chỉ dấu cấu trúc vẫn archive, dialogue
    ///   `confirmed = false`, KHÔNG ghi narration, KHÔNG đẩy cursor và không đổi
    ///   `last_speaker_track` / `last_narrative_subject_track`.
    pub fn apply_batch_with_status(
        &mut self,
        plan: &BatchPlan,
        reg: &mut EntityRegistry,
        status: BatchStatus,
    ) -> BatchCommitReport {
        let update = &plan.state_update;
        let mut report = BatchCommitReport {
            status,
            cursor_before: self.cursor,
            ..Default::default()
        };

        // Alias mới (Director đã kiểm bằng chứng; registry tự chặn trùng/ngắn).
        for addition in &update.alias_additions {
            reg.add_alias(&addition.entity_id, &addition.alias);
        }

        let mut frames: Vec<&BatchFrame> = plan.frames.iter().collect();
        frames.sort_by_key(|f| f.frame_index);
        let first_frame = frames.first().map(|f| f.frame_index);
        let last_frame = frames.last().map(|f| f.frame_index);

        // ── Cảnh: commit TẤT CẢ scene trong batch ─────────────────────────
        let (active_scene_id, committed_scenes) =
            self.commit_scenes(&frames, update.active_scene_id.trim());
        report.committed_scenes = committed_scenes;

        // ── Sự kiện: commit mọi frame.event_id + events_opened/resolved ───
        report.committed_events = self.commit_events(
            &frames,
            update,
            &active_scene_id,
            first_frame,
            last_frame,
        );

        // ── Cập nhật nhân vật theo Director ────────────────────────────────
        let batch_start = first_frame.unwrap_or(0);
        for change in &update.character_updates {
            let Some(tref) = track_ref(reg, &change.entity_id, "") else {
                continue;
            };
            self.ensure_track(&tref, batch_start, &active_scene_id);
            if let Some(track) = self.character_tracks.get_mut(&tref.track_id) {
                if !change.location.trim().is_empty() {
                    track.location = change.location.trim().to_string();
                }
                if !change.status.trim().is_empty() {
                    track.status = change.status.trim().to_string();
                }
            }
            if !change.appearance_state.trim().is_empty() {
                self.push_appearance(
                    &tref.track_id,
                    &active_scene_id,
                    batch_start,
                    change.appearance_state.trim(),
                );
            }
            if tref.is_entity {
                reg.note_seen(&tref.track_id, batch_start);
            }
        }

        // ── Frame: nhân vật, hội thoại, chủ thể, lời kể ───────────────────
        let mut batch_tracks: Vec<String> = Vec::new();
        let mut named_seen: Vec<String> = Vec::new();
        let mut batch_last_speaker: Option<String> = None;
        let mut subject: Option<String> = self.last_narrative_subject_track.clone();

        for frame in &frames {
            let frame_scene = if frame.scene_id.trim().is_empty() {
                active_scene_id.clone()
            } else {
                frame.scene_id.trim().to_string()
            };

            let mut present: Vec<String> = Vec::new();
            for character in &frame.characters {
                let Some(tref) = track_ref(reg, &character.entity_id, &character.display_name)
                else {
                    continue;
                };
                self.ensure_track(&tref, frame.frame_index, &frame_scene);
                if let Some(track) = self.character_tracks.get_mut(&tref.track_id) {
                    track.display_name = tref.display_name.clone();
                    if !tref.entity_id.is_empty() {
                        track.entity_id = tref.entity_id.clone();
                    }
                    track.first_seen_frame = track.first_seen_frame.min(frame.frame_index);
                    track.last_seen_frame = track.last_seen_frame.max(frame.frame_index);
                    if !frame_scene.is_empty() {
                        track.last_scene_id = frame_scene.clone();
                    }
                    // Không xoá trạng thái đã biết bằng presence rỗng.
                    if !character.presence.trim().is_empty() {
                        track.status = presence_status(&character.presence);
                    }
                    if track.location.trim().is_empty() && !frame_scene.is_empty() {
                        track.location = frame_scene.clone();
                    }
                    // Track entity nhớ handle đã quan sát (kể cả character-level,
                    // không chỉ dialogue) để lô sau model đổi cách gọi vẫn carry.
                    if tref.is_entity && !character.handle.trim().is_empty() {
                        let key = name_key(&character.handle);
                        if !key.is_empty()
                            && name_key(&track.display_name) != key
                            && !track.handles.iter().any(|h| name_key(h) == key)
                        {
                            track.handles.push(character.handle.trim().to_string());
                            if track.handles.len() > MAX_TRACK_HANDLES {
                                track.handles.remove(0);
                            }
                        }
                    }
                }
                push_unique(&mut batch_tracks, tref.track_id.clone());
                if presence_is_visible(&character.presence) {
                    push_unique(&mut present, tref.track_id.clone());
                }
                if tref.is_entity {
                    reg.note_seen(&tref.track_id, frame.frame_index);
                    push_unique(&mut named_seen, tref.track_id.clone());
                } else {
                    self.push_unresolved_reference(format!(
                        "F{}: nhân vật '{}' chưa có entity",
                        frame.frame_index, tref.display_name
                    ));
                }
            }

            let mut frame_speaker: Option<String> = None;
            for dialogue in &frame.dialogues {
                if dialogue.ocr_id.trim().is_empty() && dialogue.text.trim().is_empty() {
                    continue;
                }
                let ocr_label = if dialogue.ocr_id.trim().is_empty() {
                    format!("F{}:?", frame.frame_index)
                } else {
                    dialogue.ocr_id.trim().to_string()
                };
                let mut speaker = String::new();
                let mut speaker_is_entity = false;
                let mut speaker_handle = String::new();
                if !dialogue.speaker_id.trim().is_empty() {
                    if let Some(tref) = track_ref(reg, &dialogue.speaker_id, "") {
                        speaker = tref.track_id.clone();
                        speaker_is_entity = tref.is_entity;
                        if !tref.is_entity {
                            speaker_handle = tref.display_name.clone();
                        }
                        self.ensure_track(&tref, frame.frame_index, &frame_scene);
                        if let Some(track) = self.character_tracks.get_mut(&speaker) {
                            track.last_spoke_frame = Some(
                                track
                                    .last_spoke_frame
                                    .map_or(frame.frame_index, |f| f.max(frame.frame_index)),
                            );
                            if track.last_scene_id.is_empty() && !frame_scene.is_empty() {
                                track.last_scene_id = frame_scene.clone();
                            }
                        }
                        if speaker_is_entity {
                            reg.note_seen(&speaker, frame.frame_index);
                            push_unique(&mut named_seen, speaker.clone());
                            // Ghi nhớ handle đã quan sát cho track entity để lô sau
                            // dùng lại đúng handle đó vẫn giữ danh tính (carry).
                            let handle = dialogue.speaker_handle.trim();
                            let key = name_key(handle);
                            if !key.is_empty() {
                                if let Some(track) = self.character_tracks.get_mut(&speaker) {
                                    if name_key(&track.display_name) != key
                                        && !track.handles.iter().any(|h| name_key(h) == key)
                                    {
                                        track.handles.push(handle.to_string());
                                        if track.handles.len() > MAX_TRACK_HANDLES {
                                            track.handles.remove(0);
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                let listener = if dialogue.listener_id.trim().is_empty() {
                    String::new()
                } else {
                    match reg.resolve_or_unknown(&dialogue.listener_id) {
                        Some(id) => id,
                        None => handle_track_key(&dialogue.listener_id).unwrap_or_default(),
                    }
                };
                let trace = DialogueTrace {
                    ocr_id: dialogue.ocr_id.clone(),
                    frame_index: frame.frame_index,
                    speaker_id: speaker.clone(),
                    listener_id: listener,
                    kind: dialogue.kind.clone(),
                    excerpt: truncate_chars(dialogue.text.trim(), 80),
                    confirmed: status != BatchStatus::Failed,
                };
                self.recent_dialogues.push(trace.clone());
                // Archive không cap: L2 chapter memory (dialogue history).
                self.dialogue_archive.push(trace);
                if status != BatchStatus::Failed && !speaker.is_empty() {
                    batch_last_speaker = Some(speaker.clone());
                    frame_speaker = Some(speaker.clone());
                }
                if speaker.is_empty() && !dialogue.text.trim().is_empty() {
                    self.push_unresolved_reference(format!(
                        "speaker {ocr_label}: không có id"
                    ));
                } else if !speaker_is_entity && !speaker.is_empty() {
                    self.push_unresolved_reference(format!(
                        "speaker {ocr_label} = {speaker_handle}"
                    ));
                }
            }

            // Chủ thể kể chuyện: chỉ chốt khi duy nhất (SPEC §22).
            if status != BatchStatus::Failed {
                if let Some(spk) = frame_speaker {
                    subject = Some(spk);
                } else if present.len() == 1 {
                    subject = Some(present[0].clone());
                } else if present.len() > 1 {
                    // Nhiều chủ thể có thể được tham chiếu -> không dùng đại từ.
                    subject = None;
                }
            }

            // Lời kể: batch FAILED không được thành narration đã xác nhận.
            if status != BatchStatus::Failed {
                let text = frame.narration.trim();
                if !text.is_empty() {
                    let confirmed = status.is_confirmed();
                    self.note_narration_flagged(frame.frame_index, &frame_scene, text, confirmed);
                    if confirmed {
                        report.narration_confirmed += 1;
                    } else {
                        report.narration_unconfirmed += 1;
                    }
                }
            }

            // Per-frame status (không hạ cấp frame đã SUCCESS).
            let merged = {
                let entry = self
                    .frame_status
                    .entry(frame.frame_index)
                    .or_insert_with(|| status.as_str().to_string());
                if frame_status_rank(entry) < frame_status_rank(status.as_str()) {
                    *entry = status.as_str().to_string();
                }
                entry.clone()
            };
            report.frame_statuses.insert(frame.frame_index, merged);
        }

        if !batch_tracks.is_empty() {
            self.active_characters = batch_tracks;
        }
        if status != BatchStatus::Failed {
            self.last_narrative_subject_track = subject;
            if let Some(spk) = batch_last_speaker {
                self.last_speaker_track = Some(spk);
            }
        }

        // Cửa sổ prompt (archive ở trên không bị cắt).
        while self.recent_dialogues.len() > RECENT_DIALOGUE_WINDOW {
            self.recent_dialogues.remove(0);
        }

        // ── Track đang có mặt trong scene hiện tại ────────────────────────
        if !active_scene_id.is_empty() {
            let mut tracks: Vec<(&String, &CharacterTrack)> = self
                .character_tracks
                .iter()
                .filter(|(_, track)| {
                    track.last_scene_id == active_scene_id && is_visible_status(&track.status)
                })
                .collect();
            tracks.sort_by(|a, b| b.1.last_seen_frame.cmp(&a.1.last_seen_frame));
            self.active_scene_tracks = tracks.into_iter().map(|(key, _)| (*key).clone()).collect();
        }

        for id in named_seen {
            push_unique(&mut self.recent_named_entities, id);
        }
        while self.recent_named_entities.len() > NAMED_ENTITY_WINDOW {
            self.recent_named_entities.remove(0);
        }

        // Fail/attempt không được đẩy cursor; narration_progress cũng chỉ nhận
        // từ batch không FAILED.
        if status != BatchStatus::Failed && !update.narrative_progress.trim().is_empty() {
            self.narrative_progress = update.narrative_progress.trim().to_string();
        }

        self.recompute_cursor();
        report.cursor_after = self.cursor;
        report
    }

    /// Commit mọi scene xuất hiện trong batch (không chỉ scene cuối) và trả về
    /// (scene đang active, danh sách scene đã commit).
    fn commit_scenes(
        &mut self,
        frames: &[&BatchFrame],
        explicit_active: &str,
    ) -> (String, Vec<String>) {
        struct SceneSpan {
            start: usize,
            last: usize,
            location: String,
            time_cue: String,
        }

        let mut spans: BTreeMap<String, SceneSpan> = BTreeMap::new();
        for frame in frames {
            let sid = frame.scene_id.trim();
            if sid.is_empty() {
                continue;
            }
            let entry = spans.entry(sid.to_string()).or_insert_with(|| SceneSpan {
                start: frame.frame_index,
                last: frame.frame_index,
                location: String::new(),
                time_cue: String::new(),
            });
            entry.start = entry.start.min(frame.frame_index);
            entry.last = entry.last.max(frame.frame_index);
            if entry.location.is_empty() && !frame.location.trim().is_empty() {
                entry.location = frame.location.trim().to_string();
            }
            if entry.time_cue.is_empty() && !frame.time_cue.trim().is_empty() {
                entry.time_cue = frame.time_cue.trim().to_string();
            }
        }

        let last_frame_scene = frames
            .iter()
            .rev()
            .find(|f| !f.scene_id.trim().is_empty())
            .map(|f| f.scene_id.trim().to_string());
        let explicit = explicit_active.trim();
        let active_scene_id = if !explicit.is_empty()
            && (spans.contains_key(explicit)
                || self.scenes.iter().any(|s| s.scene_id == explicit))
        {
            explicit.to_string()
        } else if let Some(sid) = last_frame_scene {
            sid
        } else {
            self.active_scene
                .as_ref()
                .map(|s| s.scene_id.clone())
                .unwrap_or_default()
        };

        let committed: Vec<String> = spans.keys().cloned().collect();
        for (sid, span) in &spans {
            if let Some(scene) = self.scenes.iter_mut().find(|s| &s.scene_id == sid) {
                if !span.location.is_empty() {
                    scene.location = span.location.clone();
                }
                if !span.time_cue.is_empty() {
                    scene.time_cue = span.time_cue.clone();
                }
                scene.start_frame = scene.start_frame.min(span.start);
                scene.last_frame = scene.last_frame.max(span.last);
            } else {
                // Archive: KHÔNG cap. Cửa sổ prompt lấy qua `recent_scenes`.
                self.scenes.push(SceneState {
                    scene_id: sid.clone(),
                    location: span.location.clone(),
                    time_cue: span.time_cue.clone(),
                    start_frame: span.start,
                    last_frame: span.last,
                    status: "active".to_string(),
                });
            }
        }

        if !active_scene_id.is_empty() {
            let active_start = self
                .scenes
                .iter()
                .find(|s| s.scene_id == active_scene_id)
                .map(|s| s.start_frame);
            for scene in self.scenes.iter_mut() {
                if scene.scene_id == active_scene_id {
                    scene.status = "active".to_string();
                } else if scene.status == "active" {
                    if let Some(start) = active_start {
                        if scene.last_frame < start {
                            scene.status = "ended".to_string();
                        }
                    }
                }
            }
            self.active_scene = self
                .scenes
                .iter()
                .find(|s| s.scene_id == active_scene_id)
                .cloned();
        }

        (active_scene_id, committed)
    }

    /// Commit mọi `frame.event_id` hợp lệ + `events_opened` / `events_resolved`.
    ///
    /// start/last lấy từ frame thật của event (không suy ra từ biên lô).
    fn commit_events(
        &mut self,
        frames: &[&BatchFrame],
        update: &BatchStateUpdate,
        active_scene_id: &str,
        first_frame: Option<usize>,
        last_frame: Option<usize>,
    ) -> Vec<String> {
        struct EventSpan {
            start: usize,
            last: usize,
            scene_id: String,
            summary: String,
        }

        let mut spans: BTreeMap<String, EventSpan> = BTreeMap::new();
        for frame in frames {
            let eid = frame.event_id.trim();
            if eid.is_empty() {
                continue;
            }
            let entry = spans.entry(eid.to_string()).or_insert_with(|| EventSpan {
                start: frame.frame_index,
                last: frame.frame_index,
                scene_id: String::new(),
                summary: String::new(),
            });
            entry.start = entry.start.min(frame.frame_index);
            entry.last = entry.last.max(frame.frame_index);
            if entry.scene_id.is_empty() {
                entry.scene_id = frame.scene_id.trim().to_string();
            }
            if entry.summary.is_empty() && !frame.core_message.trim().is_empty() {
                entry.summary = truncate_chars(frame.core_message.trim(), 140);
            }
        }

        let mut committed: Vec<String> = Vec::new();
        for (eid, span) in &spans {
            committed.push(eid.clone());
            let scene = if span.scene_id.is_empty() {
                active_scene_id.to_string()
            } else {
                span.scene_id.clone()
            };
            self.upsert_event(EventTrace {
                event_id: eid.clone(),
                scene_id: scene,
                start_frame: span.start,
                last_frame: span.last,
                summary: span.summary.clone(),
                status: "open".to_string(),
            });
        }

        let batch_start = first_frame.unwrap_or(0);
        let batch_last = last_frame.unwrap_or(batch_start);
        for opened in &update.events_opened {
            let eid = opened.event_id.trim();
            if eid.is_empty() {
                continue;
            }
            push_unique(&mut committed, eid.to_string());
            let mut event = opened.clone();
            event.event_id = eid.to_string();
            if event.scene_id.trim().is_empty() {
                event.scene_id = active_scene_id.to_string();
            }
            if event.start_frame == 0 {
                event.start_frame = batch_start;
            }
            if event.last_frame < event.start_frame {
                event.last_frame = batch_last;
            }
            // Event đã có frame thật trong batch: giữ range từ frame, không suy
            // ra từ biên lô (RCA-14).
            if let Some(span) = spans.get(eid) {
                event.start_frame = span.start;
                event.last_frame = span.last;
            }
            if event.status.trim().is_empty() {
                event.status = "open".to_string();
            }
            self.upsert_event(event);
        }

        for resolved in &update.events_resolved {
            for event in self
                .event_archive
                .iter_mut()
                .chain(self.recent_events.iter_mut())
            {
                if &event.event_id == resolved {
                    event.status = "resolved".to_string();
                }
            }
        }

        // Rebuild unresolved: giữ mọi id chưa resolved, không evict theo cap.
        let mut unresolved: Vec<String> = Vec::new();
        for event in self.event_archive.iter().chain(self.recent_events.iter()) {
            if event.status != "resolved"
                && !unresolved.iter().any(|id| id == &event.event_id)
            {
                unresolved.push(event.event_id.clone());
            }
        }
        for id in &self.unresolved_events {
            let known = self.event_archive.iter().any(|e| &e.event_id == id)
                || self.recent_events.iter().any(|e| &e.event_id == id);
            if !known && !unresolved.iter().any(|existing| existing == id) {
                unresolved.push(id.clone());
            }
        }
        self.unresolved_events = unresolved;

        if !update.active_event_id.trim().is_empty() {
            if let Some(event) = self
                .event_archive
                .iter()
                .find(|e| e.event_id == update.active_event_id.trim())
                .cloned()
            {
                self.active_event = Some(event);
            }
        }
        if self
            .active_event
            .as_ref()
            .is_some_and(|e| e.status == "resolved")
        {
            self.active_event = None;
        }
        if self.active_event.is_none() {
            self.active_event = self
                .event_archive
                .iter()
                .filter(|e| e.status != "resolved")
                .max_by_key(|e| e.last_frame)
                .cloned();
        }

        committed
    }

    fn upsert_event(&mut self, incoming: EventTrace) {
        merge_event_into(&mut self.event_archive, &incoming);
        merge_event_into(&mut self.recent_events, &incoming);
        // Cửa sổ prompt giữ 12 event có last_frame mới nhất (archive vẫn đủ).
        if self.recent_events.len() > RECENT_EVENT_WINDOW {
            self.recent_events.sort_by_key(|event| event.last_frame);
            let drop = self.recent_events.len() - RECENT_EVENT_WINDOW;
            self.recent_events.drain(0..drop);
        }
    }

    fn ensure_track(&mut self, tref: &TrackRef, frame: usize, scene: &str) -> bool {
        if self.character_tracks.contains_key(&tref.track_id) {
            return false;
        }
        self.character_tracks.insert(
            tref.track_id.clone(),
            CharacterTrack {
                entity_id: tref.entity_id.clone(),
                display_name: tref.display_name.clone(),
                first_seen_frame: frame,
                last_seen_frame: frame,
                last_scene_id: scene.to_string(),
                location: scene.to_string(),
                status: "unknown".to_string(),
                ..Default::default()
            },
        );
        // Chỉ tên entity mới được coi là "đã giới thiệu"; handle mô tả không phải tên.
        if tref.is_entity && !tref.display_name.trim().is_empty() {
            push_unique(&mut self.introduced, tref.display_name.clone());
        }
        true
    }

    fn push_appearance(&mut self, track_id: &str, scene_id: &str, frame: usize, appearance: &str) {
        let list = self
            .character_appearance_states
            .entry(track_id.to_string())
            .or_default();
        if list
            .last()
            .is_some_and(|last| last.appearance == appearance)
        {
            return;
        }
        list.push(AppearanceState {
            scene_id: scene_id.to_string(),
            frame,
            appearance: appearance.to_string(),
        });
        while list.len() > 3 {
            list.remove(0);
        }
    }

    fn push_unresolved_reference(&mut self, entry: String) {
        if entry.trim().is_empty() {
            return;
        }
        push_unique(&mut self.unresolved_references, entry);
        while self.unresolved_references.len() > UNRESOLVED_REF_WINDOW {
            self.unresolved_references.remove(0);
        }
    }

    /// Cursor chỉ nhảy qua dãy frame liên tiếp đã xử lý (SUCCESS/DEGRADED);
    /// frame FAILED giữ cursor lại để resume xử lý lại (RCA-22).
    fn recompute_cursor(&mut self) {
        let Some(&first) = self.frame_status.keys().next() else {
            return;
        };
        let mut next = first;
        loop {
            match self.frame_status.get(&next) {
                Some(state) if state == "success" || state == "degraded" => next += 1,
                _ => break,
            }
        }
        let previous = self.cursor.unwrap_or(next);
        self.cursor = Some(previous.max(next));
    }

    /// Ghi lời kể đã xác nhận (API cũ).
    pub fn note_narration(&mut self, frame: usize, scene_id: &str, text: &str) {
        self.note_narration_flagged(frame, scene_id, text, true);
    }

    /// Ghi lời kể kèm cờ xác nhận. Batch lỗi không được thành confirmed state.
    pub fn note_narration_flagged(
        &mut self,
        frame: usize,
        scene_id: &str,
        text: &str,
        confirmed: bool,
    ) {
        let text = text.trim();
        if text.is_empty() {
            return;
        }
        self.recent_narration.push(NarrationTrace {
            frame_index: frame,
            scene_id: scene_id.to_string(),
            text: text.to_string(),
            confirmed,
        });
        while self.recent_narration.len() > RECENT_NARRATION_WINDOW {
            self.recent_narration.remove(0);
        }
    }

    pub fn confirmed_narration(&self) -> impl DoubleEndedIterator<Item = &NarrationTrace> {
        self.recent_narration.iter().filter(|trace| trace.confirmed)
    }

    /// Câu kể lặp ý trong cùng cảnh. Không bao giờ áp cho câu chứa ngoặc kép
    /// (thoại lặp có chủ ý giữ nguyên) và không dựa vào lời kể chưa xác nhận.
    pub fn is_narration_repeat(&self, scene_id: &str, candidate: &str) -> bool {
        let candidate = candidate.trim();
        if candidate.is_empty() || candidate.contains('"') {
            return false;
        }
        if content_tokens(candidate).len() < 5 {
            return false;
        }
        let scene = scene_id.trim();
        self.recent_narration
            .iter()
            .filter(|recent| recent.confirmed && recent.scene_id.trim() == scene)
            .any(|recent| text_overlap(&recent.text, candidate) >= 0.8)
    }

    /// Scene archive gần nhất (theo last_frame) — cửa sổ cho prompt.
    pub fn recent_scenes(&self, limit: usize) -> Vec<&SceneState> {
        let mut scenes: Vec<&SceneState> = self.scenes.iter().collect();
        scenes.sort_by(|a, b| b.last_frame.cmp(&a.last_frame));
        scenes.truncate(limit);
        scenes
    }

    pub fn active_scenes(&self) -> Vec<&SceneState> {
        self.scenes
            .iter()
            .filter(|scene| scene.status == "active")
            .collect()
    }

    pub fn archived_scenes(&self) -> Vec<&SceneState> {
        self.scenes
            .iter()
            .filter(|scene| scene.status == "ended")
            .collect()
    }

    pub fn failed_frames(&self) -> Vec<usize> {
        self.frame_status
            .iter()
            .filter(|(_, status)| status.as_str() == "failed")
            .map(|(frame, _)| *frame)
            .collect()
    }

    /// Track mà đại từ ở vị trí hiện tại có thể trỏ tới DUY NHẤT; None = mơ hồ.
    pub fn pronoun_track(&self) -> Option<&str> {
        if self.active_scene_tracks.len() == 1 {
            return self.active_scene_tracks.first().map(String::as_str);
        }
        if self.active_scene_tracks.len() > 1 {
            return None;
        }
        self.last_narrative_subject_track.as_deref()
    }

    fn track_display(&self, reg: &EntityRegistry, track_id: &str) -> String {
        if track_id.is_empty() {
            return "?".to_string();
        }
        let canonical = reg.display_name(track_id);
        if !canonical.is_empty() {
            return canonical.to_string();
        }
        if let Some(track) = self.character_tracks.get(track_id) {
            return track.display_name.clone();
        }
        track_id
            .strip_prefix("handle:")
            .unwrap_or(track_id)
            .to_string()
    }

    fn event_summary(&self, event_id: &str) -> &str {
        self.recent_events
            .iter()
            .find(|e| e.event_id == event_id)
            .or_else(|| self.event_archive.iter().find(|e| e.event_id == event_id))
            .map(|e| e.summary.as_str())
            .unwrap_or("")
    }

    fn event_last_frame(&self, event_id: &str) -> usize {
        self.recent_events
            .iter()
            .find(|e| e.event_id == event_id)
            .or_else(|| self.event_archive.iter().find(|e| e.event_id == event_id))
            .map(|e| e.last_frame)
            .unwrap_or(0)
    }

    /// Khối ngữ cảnh xuyên batch cho prompt. `cap` là trần ký tự.
    /// Chỉ giới hạn context — archive trong state không bị cắt.
    pub fn prompt_block(&self, reg: &EntityRegistry, cap: usize) -> String {
        let mut out = String::new();
        out.push_str("TRẠNG THÁI TRUYỆN TÍCH LUỸ:\n");
        if let Some(scene) = &self.active_scene {
            out.push_str(&format!(
                "Cảnh hiện tại: {} ({} → frame {}) {}{}\n",
                if scene.scene_id.is_empty() {
                    "?"
                } else {
                    &scene.scene_id
                },
                scene.start_frame,
                scene.last_frame,
                if scene.location.is_empty() {
                    String::new()
                } else {
                    format!("| {}", scene.location)
                },
                if scene.time_cue.is_empty() {
                    String::new()
                } else {
                    format!(" | {}", scene.time_cue)
                }
            ));
        }
        let active_scene_id = self
            .active_scene
            .as_ref()
            .map(|s| s.scene_id.clone())
            .unwrap_or_default();
        let previous: Vec<&SceneState> = self
            .recent_scenes(4)
            .into_iter()
            .filter(|s| s.scene_id != active_scene_id)
            .take(3)
            .collect();
        if !previous.is_empty() {
            let parts: Vec<String> = previous
                .iter()
                .map(|s| format!("{} ({}–{})", s.scene_id, s.start_frame, s.last_frame))
                .collect();
            out.push_str(&format!("Cảnh trước: {}\n", parts.join("; ")));
        }
        if let Some(event) = &self.active_event {
            out.push_str(&format!(
                "Sự kiện hiện tại: {}: {}\n",
                event.event_id,
                truncate_chars(event.summary.trim(), 100)
            ));
        }
        if !self.narrative_progress.is_empty() {
            out.push_str(&format!("Tiến trình: {}\n", self.narrative_progress));
        }
        let mut tracks: Vec<(&String, &CharacterTrack)> = self.character_tracks.iter().collect();
        tracks.sort_by(|a, b| b.1.last_seen_frame.cmp(&a.1.last_seen_frame));
        out.push_str("Nhân vật:\n");
        for (key, track) in tracks.iter().take(PROMPT_TRACK_LIMIT) {
            let appearance = self
                .character_appearance_states
                .get(key.as_str())
                .and_then(|list| list.last())
                .map(|a| a.appearance.clone())
                .unwrap_or_default();
            out.push_str(&format!(
                "- {} [{}] {} | lần cuối frame {}{}{}{}\n",
                track.display_name,
                if track.entity_id.is_empty() {
                    "track"
                } else {
                    track.entity_id.as_str()
                },
                if track.status.is_empty() {
                    "unknown"
                } else {
                    track.status.as_str()
                },
                track.last_seen_frame,
                if track.last_scene_id.is_empty() {
                    String::new()
                } else {
                    format!(" | cảnh {}", track.last_scene_id)
                },
                match track.last_spoke_frame {
                    Some(frame) => format!(" | nói frame {frame}"),
                    None => String::new(),
                },
                if appearance.is_empty() {
                    String::new()
                } else {
                    format!(" | tạo hình: {appearance}")
                },
            ));
            if out.chars().count() > cap {
                break;
            }
            if let Some(action) = track.recent_actions.last() {
                out.push_str(&format!("  hành động gần: {action}\n"));
            }
        }
        if !self.active_scene_tracks.is_empty() {
            let names: Vec<String> = self
                .active_scene_tracks
                .iter()
                .map(|id| self.track_display(reg, id))
                .collect();
            out.push_str(&format!("Đang trong cảnh: {}\n", names.join(", ")));
        }
        if let Some(track) = &self.last_narrative_subject_track {
            out.push_str(&format!(
                "Chủ thể kể chuyện gần nhất: {}\n",
                self.track_display(reg, track)
            ));
        }
        if let Some(track) = &self.last_speaker_track {
            out.push_str(&format!(
                "Người nói gần nhất: {}\n",
                self.track_display(reg, track)
            ));
        }
        if !self.recent_named_entities.is_empty() {
            let names: Vec<String> = self
                .recent_named_entities
                .iter()
                .rev()
                .take(8)
                .map(|id| self.track_display(reg, id))
                .collect();
            out.push_str(&format!("Tên đã xuất hiện: {}\n", names.join(", ")));
        }
        if !self.unresolved_references.is_empty() {
            out.push_str("Tham chiếu chưa rõ danh tính:\n");
            for reference in self.unresolved_references.iter().rev().take(8).rev() {
                out.push_str(&format!("- {reference}\n"));
                if out.chars().count() > cap {
                    break;
                }
            }
        }
        if !self.unresolved_events.is_empty() {
            out.push_str("Sự kiện chưa ngã ngũ:\n");
            // Mới nhất trước (theo last_frame); archive vẫn giữ toàn bộ.
            let mut unresolved: Vec<&String> = self.unresolved_events.iter().collect();
            unresolved.sort_by_key(|id| std::cmp::Reverse(self.event_last_frame(id.as_str())));
            for id in unresolved.into_iter().take(12) {
                let summary = self.event_summary(id);
                if summary.is_empty() {
                    out.push_str(&format!("- {id}\n"));
                } else {
                    out.push_str(&format!("- {id}: {}\n", truncate_chars(summary, 100)));
                }
                if out.chars().count() > cap {
                    break;
                }
            }
        }
        let confirmed_dialogues: Vec<&DialogueTrace> = self
            .recent_dialogues
            .iter()
            .filter(|dialogue| dialogue.confirmed)
            .collect();
        if !confirmed_dialogues.is_empty() {
            out.push_str("Hội thoại gần:\n");
            for dialogue in confirmed_dialogues.iter().rev().take(10).rev() {
                out.push_str(&format!(
                    "- F{} {}: {}\n",
                    dialogue.frame_index,
                    self.track_display(reg, &dialogue.speaker_id),
                    truncate_chars(&dialogue.excerpt, 80)
                ));
                if out.chars().count() > cap {
                    break;
                }
            }
        }
        let confirmed_narration: Vec<&NarrationTrace> = self.confirmed_narration().collect();
        if !confirmed_narration.is_empty() {
            out.push_str("Lời kể gần (không lặp ý):\n");
            for narration in confirmed_narration.iter().rev().take(4).rev() {
                out.push_str(&format!(
                    "- F{}: {}\n",
                    narration.frame_index,
                    truncate_chars(&narration.text, 120)
                ));
                if out.chars().count() > cap {
                    break;
                }
            }
        }
        if out.chars().count() > cap {
            out = out.chars().take(cap).collect();
            out.push('…');
        }
        out
    }

    pub fn to_json(&self) -> String {
        serde_json::to_string(self).unwrap_or_default()
    }

    pub fn load_json(text: &str) -> Option<Self> {
        let state: Self = serde_json::from_str(text).ok()?;
        if state.version != ROLLING_VERSION {
            return None;
        }
        Some(state)
    }

    pub fn state_file(&self, reg: &EntityRegistry) -> StateFile {
        StateFile {
            version: ROLLING_VERSION,
            registry: reg.snapshot(),
            redirects: reg.redirects().clone(),
            state: self.clone(),
        }
    }

    pub fn load_state_file(text: &str, reg: &mut EntityRegistry) -> Option<Self> {
        let file: StateFile = serde_json::from_str(text).ok()?;
        if file.version != ROLLING_VERSION {
            return None;
        }
        reg.load_snapshot(file.registry);
        reg.load_redirects(file.redirects);
        Some(file.state)
    }
}

fn merge_event_into(list: &mut Vec<EventTrace>, incoming: &EventTrace) {
    if let Some(existing) = list.iter_mut().find(|e| e.event_id == incoming.event_id) {
        merge_event(existing, incoming);
    } else {
        list.push(incoming.clone());
    }
}

fn merge_event(dst: &mut EventTrace, src: &EventTrace) {
    if !src.scene_id.trim().is_empty() {
        dst.scene_id = src.scene_id.clone();
    }
    if dst.summary.trim().is_empty() && !src.summary.trim().is_empty() {
        dst.summary = src.summary.clone();
    }
    dst.start_frame = dst.start_frame.min(src.start_frame);
    dst.last_frame = dst.last_frame.max(src.last_frame);
    // 'resolved' là trạng thái dính: không mở lại event đã ngã ngũ.
    if !src.status.trim().is_empty()
        && dst.status != "resolved"
        && dst.status != src.status
    {
        dst.status = src.status.clone();
    }
}

/// Overlap coefficient = |A∩B| / min(|A|,|B|) trên content token (>=2 ký tự,
/// bỏ stopword ngắn). 0 khi một bên rỗng.
pub fn text_overlap(a: &str, b: &str) -> f32 {
    let ta = content_tokens(a);
    let tb = content_tokens(b);
    if ta.is_empty() || tb.is_empty() {
        return 0.0;
    }
    let mut common = 0usize;
    let mut used = vec![false; tb.len()];
    for token in &ta {
        if let Some(pos) = tb.iter().enumerate().position(|(i, other)| {
            !used[i] && other == token
        }) {
            used[pos] = true;
            common += 1;
        }
    }
    common as f32 / ta.len().min(tb.len()) as f32
}

const STOPWORDS: &[&str] = &[
    "và", "của", "là", "có", "một", "những", "các", "cho", "với", "thì", "mà", "đã",
    "đang", "sẽ", "trong", "nhưng", "nên", "vì", "khi", "rồi", "này", "đó", "kia", "ấy",
];

fn content_tokens(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|word| word.chars().count() >= 2)
        .filter(|word| !STOPWORDS.contains(word))
        .map(str::to_string)
        .collect()
}

fn presence_status(presence: &str) -> String {
    match presence.trim().to_lowercase().as_str() {
        "full" | "in_frame" | "active" => "active",
        "partial" => "partial",
        "offscreen" => "offscreen",
        "mentioned" | "absent" => "absent",
        other if other.is_empty() => "unknown",
        other => other,
    }
    .to_string()
}

fn presence_is_visible(presence: &str) -> bool {
    matches!(
        presence.trim().to_lowercase().as_str(),
        "" | "full" | "in_frame" | "active" | "partial"
    )
}

fn is_visible_status(status: &str) -> bool {
    !matches!(status, "absent" | "offscreen" | "mentioned")
}

fn frame_status_rank(status: &str) -> u8 {
    match status {
        "success" => 2,
        "degraded" => 1,
        _ => 0,
    }
}

fn push_unique(list: &mut Vec<String>, value: String) {
    if value.trim().is_empty() {
        return;
    }
    if !list.iter().any(|existing| existing == &value) {
        list.push(value);
    }
}

fn truncate_chars(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        return text.to_string();
    }
    let mut out: String = text.chars().take(max).collect();
    out.push('…');
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::entity_registry::EntityRegistry;

    fn registry() -> (EntityRegistry, String, String) {
        let mut reg = EntityRegistry::new();
        let thuy = reg.insert_record("Thủy Vân", &[], "", "", "", "story_art");
        let mat = reg.insert_record("Tô Tiểu Mạt", &[], "", "", "", "story_art");
        (reg, thuy, mat)
    }

    fn frame(
        index: usize,
        scene: &str,
        characters: &[(&str, &str)],
        narration: &str,
    ) -> BatchFrame {
        BatchFrame {
            frame_index: index,
            scene_id: scene.to_string(),
            characters: characters
                .iter()
                .map(|(id, presence)| BatchCharacter {
                    entity_id: id.to_string(),
                    display_name: String::new(),
                    handle: String::new(),
                    presence: presence.to_string(),
                })
                .collect(),
            narration: narration.to_string(),
            ..Default::default()
        }
    }

    fn batch(index: usize, scene: &str, characters: &[(&str, &str)], narration: &str) -> BatchPlan {
        BatchPlan {
            frames: vec![frame(index, scene, characters, narration)],
            state_update: BatchStateUpdate {
                active_scene_id: scene.to_string(),
                ..Default::default()
            },
        }
    }

    fn single(plan_frame: BatchFrame) -> BatchPlan {
        BatchPlan {
            frames: vec![plan_frame],
            state_update: BatchStateUpdate::default(),
        }
    }

    fn handle_char(handle: &str, presence: &str) -> BatchCharacter {
        BatchCharacter {
            entity_id: handle.to_string(),
            display_name: handle.to_string(),
            handle: handle.to_string(),
            presence: presence.to_string(),
        }
    }

    #[test]
    fn character_tracks_survive_many_batches() {
        let (mut reg, thuy, mat) = registry();
        let mut state = RollingStoryState::default();
        state.apply_batch(&batch(0, "s1", &[(&thuy, "full")], ""), &mut reg);
        for i in 1..6 {
            state.apply_batch(&batch(i, "s1", &[(&mat, "full")], ""), &mut reg);
        }
        let track = state.character_tracks.get(&thuy).expect("track còn");
        assert_eq!(track.last_seen_frame, 0);
        assert_eq!(state.character_tracks.get(&mat).unwrap().last_seen_frame, 5);
        assert_eq!(state.cursor, Some(6));
        assert!(state.introduced.contains(&"Thủy Vân".to_string()));
    }

    #[test]
    fn appearance_states_keep_last_three() {
        let (mut reg, _, mat) = registry();
        let mut state = RollingStoryState::default();
        for (i, appearance) in ["áo trắng", "áo đen", "áo đỏ", "áo xanh"].iter().enumerate() {
            let mut plan = batch(i, "s1", &[(&mat, "full")], "");
            plan.state_update.character_updates.push(BatchCharacterUpdate {
                entity_id: mat.clone(),
                appearance_state: appearance.to_string(),
                ..Default::default()
            });
            state.apply_batch(&plan, &mut reg);
        }
        let list = state.character_appearance_states.get(&mat).unwrap();
        assert_eq!(list.len(), 3);
        assert_eq!(list.last().unwrap().appearance, "áo xanh");
        assert_eq!(list.first().unwrap().appearance, "áo đen");
    }

    #[test]
    fn recent_narration_is_capped_at_eight() {
        let mut state = RollingStoryState::default();
        for frame in 0..12 {
            state.note_narration(frame, "s1", &format!("Lời kể số {frame} khác nhau."));
        }
        assert_eq!(state.recent_narration.len(), RECENT_NARRATION_WINDOW);
        assert_eq!(state.recent_narration.first().unwrap().frame_index, 4);
        assert!(state.recent_narration.iter().all(|n| n.confirmed));
    }

    #[test]
    fn narration_repeat_uses_overlap_not_jaccard() {
        let mut state = RollingStoryState::default();
        state.note_narration(42, "s1", "Hắn lùi chân phải về sau trên mặt đất.");
        // Gần trùng (0.889) -> lặp.
        assert!(state.is_narration_repeat("s1", "Hắn lùi chân phải về sau trên nền đất."));
        // Đổi cảnh -> không lặp.
        assert!(!state.is_narration_repeat("s2", "Hắn lùi chân phải về sau trên nền đất."));
        // Thoại lặp có chủ ý không bao giờ bị coi là lặp.
        state.note_narration(35, "s1", "\"ĐỪNG COI THƯỜNG NGƯỜI KHÁC!\"");
        assert!(!state.is_narration_repeat("s1", "\"ĐỪNG COI THƯỜNG NGƯỜI KHÁC!\""));
    }

    #[test]
    fn pose_caption_pair_is_not_a_narration_repeat() {
        let mut state = RollingStoryState::default();
        state.note_narration(42, "s1", "Kẻ lạ bước chân trái tới.");
        // F42/F43 mô tả hai tư thế khác nhau: overlap 0.5, không phải lặp ý.
        assert!(!state.is_narration_repeat("s1", "Hắn lùi chân phải về sau."));
    }

    #[test]
    fn text_overlap_symmetric_coefficient() {
        assert!((text_overlap("một hai ba bốn năm", "một hai ba bốn năm sáu") - 1.0).abs() < 1e-6);
        assert!(text_overlap("một hai ba bốn năm", "sáu bảy tám chín mười") < 0.8);
        assert_eq!(text_overlap("", "gì đó"), 0.0);
    }

    #[test]
    fn events_resolution_updates_unresolved() {
        let (mut reg, _, _) = registry();
        let mut state = RollingStoryState::default();
        let mut plan = batch(0, "s1", &[], "");
        plan.state_update.events_opened.push(EventTrace {
            event_id: "ev1".to_string(),
            scene_id: "s1".to_string(),
            start_frame: 0,
            last_frame: 2,
            summary: "Hai người đối mặt.".to_string(),
            status: "open".to_string(),
        });
        state.apply_batch(&plan, &mut reg);
        assert!(state.unresolved_events.contains(&"ev1".to_string()));
        let mut resolve = batch(3, "s1", &[], "");
        resolve.state_update.events_resolved.push("ev1".to_string());
        state.apply_batch(&resolve, &mut reg);
        assert!(!state.unresolved_events.contains(&"ev1".to_string()));
        assert_eq!(state.recent_events[0].status, "resolved");
        assert_eq!(state.event_archive[0].status, "resolved");
    }

    #[test]
    fn state_file_round_trip_keeps_cursor_and_learned_alias() {
        let (mut reg, _, mat) = registry();
        let mut state = RollingStoryState::default();
        let mut plan = batch(0, "s1", &[(&mat, "full")], "Lời kể đầu.");
        plan.state_update.alias_additions.push(AliasAddition {
            entity_id: mat.clone(),
            alias: "Mạt Mạt".to_string(),
            evidence_ocr_id: "F0:0".to_string(),
        });
        state.apply_batch(&plan, &mut reg);
        assert_eq!(reg.resolve("Mạt Mạt").unwrap().entity_id, mat);

        let text = serde_json::to_string(&state.state_file(&reg)).unwrap();
        let mut restored_reg = EntityRegistry::new();
        let restored = RollingStoryState::load_state_file(&text, &mut restored_reg)
            .expect("state file hợp lệ");
        assert_eq!(restored.cursor, Some(1));
        assert_eq!(restored.recent_narration.len(), 1);
        assert_eq!(restored_reg.resolve("Mạt Mạt").unwrap().entity_id, mat);
        let _ = restored.to_json();
    }

    #[test]
    fn wrong_version_is_rejected() {
        let mut state = RollingStoryState::default();
        state.version = 99;
        assert!(RollingStoryState::load_json(&state.to_json()).is_none());
    }

    #[test]
    fn prompt_block_contains_tracks_and_unresolved_events() {
        let (mut reg, thuy, _) = registry();
        let mut state = RollingStoryState::default();
        let mut plan = batch(0, "s1", &[(&thuy, "full")], "");
        plan.state_update.narrative_progress = "Mở màn đối đầu.".to_string();
        plan.state_update.events_opened.push(EventTrace {
            event_id: "ev1".to_string(),
            summary: "Thủy Vân chất vấn.".to_string(),
            ..Default::default()
        });
        state.apply_batch(&plan, &mut reg);
        let block = state.prompt_block(&reg, 2000);
        assert!(block.contains("Thủy Vân"), "{block}");
        assert!(block.contains("Mở màn đối đầu."), "{block}");
        assert!(block.contains("ev1"), "{block}");
    }

    // ── SPEC §21: commit archive ─────────────────────────────────────────

    #[test]
    fn commits_every_scene_in_one_batch_not_only_last() {
        let (mut reg, thuy, mat) = registry();
        let mut state = RollingStoryState::default();
        let plan = BatchPlan {
            frames: vec![
                frame(0, "S1", &[(&thuy, "full")], "Mở màn."),
                frame(1, "S1", &[(&thuy, "full")], ""),
                frame(2, "S2", &[(&mat, "full")], ""),
                frame(3, "S3", &[(&mat, "partial")], ""),
            ],
            state_update: BatchStateUpdate::default(),
        };
        let report =
            state.apply_batch_with_status(&plan, &mut reg, BatchStatus::Success);

        assert_eq!(report.committed_scenes.len(), 3);
        assert_eq!(state.scenes.len(), 3, "{:?}", state.scenes);
        let s1 = state.scenes.iter().find(|s| s.scene_id == "S1").unwrap();
        assert_eq!((s1.start_frame, s1.last_frame), (0, 1));
        assert_eq!(s1.status, "ended");
        assert_eq!(
            state.scenes.iter().find(|s| s.scene_id == "S2").unwrap().status,
            "ended"
        );
        // Scene cuối batch là active.
        assert_eq!(state.active_scene.as_ref().unwrap().scene_id, "S3");
        assert_eq!(state.active_scenes().len(), 1);
        assert_eq!(state.archived_scenes().len(), 2);
        assert_eq!(
            state.active_scene_tracks,
            vec![mat.clone()],
            "chỉ nhân vật của S3 còn trong cảnh hiện tại"
        );
    }

    #[test]
    fn scene_archive_is_never_truncated() {
        let (mut reg, thuy, _) = registry();
        let mut state = RollingStoryState::default();
        for i in 0..20 {
            let plan = single(frame(i, &format!("S{}", i + 1), &[(&thuy, "full")], ""));
            state.apply_batch(&plan, &mut reg);
        }
        assert_eq!(state.scenes.len(), 20, "archive không bị cap còn 8");
        assert_eq!(state.archived_scenes().len(), 19);
        assert_eq!(state.recent_scenes(8).len(), RECENT_SCENE_WINDOW);
        assert_eq!(state.recent_scenes(8)[0].scene_id, "S20");
        assert_eq!(state.active_scenes().len(), 1);
        assert_eq!(state.active_scene.as_ref().unwrap().scene_id, "S20");
    }

    #[test]
    fn event_archive_is_not_truncated_and_unresolved_never_evicted() {
        let (mut reg, _, _) = registry();
        let mut state = RollingStoryState::default();
        let mut frames = Vec::new();
        for i in 0..20 {
            let mut f = frame(i, "S1", &[], "");
            f.event_id = format!("EV_{i}");
            f.core_message = format!("Tóm tắt sự kiện {i}.");
            frames.push(f);
        }
        state.apply_batch(&single_plan(frames), &mut reg);

        assert_eq!(state.event_archive.len(), 20, "event archive không cap");
        assert_eq!(state.unresolved_events.len(), 20, "không evict id chưa resolved");
        assert_eq!(state.recent_events.len(), RECENT_EVENT_WINDOW);
        // Summary vẫn tra được từ archive sau khi ra khỏi cửa sổ prompt.
        assert_eq!(state.event_summary("EV_0"), "Tóm tắt sự kiện 0.");
        let block = state.prompt_block(&reg, 4000);
        assert!(block.contains("Sự kiện chưa ngã ngũ"), "{block}");
    }

    #[test]
    fn events_are_committed_from_frames_not_only_events_opened() {
        let (mut reg, thuy, mat) = registry();
        let mut state = RollingStoryState::default();
        let mut f0 = frame(0, "S1", &[(&thuy, "full")], "");
        f0.event_id = "EV_S1".to_string();
        f0.core_message = "Mở màn đối đầu".to_string();
        let mut f1 = frame(1, "S1", &[(&thuy, "full")], "");
        f1.event_id = "EV_S1".to_string();
        let mut f2 = frame(2, "S2", &[(&mat, "full")], "");
        f2.event_id = "EV_S2".to_string();
        state.apply_batch(&single_plan(vec![f0, f1, f2]), &mut reg);

        assert_eq!(state.event_archive.len(), 2);
        let ev1 = state
            .event_archive
            .iter()
            .find(|e| e.event_id == "EV_S1")
            .expect("EV_S1 phải được commit từ frame");
        assert_eq!((ev1.start_frame, ev1.last_frame), (0, 1));
        assert_eq!(ev1.scene_id, "S1");
        assert!(state.unresolved_events.iter().any(|id| id == "EV_S1"));
        assert!(state.unresolved_events.iter().any(|id| id == "EV_S2"));
    }

    // ── SPEC §21: track vắng mặt ─────────────────────────────────────────

    #[test]
    fn track_survives_absence_and_reappears_as_same_identity() {
        let (mut reg, thuy, mat) = registry();
        let mut state = RollingStoryState::default();
        state.apply_batch(&batch(0, "S1", &[(&thuy, "full")], ""), &mut reg);
        // Thủy Vân vắng mặt frame 1 (chỉ còn Mạt).
        state.apply_batch(&batch(1, "S1", &[(&mat, "full")], ""), &mut reg);
        assert!(state.character_tracks.contains_key(&thuy), "track không bị xoá");
        assert_eq!(state.character_tracks.len(), 2);
        // Quay lại ở scene khác: cùng track, không tạo bản sao.
        state.apply_batch(&batch(2, "S2", &[(&thuy, "full")], ""), &mut reg);
        assert_eq!(state.character_tracks.len(), 2);
        let track = state.character_tracks.get(&thuy).unwrap();
        assert_eq!((track.first_seen_frame, track.last_seen_frame), (0, 2));
        assert_eq!(track.last_scene_id, "S2");
        assert_eq!(state.active_scene_tracks, vec![thuy.clone()]);
    }

    #[test]
    fn handle_tracks_persist_without_entity_and_do_not_merge_on_lookalike() {
        let (mut reg, _thuy, _) = registry();
        let mut state = RollingStoryState::default();
        let a = handle_char("Người râu xám bạc", "full");
        let b = handle_char("Nam thanh niên tóc cam", "full");

        let mut f0 = frame(0, "S1", &[], "");
        f0.characters = vec![a.clone(), handle_char("Thủy Vân", "full")];
        state.apply_batch(&single(f0), &mut reg);
        let mut f1 = frame(1, "S1", &[], "");
        f1.characters = vec![b.clone()];
        state.apply_batch(&single(f1), &mut reg);
        // Handle A quay lại sau khi vắng.
        let mut f5 = frame(5, "S2", &[], "");
        f5.characters = vec![a.clone()];
        state.apply_batch(&single(f5), &mut reg);

        let key_a = "handle:người râu xám bạc";
        let key_b = "handle:nam thanh niên tóc cam";
        assert!(state.character_tracks.contains_key(key_a), "{:?}", state.character_tracks.keys().collect::<Vec<_>>());
        assert!(state.character_tracks.contains_key(key_b));
        let track_a = state.character_tracks.get(key_a).unwrap();
        assert!(track_a.entity_id.is_empty(), "chưa resolve entity thì entity_id rỗng");
        assert_eq!((track_a.first_seen_frame, track_a.last_seen_frame), (0, 5));
        // Hai người mô tả khác nhau không bị gộp thành một track.
        assert_eq!(state.character_tracks.len(), 3, "2 handle + Thủy Vân");
        // Handle không được tính là tên đã giới thiệu.
        assert!(!state.introduced.iter().any(|n| n == "Người râu xám bạc"));
        assert!(state.introduced.contains(&"Thủy Vân".to_string()));
    }

    // ── SPEC §21: batch lỗi không thành confirmed state ──────────────────

    #[test]
    fn failed_batch_does_not_confirm_narration_or_advance_cursor() {
        let (mut reg, thuy, _) = registry();
        let mut state = RollingStoryState::default();
        let mut f0 = frame(0, "S1", &[(&thuy, "full")], "Lời kể chưa xác nhận.");
        f0.event_id = "EV_S1".to_string();
        f0.dialogues = vec![BatchDialogue {
            ocr_id: "F0:0".to_string(),
            speaker_id: thuy.clone(),
            kind: "dialogue".to_string(),
            text: "Ngươi là ai?".to_string(),
            ..Default::default()
        }];
        let plan = single(f0);
        let report =
            state.apply_batch_with_status(&plan, &mut reg, BatchStatus::Failed);

        assert_eq!(report.status, BatchStatus::Failed);
        // Cursor đứng ở frame FAILED đầu tiên (0) — resume không bỏ qua frame nào.
        assert_eq!(state.cursor, Some(0), "batch FAILED không được vượt frame lỗi");
        assert!(state.recent_narration.is_empty(), "không ghi narration lỗi");
        assert_eq!(state.confirmed_narration().count(), 0);
        assert_eq!(
            state.frame_status.get(&0).map(String::as_str),
            Some("failed")
        );
        assert_eq!(state.failed_frames(), vec![0]);
        // Dữ liệu quan sát/cấu trúc vẫn được archive.
        assert_eq!(state.scenes.len(), 1);
        assert!(state.event_archive.iter().any(|e| e.event_id == "EV_S1"));
        assert!(state.character_tracks.contains_key(&thuy));
        // Attribution không thành confirmed, không đổi last_speaker.
        assert!(state.recent_dialogues.iter().all(|d| !d.confirmed));
        assert!(state.last_speaker_track.is_none());
        // Retry batch SUCCESS cùng frame: giờ mới thành confirmed + tiến cursor.
        let mut retry = single(frame(0, "S1", &[(&thuy, "full")], "Lời kể đã xác nhận."));
        retry.state_update = BatchStateUpdate::default();
        let report =
            state.apply_batch_with_status(&retry, &mut reg, BatchStatus::Success);
        assert_eq!(report.narration_confirmed, 1);
        assert_eq!(state.cursor, Some(1));
        assert_eq!(state.frame_status.get(&0).map(String::as_str), Some("success"));
        assert_eq!(state.recent_narration.len(), 1);
        assert!(state.recent_narration[0].confirmed);
    }

    #[test]
    fn degraded_narration_is_recorded_but_not_confirmed() {
        let (mut reg, thuy, _) = registry();
        let mut state = RollingStoryState::default();
        let f0 = frame(
            0,
            "S1",
            &[(&thuy, "full")],
            "Hắn lùi chân phải về sau trên mặt đất.",
        );
        let report = state.apply_batch_with_status(&single(f0), &mut reg, BatchStatus::Degraded);

        assert_eq!(report.narration_unconfirmed, 1);
        assert_eq!(report.narration_confirmed, 0);
        assert_eq!(state.recent_narration.len(), 1);
        assert!(!state.recent_narration[0].confirmed);
        assert_eq!(state.confirmed_narration().count(), 0);
        // Lời kể chưa xác nhận không được dùng để chặn câu kể mới.
        assert!(!state.is_narration_repeat("S1", "Hắn lùi chân phải về sau trên nền đất."));
        // DEGRADED vẫn là frame đã xử lý.
        assert_eq!(state.cursor, Some(1));
        assert_eq!(
            state.frame_status.get(&0).map(String::as_str),
            Some("degraded")
        );
    }

    #[test]
    fn cursor_stops_at_first_unprocessed_frame() {
        let (mut reg, thuy, _) = registry();
        let mut state = RollingStoryState::default();
        state.apply_batch(
            &single_plan(vec![
                frame(0, "S1", &[(&thuy, "full")], ""),
                frame(1, "S1", &[(&thuy, "full")], ""),
            ]),
            &mut reg,
        );
        assert_eq!(state.cursor, Some(2));
        let _ = state.apply_batch_with_status(
            &single_plan(vec![
                frame(2, "S1", &[(&thuy, "full")], ""),
                frame(3, "S1", &[(&thuy, "full")], ""),
            ]),
            &mut reg,
            BatchStatus::Failed,
        );
        assert_eq!(state.cursor, Some(2), "frame FAILED giữ cursor để resume");
        // Frame sau lỗ hổng thành công cũng không kéo cursor qua lỗ hổng.
        state.apply_batch(&single(frame(4, "S1", &[(&thuy, "full")], "")), &mut reg);
        assert_eq!(state.cursor, Some(2));
        assert_eq!(state.failed_frames(), vec![2, 3]);
    }

    #[test]
    fn legacy_state_json_without_new_fields_still_loads() {
        // State file từ run cũ: thiếu toàn bộ field §22/archive mới và thiếu cờ
        // `confirmed` trong narration/dialogue.
        let legacy = r#"{
            "version": 1,
            "cursor": 50,
            "scenes": [{"scene_id":"S1","start_frame":0,"last_frame":17,"status":"active"}],
            "recent_events": [{"event_id":"EV_S2","start_frame":18,"last_frame":23,"status":"open"}],
            "unresolved_events": ["EV_S2"],
            "recent_narration": [{"frame_index": 0, "scene_id": "S1", "text": "Lời kể cũ."}],
            "recent_dialogues": [{"ocr_id":"F0:0","frame_index":0,"speaker_id":"","excerpt":"Ai đó?"}]
        }"#;
        let state = RollingStoryState::load_json(legacy).expect("state cũ vẫn load");
        assert_eq!(state.cursor, Some(50));
        assert!(state.frame_status.is_empty());
        assert!(state.event_archive.is_empty());
        assert_eq!(state.unresolved_events, vec!["EV_S2".to_string()]);
        assert!(state.last_narrative_subject_track.is_none());
        assert!(state.active_scene_tracks.is_empty());
        // Tương thích ngược: dữ liệu cũ không có cờ -> coi là đã xác nhận.
        assert_eq!(state.confirmed_narration().count(), 1);
        assert!(state.recent_dialogues[0].confirmed);
    }

    /// Chạy thật trên artifact run 2026-11-25 (nếu có trong repo): state cũ
    /// phải deserialize được và giữ nguyên cursor/event chưa resolved.
    #[test]
    #[ignore = "đọc artifact test_output/threecall_state_v2.json (chỉ có trong workspace)"]
    fn real_state_artifact_loads_with_new_fields_defaulted() {
        let path = "../test_output/threecall_state_v2.json";
        let Ok(text) = std::fs::read_to_string(path) else {
            return;
        };
        let state = {
            let mut reg = EntityRegistry::new();
            let state = RollingStoryState::load_state_file(&text, &mut reg)
                .expect("artifact state file load được");
            assert!(!reg.records().is_empty(), "registry đi kèm state file");
            state
        };
        assert_eq!(state.version, ROLLING_VERSION);
        assert!(state.cursor.is_some());
        assert!(state.last_narrative_subject_track.is_none());
        assert!(state.frame_status.is_empty());
        assert!(state.dialogue_archive.is_empty());
        assert!(!state.unresolved_events.is_empty());
    }

    // ── SPEC §22: pronoun state ──────────────────────────────────────────
    #[test]
    fn pronoun_state_tracks_subject_and_marks_ambiguity() {
        let (mut reg, thuy, mat) = registry();
        let mut state = RollingStoryState::default();

        // Một nhân vật -> chủ thể duy nhất.
        state.apply_batch(&batch(0, "S1", &[(&thuy, "full")], "Lời kể."), &mut reg);
        assert_eq!(
            state.last_narrative_subject_track.as_deref(),
            Some(thuy.as_str())
        );
        assert_eq!(state.pronoun_track(), Some(thuy.as_str()));
        assert_eq!(state.active_scene_tracks, vec![thuy.clone()]);
        assert!(state.recent_named_entities.contains(&thuy));

        // Hai nhân vật, không ai nói -> mơ hồ, không được dùng đại từ.
        state.apply_batch(
            &single(frame(1, "S1", &[(&thuy, "full"), (&mat, "full")], "")),
            &mut reg,
        );
        assert_eq!(state.last_narrative_subject_track, None);
        assert_eq!(state.pronoun_track(), None);
        assert_eq!(state.active_scene_tracks.len(), 2);

        // Có người nói rõ -> chủ thể = người nói; scene vẫn 2 track nên đại từ
        // vẫn mơ hồ cho tới khi cảnh chỉ còn 1 track.
        let mut f2 = frame(2, "S1", &[(&thuy, "full"), (&mat, "full")], "");
        f2.dialogues = vec![BatchDialogue {
            ocr_id: "F2:0".to_string(),
            speaker_id: thuy.clone(),
            listener_id: mat.clone(),
            kind: "dialogue".to_string(),
            text: "Ngươi là ai?".to_string(),
            speaker_handle: String::new(),
        }];
        state.apply_batch(&single(f2), &mut reg);
        assert_eq!(
            state.last_narrative_subject_track.as_deref(),
            Some(thuy.as_str())
        );
        assert_eq!(state.last_speaker_track.as_deref(), Some(thuy.as_str()));
        assert_eq!(state.pronoun_track(), None);
    }

    fn single_plan(frames: Vec<BatchFrame>) -> BatchPlan {
        BatchPlan {
            frames,
            state_update: BatchStateUpdate::default(),
        }
    }
}
