//! Durable, evidence-grounded story memory. Upstream chat history is a cache;
//! this ledger is the source used to reconstruct any chapter/frame snapshot.
use crate::narration_v2::types::{FrameEvidence, FrameResult};
use crate::story_db::StoryDb;
use anyhow::{ensure, Result};
use rusqlite::{params, OptionalExtension};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MemoryProposal {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub value: String,
    #[serde(default)]
    pub source_frame: usize,
    #[serde(default)]
    pub source_quote: String,
    #[serde(default)]
    pub confidence: f32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct StoryEntity {
    pub id: String,
    pub name: String,
    pub appearance: String,
    pub status: String,
    pub source_project: String,
    pub source_frame: usize,
    pub observations: usize,
    pub user_locked: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MemoryFact {
    pub kind: String,
    pub key: String,
    pub value: String,
    pub status: String,
    pub source_project: String,
    pub source_frame: usize,
    pub source_quote: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct StoryMemorySnapshot {
    pub story_id: String,
    pub revision: u64,
    pub entities: Vec<StoryEntity>,
    pub facts: Vec<MemoryFact>,
    pub timeline: Vec<MemoryFact>,
    pub source_text: Vec<MemoryFact>,
    pub chapter_recaps: BTreeMap<String, String>,
    pub scene_state: BTreeMap<String, String>,
    pub manual_facts: Vec<String>,
    pub conflicts: Vec<String>,
    pub last_project: String,
    pub last_frame: Option<usize>,
    pub session_revisions: BTreeMap<String, u64>,
    pub entity_aliases: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoryBatchCommit {
    pub story_id: String,
    pub project_id: String,
    pub fingerprint: String,
    pub results: Vec<FrameResult>,
    pub proposals: Vec<MemoryProposal>,
    pub summary: String,
    pub recent: Vec<String>,
}

fn key_eq(a: &str, b: &str) -> bool {
    let mut it_a = a.split_whitespace();
    let mut it_b = b.split_whitespace();
    loop {
        match (it_a.next(), it_b.next()) {
            (None, None) => return true,
            (Some(wa), Some(wb)) => {
                if !wa.chars().flat_map(char::to_lowercase).eq(wb.chars().flat_map(char::to_lowercase)) {
                    return false;
                }
            }
            _ => return false,
        }
    }
}

fn key(text: &str) -> String {
    text.to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}
fn stable_id(story: &str, identity: &str) -> String {
    use sha2::{Digest, Sha256};
    format!(
        "entity_{:x}",
        Sha256::digest(format!("{story}:{identity}").as_bytes())
    )
}
fn evidence(result: &FrameResult) -> FrameEvidence {
    FrameEvidence {
        frame_index: result.frame_index,
        visual_event: result.visual_event.clone(),
        location: result.location.clone(),
        scene_transition: result.scene_transition.clone(),
        characters: result.characters.clone(),
        characters_visible: result.characters_visible.clone(),
        ocr_typed: result.ocr_typed.clone(),
        ..Default::default()
    }
}

impl StoryMemorySnapshot {
    /// Incorporate observations without treating narration prose as canon.
    /// A new name needs OCR grounding; appearance alone cannot establish a name.
    pub fn observe(
        &mut self,
        project: &str,
        frames: &[FrameEvidence],
        proposals: &[MemoryProposal],
    ) {
        for frame in frames {
            for ocr in &frame.ocr_typed {
                if !ocr.is_must_include() {
                    continue;
                }
                let k = format!("{project}:{}:{}:{}", frame.frame_index, ocr.kind, ocr.text);
                if !self.source_text.iter().rev().any(|f| f.key == k) {
                    self.source_text.push(MemoryFact {
                        kind: ocr.kind.clone(),
                        key: k,
                        value: ocr.preferred_text().into(),
                        status: "observed".into(),
                        source_project: project.into(),
                        source_frame: frame.frame_index,
                        source_quote: ocr.text.clone(),
                    });
                }
            }
            let ocr = frame
                .ocr_typed
                .iter()
                .map(|o| format!("{} {}", o.text, o.preferred_text()))
                .collect::<Vec<_>>()
                .join("\n");
            for c in &frame.characters {
                let known = self.entities.iter().position(|e| {
                    !c.name.is_empty() && key_eq(&e.name, &c.name) && e.status == "confirmed"
                });
                let grounded = c.confidence >= 0.85
                    && c.name.chars().count() >= 2
                    && key(&ocr).contains(&key(&c.name));
                // A detailed visual signature may track an unnamed person. Hair alone cannot.
                let signature = if c.appearance.split_whitespace().count() >= 6 {
                    format!("appearance:{}", key(&c.appearance))
                } else {
                    format!("{project}:vision:{}", c.id)
                };
                let identity = if grounded {
                    format!("name:{}", key(&c.name))
                } else {
                    signature.clone()
                };
                let id = if c.id.starts_with("entity_") {c.id.clone()} else {stable_id(&self.story_id, &identity)};
                let unnamed = self.entities.iter().position(|e| {
                    !e.user_locked
                        && e.status == "candidate"
                        && !c.appearance.is_empty()
                        && key_eq(&e.appearance, &c.appearance)
                        && c.appearance.split_whitespace().count() >= 6
                });
                let existing = known
                    .or_else(|| self.entities.iter().position(|e| e.id == id))
                    .or(unnamed);
                if let Some(i) = existing {
                    let e = &mut self.entities[i];
                    e.observations += 1;
                    if grounded && !e.user_locked {
                        e.name = c.name.clone();
                        e.status = "confirmed".into();
                    }
                } else if !c.id.is_empty() || !c.appearance.is_empty() || grounded {
                    self.entities.push(StoryEntity {
                        id,
                        name: if grounded {
                            c.name.clone()
                        } else {
                            String::new()
                        },
                        appearance: c.appearance.clone(),
                        status: if grounded { "confirmed" } else { "candidate" }.into(),
                        source_project: project.into(),
                        source_frame: frame.frame_index,
                        observations: 1,
                        user_locked: false,
                    });
                }
            }
            if !frame.visual_event.trim().is_empty() {
                let event = MemoryFact {
                    kind: "event".into(),
                    key: format!("{project}:{}", frame.frame_index),
                    value: frame.visual_event.clone(),
                    status: "observed".into(),
                    source_project: project.into(),
                    source_frame: frame.frame_index,
                    source_quote: frame.visual_event.clone(),
                };
                if !self.timeline.iter().rev().any(|e| e.key == event.key) {
                    self.timeline.push(event);
                }
            }
            if !frame.location.is_empty() {
                self.scene_state
                    .insert("location".into(), frame.location.clone());
            }
            if !frame.characters_visible.is_empty() {
                self.scene_state
                    .insert("visible".into(), frame.characters_visible.join(", "));
            }
            // Panel chỉ có chữ không có visual_event: giữ sự kiện gần nhất, đừng ghi đè rỗng.
            if !frame.visual_event.trim().is_empty() {
                self.scene_state
                    .insert("last_event".into(), frame.visual_event.clone());
            }
            self.last_project = project.into();
            self.last_frame = Some(frame.frame_index);
        }
        for p in proposals {
            if !matches!(
                p.kind.as_str(),
                "relation" | "glossary" | "goal" | "thread" | "state" | "fact" | "reference"
            ) || p.key.trim().is_empty()
                || p.value.trim().is_empty()
            {
                continue;
            }
            let Some(f) = frames.iter().find(|f| f.frame_index == p.source_frame) else {
                continue;
            };
            let sources = std::iter::once(f.visual_event.as_str())
                .chain(
                    f.ocr_typed
                        .iter()
                        .flat_map(|o| [o.text.as_str(), o.preferred_text()]),
                )
                .collect::<Vec<_>>()
                .join("\n");
            let p_quote_norm = key(&p.source_quote);
            if p.source_quote.chars().count() < 3 || !key(&sources).contains(&p_quote_norm)
            {
                continue;
            }
            let p_val_norm = key(&p.value);
            let p_key_norm = key(&p.key);
            let f_ve_norm = key(&f.visual_event);
            // Grounding validates the cited evidence, not arbitrary model inference.
            // Confirm only a copied fact/value. Relations, naming and translations
            // with new words remain proposals until reviewed by the user.
            let grounded_pair = (p.kind != "glossary" && f_ve_norm.contains(&p_quote_norm)
                && f_ve_norm.contains(&p_val_norm))
                || f.ocr_typed.iter().any(|o| {
                    let quoted = key(&o.text).contains(&p_quote_norm)
                        || key(o.preferred_text()).contains(&p_quote_norm);
                    quoted && key(o.preferred_text()).contains(&p_val_norm)
                        && (p.kind != "glossary" || key(&o.text).contains(&p_key_norm))
                });
            let confirmed = p.confidence >= 0.85 && grounded_pair;
            let status = if confirmed { "confirmed" } else { "candidate" };
            if p.kind == "state"
                && confirmed
                && !self.facts.iter().any(|f| {
                    f.kind == p.kind && key_eq(&f.key, &p.key) && f.source_project == "user"
                })
            {
                self.facts
                    .retain(|f| !(f.kind == p.kind && key_eq(&f.key, &p.key)));
            }
            if let Some(old) = self.facts.iter().find(|f| {
                f.kind == p.kind
                    && key_eq(&f.key, &p.key)
                    && f.status == "confirmed"
                    && !key_eq(&f.value, &p.value)
            }) {
                let conflict = format!(
                    "{}: {} <> {} ({} F{})",
                    p.key, old.value, p.value, project, p.source_frame
                );
                if !self.conflicts.contains(&conflict) {
                    self.conflicts.push(conflict);
                }
                continue;
            }
            if let Some(existing) = self.facts.iter_mut().find(|f| {
                f.kind == p.kind && key_eq(&f.key, &p.key) && key_eq(&f.value, &p.value)
            }) {
                if confirmed && existing.status == "candidate" && existing.source_project != "user" {
                    existing.status = "confirmed".into();
                    existing.source_project = project.into();
                    existing.source_frame = p.source_frame;
                    existing.source_quote = p.source_quote.clone();
                }
            } else if !self.facts.iter().any(|f| {
                f.kind == p.kind && key_eq(&f.key, &p.key) && key_eq(&f.value, &p.value)
            }) {
                self.facts.push(MemoryFact {
                    kind: p.kind.clone(),
                    key: p.key.clone(),
                    value: p.value.clone(),
                    status: status.into(),
                    source_project: project.into(),
                    source_frame: p.source_frame,
                    source_quote: p.source_quote.clone(),
                });
            }
            if p.kind == "state" && confirmed {
                self.scene_state.insert(p.key.clone(), p.value.clone());
            }
        }
    }

    pub fn resolve_frames(&self, project: &str, frames: &mut [FrameEvidence]) {
        for frame in frames {
            for c in &mut frame.characters {
                let signature = if c.appearance.split_whitespace().count() >= 6 {
                    format!("appearance:{}", key(&c.appearance))
                } else {
                    format!("{project}:vision:{}", c.id)
                };
                let signature_id = stable_id(&self.story_id, &signature);
                let target = self
                    .entity_aliases
                    .get(&signature_id)
                    .unwrap_or(&signature_id);
                let matched = self.entities.iter().find(|e| {
                    e.id == *target
                        || e.id == c.id
                        || (c.confidence >= 0.85
                            && e.status == "confirmed"
                            && !c.name.is_empty()
                            && key_eq(&e.name, &c.name))
                        || (c.appearance.split_whitespace().count() >= 6
                            && key_eq(&e.appearance, &c.appearance))
                });
                if let Some(e) = matched {
                    let old = c.id.clone();
                    let old_name = c.name.clone();
                    c.id = e.id.clone();
                    c.name = if c.confidence >= 0.85 {
                        e.name.clone()
                    } else {
                        String::new()
                    };
                    if !old_name.is_empty() {
                        let replacement = if c.name.is_empty() {
                            e.appearance.as_str()
                        } else {
                            e.name.as_str()
                        };
                        if !replacement.is_empty() {
                            frame.visual_event =
                                crate::narration_v2::narrator::normalize_names_outside_quotes(
                                    &frame.visual_event,
                                    &[(old_name.clone(), replacement.into())],
                                );
                        }
                    }
                    for o in &mut frame.ocr_typed {
                        if o.speaker_id == old || (!old_name.is_empty() && o.speaker_id == old_name)
                        {
                            o.speaker_id = if e.status == "confirmed" && c.confidence >= 0.85 {
                                e.name.clone()
                            } else {
                                "unknown_speaker".into()
                            };
                        }
                    }
                }
            }
            frame.characters_visible = frame
                .characters
                .iter()
                .map(|c| {
                    if c.name.is_empty() {
                        c.appearance.clone()
                    } else {
                        c.name.clone()
                    }
                })
                .filter(|s| !s.is_empty())
                .collect();
        }
    }

    /// Compact retrieval: retain long-term facts, favor entities referenced now.
    /// Unknown observations never become confident names in prompt rendering.
    /// Canon chọn theo thực thể cho prompt Writer: ưu tiên người/cảnh của batch,
    /// sau đó 8 frame gần, rồi phần còn lại. Trả (text, số entity bị bỏ).
    pub fn render_focused(&self, focus: &[String], budget: usize) -> (String, usize) {
        let focus_keys: Vec<String> = focus.iter().map(|f| key(f)).filter(|f| !f.is_empty()).collect();
        let relevant = |name: &str| {
            let k = key(name);
            !k.is_empty() && focus_keys.iter().any(|f| f.contains(&k) || k.contains(f))
        };
        let mut out = String::new();
        out.push_str(&format!(
            "Story Art={} | revision={} | cập nhật cuối={:?}
Snapshot này là bộ nhớ có thẩm quyền ở đúng vị trí đang kể.
",
            self.story_id, self.revision, self.last_frame
        ));
        if !self.manual_facts.is_empty() {
            out.push_str("FACT NGƯỜI DÙNG (ưu tiên; không tự ghi đè):
");
            for fact in self.manual_facts.iter().take(12) {
                out.push_str(&format!("- {fact}
"));
            }
        }

        // Thực thể: người của batch trước, rồi user-locked, rồi mới nhất.
        let mut entities: Vec<&StoryEntity> = self.entities.iter().collect();
        entities.sort_by_key(|e| {
            (
                !relevant(&e.name),
                !e.user_locked,
                std::cmp::Reverse(e.source_frame),
            )
        });
        let entity_budget = budget * 55 / 100;
        let entity_total = entities.len();
        let mut entity_chars = 0usize;
        let mut shown = 0usize;
        out.push_str("NHÂN VẬT BỀN VỮNG:
");
        for e in entities {
            let line = format!(
                "- ID={} | {} | {} | nhận dạng={}
",
                e.id,
                if e.name.is_empty() { "chưa biết tên" } else { &e.name },
                e.status,
                crate::narration_v2::context_pack::cap_text(&e.appearance, 240)
            );
            if shown > 0 && entity_chars + line.chars().count() > entity_budget {
                break;
            }
            entity_chars += line.chars().count();
            shown += 1;
            out.push_str(&line);
        }

        out.push_str("TRẠNG THÁI CẢNH:
");
        let mut states: Vec<(&String, &String)> = self.scene_state.iter().collect();
        states.sort_by_key(|(name, _)| (!relevant(name), (*name).clone()));
        let state_budget = budget * 20 / 100;
        let mut state_chars = 0usize;
        for (name, value) in states {
            let line = format!(
                "- {}: {}
",
                crate::narration_v2::context_pack::cap_text(name, 120),
                crate::narration_v2::context_pack::cap_text(value, 300)
            );
            if state_chars + line.chars().count() > state_budget {
                break;
            }
            state_chars += line.chars().count();
            out.push_str(&line);
        }

        out.push_str("TRI THỨC CÓ NGUỒN:
");
        let mut facts: Vec<&MemoryFact> = self
            .facts
            .iter()
            .filter(|f| f.status == "confirmed")
            .collect();
        facts.sort_by_key(|f| (!relevant(&f.key), std::cmp::Reverse(f.source_frame)));
        let fact_budget = budget.saturating_sub(entity_chars + state_chars);
        let mut fact_chars = 0usize;
        for f in facts {
            let line = format!(
                "- [{}] {} = {} ({} F{})
",
                f.kind,
                crate::narration_v2::context_pack::cap_text(&f.key, 120),
                crate::narration_v2::context_pack::cap_text(&f.value, 300),
                f.source_project,
                f.source_frame
            );
            if fact_chars + line.chars().count() > fact_budget {
                break;
            }
            fact_chars += line.chars().count();
            out.push_str(&line);
        }

        if !self.chapter_recaps.is_empty() {
            out.push_str("TÓM TẮT CHƯƠNG ĐÃ CHỐT:
");
            for (project, recap) in self.chapter_recaps.iter().rev().take(4) {
                out.push_str(&format!("- {project}: {recap}
"));
            }
        }
        if !self.timeline.is_empty() {
            out.push_str("DIỄN BIẾN QUAN SÁT GẦN NHẤT:
");
            for fact in self.timeline.iter().rev().take(8).collect::<Vec<_>>().into_iter().rev() {
                out.push_str(&format!("- {} F{}: {}
", fact.source_project, fact.source_frame, fact.value));
            }
        }

        let omitted = entity_total.saturating_sub(shown);
        if omitted > 0 {
            out.push_str(&format!("[đã bỏ {omitted} thực thể ít liên quan]
"));
        }
        (out, omitted)
    }

    pub fn render(&self, topic: &str) -> String {
        let mut out = format!(
            "Story Art={} | revision={} | cập nhật cuối={:?}\n",
            self.story_id, self.revision, self.last_frame
        );
        out.push_str("Snapshot này là bộ nhớ có thẩm quyền ở đúng vị trí đang kể. Không dùng ký ức upstream mâu thuẫn, dữ kiện tương lai hoặc suy diễn chưa xác nhận.\n");
        out.push_str("FACT NGƯỜI DÙNG (ưu tiên; không tự ghi đè):\n");
        for f in &self.manual_facts {
            out.push_str(&format!("- {f}\n"));
        }
        out.push_str("NHÂN VẬT BỀN VỮNG (candidate không xác nhận tên):\n");
        let topic = key(topic);
        let mut entities = self.entities.iter().collect::<Vec<_>>();
        entities.sort_by_key(|e| {
            (
                !e.user_locked,
                !(!e.name.is_empty() && topic.contains(&key(&e.name))),
                std::cmp::Reverse(e.source_frame),
            )
        });
        // Giữ toàn bộ cast trong ngân sách ký tự thay vì cắt cứng 24 người:
        // truyện dài có thể có hàng chục nhân vật, cắt theo số lượng sẽ mất cast.
        let mut entity_chars = 0usize;
        let entity_total = entities.len();
        let mut entity_shown = 0usize;
        for e in entities {
            let line = format!(
                "- ID={} | {} | {} | nhận dạng={}\n",
                e.id,
                if e.name.is_empty() {
                    "chưa biết tên"
                } else {
                    &e.name
                },
                e.status,
                crate::narration_v2::context_pack::cap_text(&e.appearance, 400)
            );
            // Luôn in ít nhất một dòng (nhân vật/state/fact đầu tiên) để block không rỗng.
            if entity_shown > 0 && entity_chars + line.chars().count() > 8000 { break; }
            entity_chars += line.chars().count();
            entity_shown += 1;
            out.push_str(&line);
        }
        if entity_shown < entity_total {
            out.push_str(&format!(
                "[… còn {} nhân vật trong Story Art chưa đưa vào prompt]\n",
                entity_total - entity_shown
            ));
        }
        out.push_str("TRẠNG THÁI CẢNH:\n");
        // The durable ledger keeps every state. The prompt is a bounded view of
        // current/relevant/recent states, not an ever-growing transcript.
        let mut latest_state = std::collections::HashMap::new();
        for fact in self.facts.iter().filter(|f| f.kind == "state" && f.status == "confirmed") {
            let entry=latest_state.entry(fact.key.as_str()).or_insert((fact.source_project.as_str(),fact.source_frame));
            if (fact.source_project==self.last_project,fact.source_frame) > (entry.0==self.last_project,entry.1) { *entry=(fact.source_project.as_str(),fact.source_frame); }
        }
        let mut states = self.scene_state.iter().collect::<Vec<_>>();
        states.sort_by_key(|(name, value)| {
            let pinned = matches!(name.as_str(), "location" | "visible" | "last_event");
            let (project, frame) = latest_state.get(name.as_str()).copied().unwrap_or(("", 0));
            let related = !topic.is_empty() && (topic.contains(&key(name)) || topic.split_whitespace().filter(|w| w.chars().count() >= 4).any(|w| key(value).contains(w)));
            (!pinned, project != self.last_project, !related, std::cmp::Reverse(frame), (*name).clone())
        });
        let mut state_chars = 0;
        let state_total = states.len();
        let mut state_shown = 0usize;
        for (name, value) in states {
            let line = format!("- {}: {}\n", crate::narration_v2::context_pack::cap_text(name, 160), crate::narration_v2::context_pack::cap_text(value, 400));
            if state_shown > 0 && state_chars + line.chars().count() > 6000 { break; }
            state_chars += line.chars().count();
            state_shown += 1;
            out.push_str(&line);
        }
        if state_shown < state_total {
            out.push_str(&format!(
                "[… còn {} trạng thái trong Story Art chưa đưa vào prompt]\n",
                state_total - state_shown
            ));
        }
        out.push_str("Trạng thái khác vẫn được lưu trong Story Art; phần trên chỉ là ngữ cảnh chọn cho batch hiện tại.\n");
        out.push_str("TRI THỨC CÓ NGUỒN:\n");
        let mut facts = self
            .facts
            .iter()
            .filter(|f| f.status == "confirmed")
            .collect::<Vec<_>>();
        facts.sort_by_key(|f| {
            (
                !topic.contains(&key(&f.key)),
                std::cmp::Reverse(f.source_frame),
            )
        });
        // Tri thức đã xác nhận: cắt theo ký tự, không theo 32 mục, để fact cũ
        // vẫn còn trong prompt khi truyện đã tích lũy nhiều chương.
        let mut fact_chars = 0usize;
        let fact_total = facts.len();
        let mut fact_shown = 0usize;
        for f in facts {
            let line = format!(
                "- [{}] {} = {} ({} F{})\n",
                f.kind,
                crate::narration_v2::context_pack::cap_text(&f.key, 160),
                crate::narration_v2::context_pack::cap_text(&f.value, 400),
                f.source_project,
                f.source_frame
            );
            if fact_shown > 0 && fact_chars + line.chars().count() > 12000 { break; }
            fact_chars += line.chars().count();
            fact_shown += 1;
            out.push_str(&line);
        }
        if fact_shown < fact_total {
            out.push_str(&format!(
                "[… còn {} tri thức đã xác nhận trong Story Art chưa đưa vào prompt]\n",
                fact_total - fact_shown
            ));
        }
        out.push_str("TÓM TẮT CHƯƠNG ĐÃ CHỐT:\n");
        for (p, recap) in self.chapter_recaps.iter().rev().take(4) {
            out.push_str(&format!("- {p}: {recap}\n"));
        }
        out.push_str("DIỄN BIẾN QUAN SÁT GẦN NHẤT:\n");
        for f in self
            .timeline
            .iter()
            .rev()
            .take(8)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
        {
            out.push_str(&format!(
                "- {} F{}: {}\n",
                f.source_project, f.source_frame, f.value
            ));
        }
        if !topic.is_empty() {
            let names = self
                .entities
                .iter()
                .filter(|e| !e.name.is_empty() && topic.contains(&key(&e.name)))
                .map(|e| key(&e.name))
                .collect::<Vec<_>>();
            let words = topic
                .split_whitespace()
                .filter(|w| w.chars().count() >= 5)
                .collect::<HashSet<_>>();
            let score = |f: &MemoryFact| {
                let value = key(&f.value);
                names.iter().filter(|n| value.contains(n.as_str())).count() * 5
                    + words
                        .iter()
                        .filter(|w| value.split_whitespace().any(|v| v == **w))
                        .count()
            };
            let mut history: Vec<(usize, &MemoryFact)> = self
                .timeline
                .iter()
                .map(|f| (score(f), f))
                .filter(|(s, _)| *s > 0)
                .collect();
            history.sort_by_key(|(s, f)| {
                (
                    std::cmp::Reverse(*s),
                    std::cmp::Reverse(f.source_frame),
                )
            });
            out.push_str("DIỄN BIẾN XA CÓ LIÊN QUAN (không tự bịa mối nối):\n");
            for (_, f) in history.into_iter().take(6) {
                out.push_str(&format!(
                    "- {} F{}: {}\n",
                    f.source_project, f.source_frame, f.value
                ));
            }
            let mut text = self
                .source_text
                .iter()
                .filter(|f| score(f) > 0)
                .collect::<Vec<_>>();
            text.sort_by_key(|f| {
                (
                    std::cmp::Reverse(score(f)),
                    std::cmp::Reverse(f.source_frame),
                )
            });
            out.push_str(
                "TEXT TRUYỆN ĐÃ ĐỌC CÓ LIÊN QUAN (lời nhân vật không tự trở thành sự thật):\n",
            );
            for f in text.into_iter().take(6) {
                out.push_str(&format!(
                    "- [{}] {} F{}: {}\n",
                    f.kind, f.source_project, f.source_frame, f.value
                ));
            }
        }
        if !self.conflicts.is_empty() {
            out.push_str("CÓ MÂU THUẪN CHƯA GIẢI QUYẾT; không lấy đề xuất mâu thuẫn làm canon.\n");
        }
        out
    }
}

impl StoryDb {
    pub fn initialize_story_memory(&self) -> Result<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute_batch("CREATE TABLE IF NOT EXISTS story_memory_batches(
            revision INTEGER PRIMARY KEY AUTOINCREMENT, story_id TEXT NOT NULL,project_id TEXT NOT NULL,
            first_frame INTEGER NOT NULL,last_frame INTEGER NOT NULL,fingerprint TEXT NOT NULL,
            payload TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'prepared',created_at INTEGER NOT NULL DEFAULT(unixepoch()),
            UNIQUE(story_id,project_id,first_frame,last_frame));
            CREATE TABLE IF NOT EXISTS story_memory_session_revisions(session_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,updated_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS story_beats_state(
                story_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                updated_at INTEGER NOT NULL DEFAULT(unixepoch()),
                PRIMARY KEY(story_id,project_id));
            CREATE TABLE IF NOT EXISTS story_shadow_batches(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                first_frame INTEGER NOT NULL,
                last_frame INTEGER NOT NULL,
                payload TEXT NOT NULL,
                created_at INTEGER NOT NULL DEFAULT(unixepoch()));
            CREATE TABLE IF NOT EXISTS story_memory_overrides(story_id TEXT NOT NULL,kind TEXT NOT NULL,key TEXT NOT NULL,value TEXT NOT NULL,appearance TEXT NOT NULL DEFAULT '',updated_at INTEGER NOT NULL,PRIMARY KEY(story_id,kind,key));
            CREATE TABLE IF NOT EXISTS story_memory_versions(story_id TEXT PRIMARY KEY,version INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS story_memory_checkpoints(
                story_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                last_frame INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at INTEGER NOT NULL DEFAULT(unixepoch()),
                PRIMARY KEY(story_id, project_id, revision)
            );
            CREATE INDEX IF NOT EXISTS idx_story_memory_checkpoints ON story_memory_checkpoints(story_id, project_id, last_frame);
            CREATE INDEX IF NOT EXISTS story_memory_lookup ON story_memory_batches(story_id,project_id,status,last_frame);")?;
        conn.execute_batch("INSERT OR IGNORE INTO story_memory_versions(story_id,version) SELECT story_id,MAX(revision) FROM story_memory_batches WHERE status='committed' GROUP BY story_id;")?;
        for table in [
            "memories",
            "characters",
            "lore_docs",
            "story_memory_overrides",
        ] {
            for (action, scope) in [("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")] {
                conn.execute_batch(&format!("CREATE TRIGGER IF NOT EXISTS memory_version_{table}_{action} AFTER {action} ON {table} WHEN {scope}.story_id IS NOT NULL BEGIN INSERT INTO story_memory_versions(story_id,version) VALUES({scope}.story_id,1) ON CONFLICT(story_id) DO UPDATE SET version=version+1; END;"))?;
            }
        }
        conn.execute_batch("CREATE TRIGGER IF NOT EXISTS memory_version_batch_commit AFTER UPDATE OF status ON story_memory_batches WHEN NEW.status='committed' AND OLD.status<>'committed' BEGIN INSERT INTO story_memory_versions(story_id,version) VALUES(NEW.story_id,1) ON CONFLICT(story_id) DO UPDATE SET version=version+1; END;
            CREATE TRIGGER IF NOT EXISTS memory_version_batch_insert AFTER INSERT ON story_memory_batches WHEN NEW.status='committed' BEGIN INSERT INTO story_memory_versions(story_id,version) VALUES(NEW.story_id,1) ON CONFLICT(story_id) DO UPDATE SET version=version+1; END;
            CREATE TRIGGER IF NOT EXISTS memory_version_batch_delete AFTER DELETE ON story_memory_batches WHEN OLD.status='committed' BEGIN INSERT INTO story_memory_versions(story_id,version) VALUES(OLD.story_id,1) ON CONFLICT(story_id) DO UPDATE SET version=version+1; END;
            CREATE TRIGGER IF NOT EXISTS memory_version_profile AFTER UPDATE OF summary,tone,style_guide,narration_notes,tts_notes,forbidden_patterns ON stories BEGIN INSERT INTO story_memory_versions(story_id,version) VALUES(NEW.id,1) ON CONFLICT(story_id) DO UPDATE SET version=version+1; END;")?;
        Ok(())
    }

    pub fn story_memory_snapshot(
        &self,
        story_id: &str,
        project_id: Option<&str>,
        before_frame: Option<usize>,
    ) -> Result<StoryMemorySnapshot> {
        let cache_key = (
            story_id.to_string(),
            project_id.map(str::to_string),
            before_frame,
        );
        for _ in 0..3 {
            let before = self.conn.lock().unwrap().query_row(
                "SELECT version FROM story_memory_versions WHERE story_id=?1", params![story_id],
                |row| row.get::<_, u64>(0),
            ).optional()?.unwrap_or(0);

            if let Some((cached_ver, cached_snap)) = self.snapshot_cache.lock().unwrap().get(&cache_key) {
                if *cached_ver == before {
                    return Ok(cached_snap.clone());
                }
            }

            let snapshot = self.story_memory_snapshot_inner(story_id, project_id, before_frame)?;
            if snapshot.revision == before {
                let mut cache = self.snapshot_cache.lock().unwrap();
                if cache.len() > 32 {
                    cache.clear();
                }
                cache.insert(cache_key, (before, snapshot.clone()));
                return Ok(snapshot);
            }
        }
        anyhow::bail!("Story Art đang được sửa liên tục; không thể lấy snapshot nhất quán sau 3 lần")
    }

    fn story_memory_snapshot_inner(
        &self,
        story_id: &str,
        project_id: Option<&str>,
        before_frame: Option<usize>,
    ) -> Result<StoryMemorySnapshot> {
        let snapshot_started = std::time::Instant::now();
        let chars = self.list_characters(story_id)?;
        let profile = self.get_story_profile(story_id)?;
        let manual = self.list_story_memories(story_id)?;
        let conn = self.conn.lock().unwrap();
        let mut allowed = HashSet::new();
        if let Some(project) = project_id {
            let mut cursor = Some(project.to_string());
            while let Some(p) = cursor {
                ensure!(allowed.insert(p.clone()), "Vòng lặp lineage");
                cursor = profile
                    .project_contexts
                    .iter()
                    .find(|c| c.project_id == p)
                    .and_then(|c| c.predecessor_project_id.clone());
            }
        }
        let manual_facts_list: Vec<String> = manual.into_iter().map(|m| m.content).collect();
        let make_empty_snap = |chars: &[crate::story_db::CharacterProfile]| {
            let mut snap = StoryMemorySnapshot {
                story_id: story_id.into(),
                manual_facts: manual_facts_list.clone(),
                ..Default::default()
            };
            for c in chars {
                snap.entities.push(StoryEntity {
                    id: c.id.clone(),
                    name: c.canonical_name.clone(),
                    appearance: c.appearance.clone(),
                    status: "confirmed".into(),
                    user_locked: true,
                    ..Default::default()
                });
            }
            snap
        };

        let ckpt_row: Option<(u64, usize, String)> = if let Some(project) = project_id {
            conn.query_row(
                "SELECT revision, last_frame, snapshot_json FROM story_memory_checkpoints WHERE story_id=?1 AND project_id=?2 AND (?3 IS NULL OR last_frame < ?3) ORDER BY revision DESC LIMIT 1",
                params![story_id, project, before_frame.map(|f| f as i64)],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            ).optional()?
        } else {
            None
        };

        let (mut snapshot, ckpt_rev) = if let Some((rev, _last_frame, snap_json)) = ckpt_row {
            if let Ok(mut snap) = serde_json::from_str::<StoryMemorySnapshot>(&snap_json) {
                snap.manual_facts = manual_facts_list;
                (snap, Some(rev))
            } else {
                (make_empty_snap(&chars), None)
            }
        } else {
            (make_empty_snap(&chars), None)
        };

        let min_rev = ckpt_rev.unwrap_or(0);
        let mut stmt = conn.prepare("SELECT revision,project_id,last_frame,payload FROM story_memory_batches WHERE story_id=?1 AND status='committed' AND revision > ?2 ORDER BY revision")?;
        let batches = stmt.query_map(params![story_id, min_rev as i64], |r| {
            Ok((
                r.get::<_, u64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, usize>(2)?,
                r.get::<_, String>(3)?,
            ))
        })?;
        let mut processed_batches = 0usize;
        // Checkpoint ghi biên frame của CHÍNH project này, không lấy last_frame của
        // batch cuối trong lineage (có thể thuộc project khác với frame lớn hơn).
        let mut project_last_frame: Option<usize> = None;
        for row in batches {
            let (rev, p, last, payload) = row?;
            if project_id.is_some() && !allowed.contains(&p) {
                continue;
            }
            if project_id == Some(p.as_str()) && before_frame.is_some_and(|n| last >= n) {
                continue;
            }
            let batch: StoryBatchCommit = serde_json::from_str(&payload)?;
            snapshot.observe(
                &p,
                &batch.results.iter().map(evidence).collect::<Vec<_>>(),
                &batch.proposals,
            );
            snapshot.revision = rev;
            processed_batches += 1;
            if project_id == Some(p.as_str()) {
                project_last_frame = Some(project_last_frame.map_or(last, |current| current.max(last)));
            }
        }

        // A checkpoint may predate Character Bible edits. The Bible is canon
        // for these IDs; preserve learned observations and apply user overrides below.
        for c in &chars {
            if let Some(entity) = snapshot.entities.iter_mut().find(|e| e.id == c.id) {
                entity.name = c.canonical_name.clone();
                entity.appearance = c.appearance.clone();
                entity.status = "confirmed".into();
                entity.user_locked = true;
            } else {
                snapshot.entities.push(StoryEntity {
                    id: c.id.clone(),
                    name: c.canonical_name.clone(),
                    appearance: c.appearance.clone(),
                    status: "confirmed".into(),
                    user_locked: true,
                    ..Default::default()
                });
            }
        }

        if let Some(project) = project_id {
            if (processed_batches >= 50 || before_frame.is_none()) && processed_batches > 0 {
                // Chỉ ghi checkpoint khi đã fold batch của chính project; last_frame là
                // biên frame của project để lần đọc sau (`last_frame < before`) đúng.
                if let Some(last_frame) = project_last_frame {
                    if let Ok(snap_json) = serde_json::to_string(&snapshot) {
                        let _ = conn.execute(
                            "INSERT OR REPLACE INTO story_memory_checkpoints(story_id,project_id,revision,last_frame,snapshot_json) VALUES(?1,?2,?3,?4,?5)",
                            params![story_id, project, snapshot.revision as i64, last_frame as i64, snap_json],
                        );
                    }
                }
            }
        }
        let mut overrides=conn.prepare("SELECT kind,key,value,appearance FROM story_memory_overrides WHERE story_id=?1 ORDER BY CASE WHEN kind='merge' THEN 1 ELSE 0 END,updated_at,key")?;
        let rows = overrides.query_map(params![story_id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
            ))
        })?;
        for row in rows {
            let (kind, k, value, appearance) = row?;
            match kind.as_str() {
                "entity" => {
                    if let Some(e) = snapshot.entities.iter_mut().find(|e| e.id == k) {
                        e.name = value;
                        e.user_locked = true;
                        e.status = "confirmed".into();
                        if !appearance.is_empty() {
                            e.appearance = appearance;
                        }
                    } else {
                        snapshot.entities.push(StoryEntity {
                            id: k,
                            name: value,
                            appearance,
                            status: "confirmed".into(),
                            source_project: "user".into(),
                            user_locked: true,
                            ..Default::default()
                        });
                    }
                }
                "fact" => {
                    let (kind, k) = k.split_once(':').unwrap_or(("fact", k.as_str()));
                    snapshot
                        .facts
                        .retain(|f| !(f.kind == kind && key_eq(&f.key, k)));
                    snapshot.facts.push(MemoryFact {
                        kind: kind.into(),
                        key: k.into(),
                        value,
                        status: "confirmed".into(),
                        source_project: "user".into(),
                        source_frame: 0,
                        source_quote: "Người dùng xác nhận/khóa".into(),
                    });
                }
                "merge" => {
                    snapshot.entity_aliases.insert(k, value);
                }
                _ => {}
            }
        }
        let aliases = snapshot.entity_aliases.clone();
        for (from, mut target) in aliases.clone() {
            let mut seen = HashSet::from([from.clone()]);
            while let Some(next) = aliases.get(&target) {
                ensure!(seen.insert(target.clone()), "Vòng lặp gộp nhân vật");
                target = next.clone();
            }
            if snapshot.entities.iter().any(|e| e.id == target) {
                snapshot.entity_aliases.insert(from.clone(), target);
                snapshot.entities.retain(|e| e.id != from);
            }
        }
        for c in &profile.project_contexts {
            if (project_id.is_none() || allowed.contains(&c.project_id))
                && project_id != Some(c.project_id.as_str())
            {
                let events = snapshot
                    .timeline
                    .iter()
                    .filter(|f| f.source_project == c.project_id)
                    .collect::<Vec<_>>();
                if !events.is_empty() {
                    let opening = events
                        .iter()
                        .take(2)
                        .map(|f| f.value.as_str())
                        .collect::<Vec<_>>()
                        .join("; ");
                    let ending = events
                        .iter()
                        .rev()
                        .take(2)
                        .rev()
                        .map(|f| f.value.as_str())
                        .collect::<Vec<_>>()
                        .join("; ");
                    let facts = snapshot
                        .facts
                        .iter()
                        .filter(|f| {
                            f.source_project == c.project_id
                                && f.status == "confirmed"
                                && matches!(
                                    f.kind.as_str(),
                                    "goal" | "thread" | "relation" | "state" | "fact"
                                )
                        })
                        .take(8)
                        .map(|f| format!("{}: {}", f.key, f.value))
                        .collect::<Vec<_>>()
                        .join("; ");
                    snapshot.chapter_recaps.insert(c.project_id.clone(),format!("Mở đoạn: {opening}. Diễn biến/trạng thái có nguồn: {facts}. Kết đoạn: {ending}. Chi tiết khác được giữ trong timeline và truy xuất khi liên quan."));
                }
            }
        }
        let mut sessions=conn.prepare("SELECT s.session_id,r.revision FROM story_ai_sessions s JOIN story_memory_session_revisions r ON r.session_id=s.session_id WHERE s.story_id=?1")?;
        snapshot.session_revisions = sessions
            .query_map(params![story_id], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, u64>(1)?))
            })?
            .collect::<rusqlite::Result<_>>()?;
        snapshot.revision = conn
            .query_row(
                "SELECT version FROM story_memory_versions WHERE story_id=?1",
                params![story_id],
                |r| r.get(0),
            )
            .optional()?
            .unwrap_or(snapshot.revision);
        log::info!("narra.memory.snapshot revision={} elapsed_us={} entities={} facts={} events={}", snapshot.revision, snapshot_started.elapsed().as_micros(), snapshot.entities.len(), snapshot.facts.len(), snapshot.timeline.len());
        Ok(snapshot)
    }

    pub fn review_story_memory(&self, story: &str, body: &serde_json::Value) -> Result<()> {
        self.get_story_profile(story)?;
        let kind = body["kind"].as_str().unwrap_or("");
        let k = body["key"].as_str().unwrap_or("").trim();
        let value = body["value"].as_str().unwrap_or("").trim();
        ensure!(
            matches!(kind, "entity" | "fact" | "merge") && !k.is_empty() && !value.is_empty(),
            "Thiếu loại/key/giá trị xác nhận"
        );
        let snapshot = self.story_memory_snapshot(story, None, None)?;
        if kind == "entity" || kind == "merge" {
            ensure!(
                snapshot.entities.iter().any(|e| e.id == k),
                "Không tìm thấy nhân vật"
            );
        }
        if kind == "merge" {
            ensure!(
                k != value && snapshot.entities.iter().any(|e| e.id == value),
                "Nhân vật đích không hợp lệ"
            );
        }
        if kind == "fact" {
            ensure!(
                snapshot
                    .facts
                    .iter()
                    .any(|f| format!("{}:{}", f.kind, f.key) == k),
                "Không tìm thấy fact"
            );
        }
        self.conn.lock().unwrap().execute("INSERT INTO story_memory_overrides(story_id,kind,key,value,appearance,updated_at) VALUES(?1,?2,?3,?4,?5,unixepoch()) ON CONFLICT(story_id,kind,key) DO UPDATE SET value=excluded.value,appearance=excluded.appearance,updated_at=excluded.updated_at",params![story,kind,k,value,body["appearance"].as_str().unwrap_or("")])?;
        Ok(())
    }

    /// A rewind drops learned observations at/after the target, never user canon.
    pub fn prepare_story_memory(
        &self,
        story: &str,
        project: &str,
        first: usize,
        _fingerprint: &str,
    ) -> Result<()> {
        // Prompt changes rotate upstream sessions, not already committed evidence.
        // The explicit regeneration boundary is authoritative for memory rewind.
        let conn = self.conn.lock().unwrap();
        let tx = conn.unchecked_transaction()?;
        // Batch vắt qua biên (first_frame < boundary <= last_frame) chứa cả frame
        // trước biên: cắt phần sau biên thay vì xóa cả batch, tránh mất dữ kiện
        // của các frame vẫn được giữ.
        let (prior_summary, prior_recent, prior_last): (String, String, i64) = tx
            .query_row(
                "SELECT summary,recent_json,last_frame FROM story_context_checkpoints WHERE story_id=?1 AND project_id=?2 AND last_frame<?3 ORDER BY last_frame DESC LIMIT 1",
                params![story, project, first as i64],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?
            .unwrap_or_else(|| (String::new(), "[]".to_string(), -1));
        let overlapping = {
            let mut stmt = tx.prepare("SELECT first_frame,last_frame,revision,payload FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND status='committed' AND first_frame<?3 AND last_frame>=?3")?;
            let rows = stmt
                .query_map(params![story, project, first as i64], |r| {
                    Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?, r.get::<_, i64>(2)?, r.get::<_, String>(3)?))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            rows
        };
        for (old_first, old_last, revision, payload) in overlapping {
            let mut batch: StoryBatchCommit = match serde_json::from_str(&payload) {
                Ok(batch) => batch,
                Err(_) => continue,
            };
            batch.results.retain(|r| r.frame_index < first);
            batch.proposals.retain(|p| p.source_frame < first);
            tx.execute(
                "DELETE FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND first_frame=?3 AND last_frame=?4",
                params![story, project, old_first, old_last],
            )?;
            if let Some(new_last) = batch.results.last().map(|r| r.frame_index) {
                batch.summary = prior_summary.clone();
                batch.recent = serde_json::from_str(&prior_recent).unwrap_or_default();
                let new_first = batch.results.first().map(|r| r.frame_index).unwrap_or(0);
                tx.execute("INSERT INTO story_memory_batches(story_id,project_id,first_frame,last_frame,revision,fingerprint,payload,status) VALUES(?1,?2,?3,?4,?5,?6,?7,'committed')",params![story,project,new_first as i64,new_last as i64,revision,batch.fingerprint,serde_json::to_string(&batch)?])?;
            }
        }
        tx.execute("DELETE FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND last_frame>=?3",params![story,project,first as i64])?;
        tx.execute("DELETE FROM story_memory_checkpoints WHERE story_id=?1 AND project_id=?2 AND last_frame>=?3",params![story,project,first as i64])?;
        // Context đang trỏ tới batch bị cắt → lùi về checkpoint trước biên.
        tx.execute("UPDATE story_project_context SET summary=?3,recent_json=?4,last_frame=?5,updated_at=unixepoch() WHERE story_id=?1 AND project_id=?2 AND last_frame>=?6",params![story,project,prior_summary,prior_recent,prior_last,first as i64])?;
        // Descendant checkpoints embed ancestor evidence, even when their own
        // frame ranges are older than the rewound frame. Invalidate all of them.
        tx.execute("WITH RECURSIVE descendants(project_id) AS (
            SELECT project_id FROM story_project_context WHERE story_id=?1 AND predecessor_project_id=?2
            UNION
            SELECT child.project_id FROM story_project_context child
            JOIN descendants parent ON child.predecessor_project_id=parent.project_id
            WHERE child.story_id=?1
        ) DELETE FROM story_memory_checkpoints WHERE story_id=?1
            AND project_id IN (SELECT project_id FROM descendants)", params![story,project])?;
        tx.commit()?;
        self.snapshot_cache.lock().unwrap().clear();
        Ok(())
    }
    /// Project đã có batch committed nào kết thúc trước `before` chưa.
    pub fn has_committed_batch_before(&self, story_id: &str, project_id: &str, before: usize) -> Result<bool> {
        let exists: bool = self.conn.lock().unwrap().query_row(
            "SELECT EXISTS(SELECT 1 FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND status='committed' AND last_frame<?3)",
            params![story_id, project_id, before as i64],
            |r| r.get(0),
        )?;
        Ok(exists)
    }

    /// Lưu trạng thái beats (rolling/recent/cursor) sau mỗi batch đã chốt.
    pub fn save_beats_state(
        &self,
        story_id: &str,
        project_id: &str,
        state: &crate::narration_v2::beats_pipeline::BeatsState,
    ) -> Result<()> {
        let payload = serde_json::to_string(state)?;
        self.conn.lock().unwrap().execute(
            "INSERT INTO story_beats_state(story_id,project_id,payload,updated_at) VALUES(?1,?2,?3,unixepoch()) ON CONFLICT(story_id,project_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
            params![story_id, project_id, payload],
        )?;
        Ok(())
    }

    pub fn latest_beats_state(
        &self,
        story_id: &str,
        project_id: &str,
    ) -> Result<Option<crate::narration_v2::beats_pipeline::BeatsState>> {
        use rusqlite::OptionalExtension;
        let payload: Option<String> = self
            .conn
            .lock()
            .unwrap()
            .query_row(
                "SELECT payload FROM story_beats_state WHERE story_id=?1 AND project_id=?2",
                params![story_id, project_id],
                |row| row.get(0),
            )
            .optional()?;
        let Some(payload) = payload else { return Ok(None) };
        Ok(serde_json::from_str(&payload).ok())
    }

    /// Lưu kết quả chạy bóng (writer_mode=shadow) để so sánh, không đụng đầu ra.
    pub fn stage_shadow_batch(&self, story_id: &str, project_id: &str, payload: &str) -> Result<()> {
        let frames: Vec<(usize, usize)> = serde_json::from_str::<Vec<serde_json::Value>>(payload)
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| {
                        Some((
                            item.get("frame_index")?.as_u64()? as usize,
                            item.get("frame_index")?.as_u64()? as usize,
                        ))
                    })
                    .collect()
            })
            .unwrap_or_default();
        let (first, last) = match (frames.first(), frames.last()) {
            (Some((first, _)), Some((_, last))) => (*first, *last),
            _ => (0, 0),
        };
        self.conn.lock().unwrap().execute(
            "INSERT INTO story_shadow_batches(story_id,project_id,first_frame,last_frame,payload) VALUES(?1,?2,?3,?4,?5)",
            params![story_id, project_id, first, last, payload],
        )?;
        Ok(())
    }

    pub fn stage_story_batch(&self, batch: &StoryBatchCommit) -> Result<()> {
        ensure!(!batch.results.is_empty(), "Batch rỗng");
        let first = batch.results.first().unwrap().frame_index;
        let last = batch.results.last().unwrap().frame_index;
        self.conn.lock().unwrap().execute("INSERT INTO story_memory_batches(story_id,project_id,first_frame,last_frame,fingerprint,payload,status) VALUES(?1,?2,?3,?4,?5,?6,'prepared') ON CONFLICT(story_id,project_id,first_frame,last_frame) DO UPDATE SET payload=excluded.payload,fingerprint=excluded.fingerprint,status='prepared'",params![batch.story_id,batch.project_id,first as i64,last as i64,batch.fingerprint,serde_json::to_string(batch)?])?;
        Ok(())
    }
    pub fn import_prior_evidence(
        &self,
        story: &str,
        project: &str,
        before: usize,
        fingerprint: &str,
        evidence: &[FrameResult],
        source: &[(usize, String)],
    ) -> Result<()> {
        let existing = {
            let conn = self.conn.lock().unwrap();
            let mut stmt=conn.prepare("SELECT first_frame,last_frame FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND status='committed'")?;
            let rows = stmt
                .query_map(params![story, project], |r| {
                    Ok((r.get::<_, usize>(0)?, r.get::<_, usize>(1)?))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            rows
        };
        for result in evidence.iter().filter(|r| {
            r.frame_index < before
                && source
                    .iter()
                    .any(|(i, t)| *i == r.frame_index && t == &r.narration_text)
                && !existing
                    .iter()
                    .any(|(a, b)| r.frame_index >= *a && r.frame_index <= *b)
        }) {
            if result.visual_event.is_empty() && result.ocr_typed.is_empty() {
                continue;
            }
            let batch = StoryBatchCommit {
                story_id: story.into(),
                project_id: project.into(),
                fingerprint: fingerprint.into(),
                results: vec![result.clone()],
                proposals: result.memory_proposals.clone(),
                summary: String::new(),
                recent: Vec::new(),
            };
            // Historical evidence enriches the ledger, not the active checkpoint.
            let conn = self.conn.lock().unwrap();
            conn.execute("INSERT OR IGNORE INTO story_memory_batches(story_id,project_id,first_frame,last_frame,fingerprint,payload,status) VALUES(?1,?2,?3,?3,?4,?5,'committed')",params![story,project,result.frame_index as i64,fingerprint,serde_json::to_string(&batch)?])?;
        }
        Ok(())
    }
    pub fn commit_story_batch(&self, batch: &StoryBatchCommit) -> Result<()> {
        let first = batch
            .results
            .first()
            .ok_or_else(|| anyhow::anyhow!("Batch rỗng"))?
            .frame_index;
        let last = batch.results.last().unwrap().frame_index;
        let batch_rev: u64 = {
            let mut conn = self.conn.lock().unwrap();
            let tx = conn.transaction()?;
            let changed=tx.execute("UPDATE story_memory_batches SET status='committed' WHERE story_id=?1 AND project_id=?2 AND first_frame=?3 AND last_frame=?4 AND fingerprint=?5",params![batch.story_id,batch.project_id,first as i64,last as i64,batch.fingerprint])?;
            ensure!(changed == 1, "Không tìm thấy batch journal");
            let rev: u64 = tx.query_row(
                "SELECT revision FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND first_frame=?3 AND last_frame=?4",
                params![batch.story_id, batch.project_id, first as i64, last as i64],
                |r| r.get(0),
            )?;
            tx.execute("UPDATE story_project_context SET summary=?3,recent_json=?4,last_frame=?5,updated_at=unixepoch() WHERE story_id=?1 AND project_id=?2",params![batch.story_id,batch.project_id,batch.summary,serde_json::to_string(&batch.recent)?,last as i64])?;
            tx.execute("INSERT OR REPLACE INTO story_context_checkpoints(story_id,project_id,last_frame,summary,recent_json,fingerprint) VALUES(?1,?2,?3,?4,?5,?6)",params![batch.story_id,batch.project_id,last as i64,batch.summary,serde_json::to_string(&batch.recent)?,batch.fingerprint])?;
            tx.execute(
                "UPDATE stories SET updated_at=unixepoch() WHERE id=?1",
                params![batch.story_id],
            )?;
            tx.commit()?;
            rev
        };

        if last % 50 == 0 {
            if let Ok(mut snap) = self.story_memory_snapshot(&batch.story_id, Some(&batch.project_id), Some(last + 1)) {
                snap.revision = batch_rev;
                if let Ok(snap_json) = serde_json::to_string(&snap) {
                    let _ = self.conn.lock().unwrap().execute(
                        "INSERT OR REPLACE INTO story_memory_checkpoints(story_id,project_id,revision,last_frame,snapshot_json) VALUES(?1,?2,?3,?4,?5)",
                        params![batch.story_id, batch.project_id, batch_rev as i64, last as i64, snap_json],
                    );
                }
            }
        }
        Ok(())
    }
    pub fn recover_story_batches(
        &self,
        story: &str,
        project: &str,
        source: &[(usize, String)],
    ) -> Result<usize> {
        let pending = {
            let conn = self.conn.lock().unwrap();
            let mut stmt=conn.prepare("SELECT payload FROM story_memory_batches WHERE story_id=?1 AND project_id=?2 AND status='prepared' ORDER BY first_frame")?;
            let rows = stmt
                .query_map(params![story, project], |r| r.get::<_, String>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            rows
        };
        let mut recovered = 0;
        for payload in pending {
            let batch: StoryBatchCommit = serde_json::from_str(&payload)?;
            if batch.results.iter().all(|r| {
                source
                    .iter()
                    .any(|(i, t)| *i == r.frame_index && t == &r.narration_text)
            }) {
                self.commit_story_batch(&batch)?;
                recovered += 1;
            }
        }
        Ok(recovered)
    }
    pub fn mark_session_memory_revision(&self, session: &str, revision: u64) -> Result<()> {
        self.conn.lock().unwrap().execute("INSERT INTO story_memory_session_revisions VALUES(?1,?2,unixepoch()) ON CONFLICT(session_id) DO UPDATE SET revision=excluded.revision,updated_at=excluded.updated_at",params![session,revision])?;
        Ok(())
    }
    pub fn session_memory_revision(&self, session: &str) -> Result<Option<u64>> {
        Ok(self
            .conn
            .lock()
            .unwrap()
            .query_row(
                "SELECT revision FROM story_memory_session_revisions WHERE session_id=?1",
                params![session],
                |r| r.get(0),
            )
            .optional()?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::narration_v2::types::{FrameCharacter, OcrItem};

    #[test]
    fn text_only_frame_keeps_last_scene_event() {
        let mut snapshot = StoryMemorySnapshot::default();
        snapshot.observe("project", &[FrameEvidence {
            frame_index: 10,
            visual_event: "Quái vật xuất hiện".into(),
            ..Default::default()
        }], &[]);
        assert_eq!(snapshot.scene_state.get("last_event").map(String::as_str), Some("Quái vật xuất hiện"));
        snapshot.observe("project", &[FrameEvidence {
            frame_index: 11,
            visual_event: String::new(),
            ..Default::default()
        }], &[]);
        assert_eq!(snapshot.scene_state.get("last_event").map(String::as_str), Some("Quái vật xuất hiện"));
    }

    #[test]
    fn oversized_first_entry_still_renders_its_block() {
        let snapshot = StoryMemorySnapshot {
            story_id: "s".into(),
            entities: vec![StoryEntity {
                id: "entity_1".into(),
                name: "A".into(),
                appearance: "x".repeat(20000),
                status: "confirmed".into(),
                user_locked: true,
                ..Default::default()
            }],
            facts: vec![MemoryFact {
                kind: "fact".into(),
                key: "k".into(),
                value: "v".repeat(20000),
                status: "confirmed".into(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let rendered = snapshot.render("");
        assert!(rendered.contains("ID=entity_1"), "block nhân vật rỗng");
        assert!(rendered.contains("- [fact] k = "), "block tri thức rỗng");
    }

    #[test]
    fn unchanged_fingerprint_keeps_committed_context() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Fingerprint").unwrap();
        db.ensure_project_lineage(&story.id, "P").unwrap();
        let batch = StoryBatchCommit {
            story_id: story.id.clone(),
            project_id: "P".into(),
            fingerprint: "fp".into(),
            proposals: Vec::new(),
            results: vec![FrameResult {
                frame_index: 10,
                narration_text: "Hắn tới.".into(),
                visual_event: "Hắn tới".into(),
                ..Default::default()
            }],
            summary: "tóm tắt đã chốt".into(),
            recent: vec!["Hắn tới.".into()],
        };
        db.stage_story_batch(&batch).unwrap();
        db.commit_story_batch(&batch).unwrap();
        assert!(db.has_committed_batch_before(&story.id, "P", 20).unwrap());
        assert!(!db.has_committed_batch_before(&story.id, "P", 10).unwrap());

        // Cleaner sửa ảnh nhưng fingerprint nguồn không đổi → không rewind/xoá checkpoint.
        let changed = db.prepare_narration_run(&story.id, "P", 20, "fp").unwrap();
        assert!(!changed);
        let ctx = db
            .get_story_profile(&story.id)
            .unwrap()
            .project_contexts
            .into_iter()
            .find(|c| c.project_id == "P")
            .unwrap();
        assert_eq!(ctx.last_frame, 10);
        assert_eq!(ctx.summary, "tóm tắt đã chốt");
    }

    #[test]
    fn render_marks_truncated_cast_instead_of_dropping_silently() {
        let snapshot = StoryMemorySnapshot {
            story_id: "story".into(),
            entities: (0..120)
                .map(|i| StoryEntity {
                    id: format!("entity_{i}"),
                    name: format!("Nhân vật {i}"),
                    appearance: "x".repeat(120),
                    status: "confirmed".into(),
                    source_project: "project".into(),
                    source_frame: i,
                    observations: 1,
                    user_locked: false,
                })
                .collect(),
            last_project: "project".into(),
            last_frame: Some(120),
            ..Default::default()
        };
        let rendered = snapshot.render("");
        assert!(rendered.contains("nhân vật trong Story Art chưa đưa vào prompt"), "{rendered}");
    }

    #[test]
    fn render_keeps_large_cast_and_confirmed_facts() {
        let snapshot = StoryMemorySnapshot {
            story_id: "story".into(),
            entities: (0..50)
                .map(|i| StoryEntity {
                    id: format!("entity_{i}"),
                    name: format!("Nhân vật {i}"),
                    appearance: String::new(),
                    status: "confirmed".into(),
                    source_project: "project".into(),
                    source_frame: i,
                    observations: 1,
                    user_locked: false,
                })
                .collect(),
            facts: (0..40)
                .map(|i| MemoryFact {
                    kind: "fact".into(),
                    key: format!("Sự kiện {i}"),
                    value: format!("Giá trị {i}"),
                    status: "confirmed".into(),
                    source_project: "project".into(),
                    source_frame: i,
                    source_quote: String::new(),
                })
                .collect(),
            last_project: "project".into(),
            last_frame: Some(40),
            ..Default::default()
        };
        let rendered = snapshot.render("");
        for i in 0..50 {
            assert!(rendered.contains(&format!("Nhân vật {i}")), "thiếu nhân vật {i}");
        }
        for i in 0..40 {
            assert!(rendered.contains(&format!("Sự kiện {i} = Giá trị {i}")), "thiếu fact {i}");
        }
    }
    fn observation(i: usize) -> FrameEvidence {
        FrameEvidence {
            frame_index: i,
            visual_event: "Cao Dương trao túi rồi rời đi".into(),
            characters: vec![FrameCharacter {
                id: "boy".into(),
                name: "Cao Dương".into(),
                confidence: 0.95,
                appearance: "áo xanh cổ trắng mang túi vải đỏ".into(),
            }],
            ocr_typed: vec![OcrItem {
                text: "Cao Dương".into(),
                translated_vi: String::new(),
                kind: "dialogue".into(),
                speaker_id: "boy".into(),
            bbox_2d: None, }],
            ..Default::default()
        }
    }
    fn result(i: usize) -> FrameResult {
        let e = observation(i);
        FrameResult {
            chapter_id: String::new(),
            scene_id: String::new(),
            chapter_number: 0,
            frame_index: i,
            narration_text: "Cao Dương rời đi.".into(),
            warnings: vec![],
            characters: e.characters,
            visual_event: e.visual_event,
            ocr_typed: e.ocr_typed,
            characters_visible: vec![],
            speaker_meta: vec![],
            writer_provider: String::new(),
            writer_model: String::new(),
            error: String::new(),
            scene_purpose: String::new(),
            emotion: String::new(),
            importance_score: 0.,
            vision_confidence: 0.95,
            memory_revision: 0,
            memory_proposals: vec![],
            location: String::new(),
            scene_transition: String::new(),
        }
    }
    #[test]
    fn prompt_state_budget_preserves_durable_memory_and_current_scene() {
        let mut snapshot=StoryMemorySnapshot{last_project:"A".into(),..Default::default()};
        snapshot.scene_state.insert("location".into(),"Chiến Trường Số 3".into());
        snapshot.scene_state.insert("visible".into(),"Lâm Mặc Ngữ, Ninh Y Y".into());
        snapshot.scene_state.insert("last_event".into(),"quái vật xuất hiện".into());
        for n in 0..2000 {let name=format!("old-state-{n}");snapshot.scene_state.insert(name.clone(),"v".repeat(500));snapshot.facts.push(MemoryFact{kind:"state".into(),key:name,value:"v".into(),status:"confirmed".into(),source_project:"A".into(),source_frame:n,..Default::default()});}
        let original=serde_json::to_string(&snapshot).unwrap();let text=snapshot.render("quái vật");
        let state=text.split("TRẠNG THÁI CẢNH:").nth(1).unwrap().split("TRI THỨC CÓ NGUỒN:").next().unwrap();
        assert!(state.chars().count()<6200);assert!(state.contains("Chiến Trường Số 3"));assert!(state.contains("old-state-1999"));assert!(!state.contains("old-state-0:"));
        assert_eq!(original,serde_json::to_string(&snapshot).unwrap());
    }

    #[test]
    fn grounded_entity_promotion_and_unproven_name_stays_unknown() {
        let mut s = StoryMemorySnapshot {
            story_id: "s".into(),
            ..Default::default()
        };
        let mut f = observation(0);
        f.ocr_typed.clear();
        s.observe("A", &[f], &[]);
        assert_eq!(s.entities[0].status, "candidate");
        assert!(s.entities[0].name.is_empty());
        let id = s.entities[0].id.clone();
        s.observe("A", &[observation(1)], &[]);
        assert_eq!(s.entities.len(), 1);
        assert_eq!(s.entities[0].id, id);
        assert_eq!(s.entities[0].name, "Cao Dương");
    }
    #[test]
    fn rehydrated_unknown_keeps_identity_and_translated_atomic_fact_is_grounded() {
        let mut snapshot = StoryMemorySnapshot { story_id: "s".into(), ..Default::default() };
        let mut frame = observation(0);
        frame.characters[0].appearance = "áo xanh".into();
        frame.characters[0].name.clear();
        frame.ocr_typed = vec![OcrItem { text: "老夫可是52级的职业者".into(), translated_vi: "Lão phu là chức nghiệp giả cấp 52!".into(), kind: "dialogue".into(), speaker_id: "unknown_speaker".into(), bbox_2d: None, }];
        snapshot.observe("A", &[frame.clone()], &[MemoryProposal { kind: "fact".into(), key: "lão giả: lời tự xưng cấp bậc".into(), value: "chức nghiệp giả cấp 52".into(), source_frame: 0, source_quote: "老夫可是52级的职业者".into(), confidence: 0.95 }]);
        assert_eq!(snapshot.facts[0].status, "confirmed");
        let id = snapshot.entities[0].id.clone();
        snapshot.resolve_frames("A", std::slice::from_mut(&mut frame));
        let mut rehydrated = StoryMemorySnapshot { story_id: "s".into(), ..Default::default() };
        rehydrated.observe("A", &[frame], &[]);
        assert_eq!(rehydrated.entities[0].id, id);
        assert!(rehydrated.entities[0].name.is_empty());
    }

    #[test]
    fn manual_fact_revision_and_session_bootstrap_are_durable() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Revision").unwrap();
        let before = db.story_memory_snapshot(&story.id, None, None).unwrap().revision;
        db.add_story_memory(&story.id, "Cao Dương không phải main", "fact", &[]).unwrap();
        let after = db.story_memory_snapshot(&story.id, None, None).unwrap();
        assert!(after.revision > before);
        assert!(after.render("").contains("Cao Dương không phải main"));
        db.mark_session_memory_revision("vision-test", after.revision).unwrap();
        assert_eq!(db.session_memory_revision("vision-test").unwrap(), Some(after.revision));
        assert_eq!(db.session_memory_revision("writer-test").unwrap(), None);
    }
    #[test]
    fn fact_quote_and_value_must_share_evidence_and_candidates_can_be_promoted() {
        let mut s = StoryMemorySnapshot::default();
        let mut f = observation(0);
        f.ocr_typed.push(OcrItem { text: "骷髅战士".into(), translated_vi: "Chiến Sĩ Khô Lâu".into(), kind: "system".into(), speaker_id: "system".into(), bbox_2d: None, });
        let mut p = MemoryProposal { kind: "glossary".into(), key: "骷髅战士".into(), value: "Chiến Sĩ Khô Lâu".into(), source_frame: 0, source_quote: "Cao Dương".into(), confidence: 0.95 };
        s.observe("A", &[f.clone()], &[p.clone()]);
        assert_eq!(s.facts[0].status, "candidate");
        p.source_quote = "骷髅战士".into();
        s.observe("A", &[f], &[p]);
        assert_eq!(s.facts.len(), 1);
        assert_eq!(s.facts[0].status, "confirmed");
    }
    #[test]
    fn chained_manual_merges_do_not_resurrect_renamed_entities() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Merge").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        let mut results = Vec::new();
        for i in 0..3 {
            let mut r = result(i);
            r.characters[0].id = format!("unknown-{i}");
            r.characters[0].name.clear();
            r.characters[0].appearance = format!("áo màu {i}");
            r.ocr_typed.clear();
            results.push(r);
        }
        let b = StoryBatchCommit { story_id: story.id.clone(), project_id: "A".into(), fingerprint: "fp".into(), results, proposals: vec![], summary: String::new(), recent: vec![] };
        db.stage_story_batch(&b).unwrap(); db.commit_story_batch(&b).unwrap();
        let ids: Vec<_> = db.story_memory_snapshot(&story.id, Some("A"), None).unwrap().entities.iter().map(|e|e.id.clone()).collect();
        db.review_story_memory(&story.id, &serde_json::json!({"kind":"entity","key":ids[0],"value":"Tên trước gộp"})).unwrap();
        db.review_story_memory(&story.id, &serde_json::json!({"kind":"merge","key":ids[0],"value":ids[1]})).unwrap();
        db.review_story_memory(&story.id, &serde_json::json!({"kind":"merge","key":ids[1],"value":ids[2]})).unwrap();
        let merged = db.story_memory_snapshot(&story.id, Some("A"), None).unwrap();
        assert_eq!(merged.entities.len(), 1);
        assert_eq!(merged.entity_aliases[&ids[0]], ids[2]);
        assert_eq!(merged.entity_aliases[&ids[1]], ids[2]);
    }
    #[test]
    fn important_fact_survives_one_hundred_frames_and_user_lock_survives_rewind() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let s = db.create_story("Long").unwrap();
        db.ensure_project_lineage(&s.id, "A").unwrap();
        db.prepare_narration_run(&s.id, "A", 0, "fp").unwrap();
        for i in 0..100 {
            let proposals = if i == 0 {
                vec![MemoryProposal {
                    kind: "fact".into(),
                    key: "chiếc túi".into(),
                    value: "trao túi".into(),
                    source_frame: 0,
                    source_quote: "trao túi".into(),
                    confidence: 0.95,
                }]
            } else {
                vec![]
            };
            let batch = StoryBatchCommit {
                story_id: s.id.clone(),
                project_id: "A".into(),
                fingerprint: "fp".into(),
                results: vec![result(i)],
                proposals,
                summary: String::new(),
                recent: vec![],
            };
            db.stage_story_batch(&batch).unwrap();
            db.commit_story_batch(&batch).unwrap();
        }
        let snapshot = db
            .story_memory_snapshot(&s.id, Some("A"), Some(100))
            .unwrap();
        assert!(snapshot
            .render("chiếc túi")
            .contains("[fact] chiếc túi = trao túi"));
        db.prepare_story_memory(&s.id, "A", 100, "new-prompt-fingerprint").unwrap();
        let preserved = db.story_memory_snapshot(&s.id, Some("A"), Some(100)).unwrap();
        assert!(preserved.render("chiếc túi").contains("[fact] chiếc túi = trao túi"));
        assert_eq!(preserved.timeline.len(), snapshot.timeline.len());
        let id = &snapshot.entities[0].id;
        db.review_story_memory(&s.id,&serde_json::json!({"kind":"entity","key":id,"value":"Tên người dùng khóa","appearance":"áo xanh cổ trắng mang túi vải đỏ"})).unwrap();
        db.review_story_memory(
            &s.id,
            &serde_json::json!({"kind":"fact","key":"fact:chiếc túi","value":"Túi đồ chuẩn"}),
        )
        .unwrap();
        db.prepare_story_memory(&s.id, "A", 0, "fp").unwrap();
        let reset = db.story_memory_snapshot(&s.id, Some("A"), Some(0)).unwrap();
        assert!(reset.timeline.is_empty());
        assert!(reset
            .entities
            .iter()
            .any(|e| e.name == "Tên người dùng khóa" && e.user_locked));
        assert!(reset.render("chiếc túi").contains("Túi đồ chuẩn"));
    }
    #[test]
    fn writer_invention_is_rejected_and_conflicting_fact_not_overwritten() {
        let mut s = StoryMemorySnapshot {
            story_id: "s".into(),
            ..Default::default()
        };
        let f = observation(0);
        let p = MemoryProposal {
            kind: "relation".into(),
            key: "father".into(),
            value: "cha của main".into(),
            source_frame: 0,
            source_quote: "không có trong ảnh".into(),
            confidence: 1.,
        };
        s.observe("A", &[f.clone()], &[p]);
        assert!(s.facts.is_empty());
        let p = MemoryProposal {
            kind: "fact".into(),
            key: "action".into(),
            value: "trao túi".into(),
            source_frame: 0,
            source_quote: "trao túi".into(),
            confidence: 1.,
        };
        s.observe("A", &[f.clone()], &[p.clone()]);
        let mut other = p;
        other.value = "rời đi".into();
        other.source_quote = "rời đi".into();
        s.observe("A", &[f], &[other]);
        assert_eq!(s.facts[0].value, "trao túi");
        assert_eq!(s.conflicts.len(), 1);
    }
    #[test]
    fn key_eq_is_case_and_space_insensitive() {
        assert!(key_eq("Cao Duong", "cao  duong"));
        assert!(key_eq("Fakta", "fakta"));
        assert!(!key_eq("Cao", "Cao Duong"));
        assert!(!key_eq("abc", "def"));
    }

#[test]
    fn durable_learning_lineage_rewind_and_journal_recovery() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("S").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.prepare_narration_run(&story.id, "A", 0, "fp").unwrap();
        let b = StoryBatchCommit {
            story_id: story.id.clone(),
            project_id: "A".into(),
            fingerprint: "fp".into(),
            results: vec![result(0)],
            proposals: vec![],
            summary: "past".into(),
            recent: vec!["Cao Dương rời đi.".into()],
        };
        db.stage_story_batch(&b).unwrap();
        assert_eq!(
            db.story_memory_snapshot(&story.id, Some("A"), None)
                .unwrap()
                .entities
                .len(),
            0
        );
        assert_eq!(
            db.recover_story_batches(&story.id, "A", &[(0, b.results[0].narration_text.clone())])
                .unwrap(),
            1
        );
        assert_eq!(db.recover_story_batches(&story.id, "A", &[]).unwrap(), 0);
        db.complete_narration_run(&story.id, "A").unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A"))
            .unwrap();
        let s = db
            .story_memory_snapshot(&story.id, Some("B"), Some(0))
            .unwrap();
        assert_eq!(s.entities[0].name, "Cao Dương");
        assert!(s.render("").contains("rời đi"));
        assert!(db
            .story_memory_snapshot(&story.id, Some("unrelated"), None)
            .unwrap()
            .entities
            .is_empty());
        assert!(db
            .story_memory_snapshot(&story.id, Some("A"), Some(0))
            .unwrap()
            .entities
            .is_empty());
        db.prepare_story_memory(&story.id, "A", 0, "fp").unwrap();
        assert!(db
            .story_memory_snapshot(&story.id, Some("A"), None)
            .unwrap()
            .timeline
            .is_empty());
    }

    #[test]
    fn rewind_truncates_overlapping_batch_and_keeps_earlier_evidence() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Rewind").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.prepare_narration_run(&story.id, "A", 0, "fp").unwrap();
        let b1 = StoryBatchCommit {
            story_id: story.id.clone(),
            project_id: "A".into(),
            fingerprint: "fp".into(),
            results: vec![result(0), result(1), result(2)],
            proposals: vec![MemoryProposal {
                kind: "fact".into(),
                key: "chiếc túi".into(),
                value: "trao túi".into(),
                source_frame: 0,
                source_quote: "trao túi".into(),
                confidence: 0.95,
            }],
            summary: "trước biên".into(),
            recent: vec!["trước biên".into()],
        };
        db.stage_story_batch(&b1).unwrap();
        db.commit_story_batch(&b1).unwrap();
        let b2 = StoryBatchCommit {
            story_id: story.id.clone(),
            project_id: "A".into(),
            fingerprint: "fp".into(),
            results: vec![result(3), result(4)],
            proposals: vec![MemoryProposal {
                kind: "fact".into(),
                key: "sau biên".into(),
                value: "sau biên".into(),
                source_frame: 4,
                source_quote: "sau biên".into(),
                confidence: 0.95,
            }],
            summary: "sau biên".into(),
            recent: vec!["sau biên".into()],
        };
        db.stage_story_batch(&b2).unwrap();
        db.commit_story_batch(&b2).unwrap();

        db.prepare_story_memory(&story.id, "A", 1, "fp").unwrap();
        let text = db
            .story_memory_snapshot(&story.id, Some("A"), None)
            .unwrap()
            .render("");
        assert!(text.contains("trao túi"), "{text}");
        assert!(!text.contains("sau biên"), "{text}");

        let batches: i64 = db
            .conn
            .lock()
            .unwrap()
            .query_row(
                "SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1 AND project_id='A'",
                params![story.id],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(batches, 1);
    }

    #[test]
    fn test_story_memory_checkpoint_creation_and_rewind_invalidation() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("CheckpointTest").unwrap();
        db.ensure_project_lineage(&story.id, "P1").unwrap();

        let b0 = StoryBatchCommit {
            story_id: story.id.clone(),
            project_id: "P1".into(),
            fingerprint: "fp0".into(),
            results: vec![result(0)],
            proposals: vec![],
            summary: "summary0".into(),
            recent: vec![],
        };
        db.stage_story_batch(&b0).unwrap();
        db.commit_story_batch(&b0).unwrap();

        let ckpt_count: i64 = db.conn.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM story_memory_checkpoints WHERE story_id=?1 AND project_id='P1'",
            params![story.id],
            |r| r.get(0),
        ).unwrap();
        assert_eq!(ckpt_count, 1);

        let snap = db.story_memory_snapshot(&story.id, Some("P1"), None).unwrap();
        assert_eq!(snap.entities.len(), 1);

        db.prepare_story_memory(&story.id, "P1", 0, "fp_rewind").unwrap();
        let ckpt_count_after: i64 = db.conn.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM story_memory_checkpoints WHERE story_id=?1 AND project_id='P1'",
            params![story.id],
            |r| r.get(0),
        ).unwrap();
        assert_eq!(ckpt_count_after, 0);
    }

    #[test]
    fn ancestor_rewind_invalidates_descendant_checkpoints_but_keeps_their_evidence() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Lineage checkpoints").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        db.set_project_predecessor(&story.id, "C", Some("B")).unwrap();
        for (project, frame) in [("A", 0), ("B", 1), ("C", 2)] {
            let batch = StoryBatchCommit {
                story_id: story.id.clone(), project_id: project.into(), fingerprint: "fp".into(),
                results: vec![result(frame)], proposals: vec![], summary: String::new(), recent: vec![],
            };
            db.stage_story_batch(&batch).unwrap();
            db.commit_story_batch(&batch).unwrap();
        }
        let before = db.story_memory_snapshot(&story.id, Some("C"), None).unwrap();
        assert_eq!(before.timeline.len(), 3);
        let count: i64 = db.conn.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM story_memory_checkpoints WHERE story_id=?1 AND project_id='C'",
            params![story.id], |row| row.get(0),
        ).unwrap();
        assert!(count > 0);

        db.prepare_story_memory(&story.id, "A", 0, "new-fp").unwrap();
        let after = db.story_memory_snapshot(&story.id, Some("C"), None).unwrap();
        assert!(!after.timeline.iter().any(|entry| entry.source_project == "A"));
        assert_eq!(after.timeline.iter().map(|entry| entry.source_project.as_str()).collect::<Vec<_>>(), vec!["B", "C"]);
    }

    #[test]
    fn character_bible_edit_reconciles_existing_checkpoint_entity() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Bible checkpoint").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        let char_bible = db.create_character(&story.id, "Old name", "", "", "Old appearance", "", "").unwrap();
        let batch = StoryBatchCommit {
            story_id: story.id.clone(), project_id: "A".into(), fingerprint: "fp".into(),
            results: vec![result(0)], proposals: vec![], summary: String::new(), recent: vec![],
        };
        db.stage_story_batch(&batch).unwrap();
        db.commit_story_batch(&batch).unwrap();
        assert!(db.story_memory_snapshot(&story.id, Some("A"), None).unwrap().entities.iter().any(|e| e.id == char_bible.id && e.name == "Old name"));

        db.update_character(&char_bible.id, "New name", "", "", "New appearance", "", "").unwrap();
        let restored = db.story_memory_snapshot(&story.id, Some("A"), None).unwrap();
        let entity = restored.entities.iter().find(|e| e.id == char_bible.id).unwrap();
        assert_eq!(entity.name, "New name");
        assert_eq!(entity.appearance, "New appearance");
        assert!(entity.user_locked);
    }

    #[test]
    fn changing_predecessor_invalidates_current_and_descendant_snapshots() {
        let db = StoryDb::new(std::path::Path::new(":memory:")).unwrap();
        let story = db.create_story("Reparent checkpoints").unwrap();
        db.ensure_project_lineage(&story.id, "A").unwrap();
        db.set_project_predecessor(&story.id, "B", Some("A")).unwrap();
        db.set_project_predecessor(&story.id, "C", Some("B")).unwrap();
        for (project, frame) in [("A", 0), ("B", 1), ("C", 2)] {
            let batch = StoryBatchCommit {
                story_id: story.id.clone(), project_id: project.into(), fingerprint: "fp".into(),
                results: vec![result(frame)], proposals: vec![], summary: String::new(), recent: vec![],
            };
            db.stage_story_batch(&batch).unwrap();
            db.commit_story_batch(&batch).unwrap();
        }
        assert_eq!(db.story_memory_snapshot(&story.id, Some("C"), None).unwrap().timeline.len(), 3);
        db.set_project_predecessor(&story.id, "B", None).unwrap();
        for project in ["B", "C"] {
            let snapshot = db.story_memory_snapshot(&story.id, Some(project), None).unwrap();
            assert!(snapshot.timeline.is_empty(), "stale timeline for {project}");
        }
        let unaffected = db.story_memory_snapshot(&story.id, Some("A"), None).unwrap();
        assert_eq!(unaffected.timeline.iter().map(|entry| entry.source_project.as_str()).collect::<Vec<_>>(), vec!["A"]);
        let (batches, checkpoints): (i64, i64) = db.conn.lock().unwrap().query_row(
            "SELECT
                (SELECT COUNT(*) FROM story_memory_batches WHERE story_id=?1 AND project_id IN ('B', 'C')),
                (SELECT COUNT(*) FROM story_memory_checkpoints WHERE story_id=?1 AND project_id IN ('B', 'C'))",
            params![story.id],
            |row| Ok((row.get(0)?, row.get(1)?)),
        ).unwrap();
        assert_eq!(batches, 0);
        assert_eq!(checkpoints, 0);
    }
}
