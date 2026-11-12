use serde::{Deserialize, Serialize};
use super::{context_pack::ContextPack, router::{TierHealthTracker, TierTarget}};

pub struct StageRequest<'a> {
    pub targets: &'a [TierTarget],
    pub tracker: Option<&'a TierHealthTracker>,
    pub context: &'a ContextPack,
    pub correlation_id: &'a str,
    pub on_fallback: Option<&'a (dyn Fn(&str, &str, &str) + Send + Sync)>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ScenePlan {
    pub frame_indices: Vec<usize>,
    #[serde(default)] pub summary: String,
    #[serde(default)] pub transition: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SceneDraft {
    pub script: String,
    #[serde(default)] pub provider: String,
    #[serde(default)] pub model: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ReviewResult {
    pub passed: bool,
    #[serde(default)] pub issues: Vec<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AlignedSegment {
    pub frame_indices: Vec<usize>,
    pub text: String,
}
