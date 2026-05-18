export type ReviewAgentSceneRecord = {
  id: string;
  run_id: string;
  story_id: string;
  scene_index: number;
  frame_start: number;
  frame_end: number;
  purpose: string;
  pace: string;
  narration_density: string;
  scene_json?: string;
  created_at?: string;
  updated_at?: string;
};

export type ReviewAgentEvidenceLink = {
  sentence_index: number;
  frame: number;
  reason: string;
  risk?: string;
};

export type ReviewAgentCriticIssue = {
  type: string;
  severity: string;
  problem: string;
  fix_instruction: string;
  frame?: number | null;
};

export type ReviewAgentCriticReport = {
  passed?: boolean;
  score?: number;
  issues?: ReviewAgentCriticIssue[];
};

export type ReviewAgentScriptSegment = {
  segment_id: string;
  run_id: string;
  story_id: string;
  scene_id: string | null;
  segment_index: number;
  frame_start: number;
  frame_end: number;
  frames: number[];
  text_tts: string;
  target_duration_sec?: number | null;
  evidence_links: ReviewAgentEvidenceLink[];
  critic_report: ReviewAgentCriticReport;
  status: string;
  updated_at?: string;
};
