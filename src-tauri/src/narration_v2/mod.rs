pub mod ai_call;
pub mod analyst;
pub mod beats;
pub mod beats_context;
pub mod beats_pipeline;
#[cfg(test)]
pub mod beats_golden_tests;
pub mod beats_review;
pub mod beats_writer;
pub mod context_pack;
#[cfg(any(test, feature = "legacy-narra-bench"))]
pub mod engine;
pub mod entity_registry;
pub mod gate;
pub mod json_parse;
pub mod narrator;
pub mod qc;
pub mod rolling_state;
pub mod router;
pub mod speaker_lock;
pub mod types;
pub mod vision_sheet;

#[cfg(any(test, feature = "legacy-narra-bench"))]
pub use engine::{DynamicAiConfig, TwoCallNarrationEngine};
pub use types::{FrameRef, FrameResult, NarrationRunStopped};
#[cfg(test)]
mod memory_e2e_tests;

pub mod opencode;
pub mod opencode_workspace;
