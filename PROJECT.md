# Project: 4-Tier Hierarchical Narration Engine for MK Studio v1

## Architecture
Hệ thống tạo kịch bản dẫn truyện tranh (Manhua/Webtoon Recap Engine) phân tách 4 tầng chuyên biệt trên nền StateGraph:
1. **Tier 1: Vision Reader** (`app_backend/narration/vision_stream.py`, `models.py`)
   - Trích xuất dữ kiện khách quan thuần túy (`FrameEvidence`: characters, location, visual_events, dialogue_ocr, emotion, importance).
   - Tuyệt đối cấm văn xuôi/phóng tác để triệt tiêu hallucination.
   - `LookaheadBuffer` quét trước 5-10 frames cho ngữ cảnh nối tiếp.
2. **Tier 2: Hierarchical Story Memory** (`app_backend/narration/chapter_context.py`, `models.py`, `station_nodes.py`)
   - 4 cấp độ ký ức: `GlobalMemory` (CharacterBible, World Lore), `ChapterMemory` (tiến trình chương), `SceneMemory` (cửa sổ 10 frames gần nhất), `PageFrameMemory` (dữ kiện frame hiện tại).
   - `SlidingCompactor`: Nén trượt ký ức lũy kế đảm bảo token prompt luôn `< 4000 tokens` xuyên suốt 500-1000 frames.
   - SQLite Checkpointer lưu vết graph execution và phục hồi sự cố.
3. **Tier 3: Story Planner** (`app_backend/narration/logic_agent.py`, `models.py`)
   - Định hướng mục đích phân cảnh (`PlanGuidance`: Scene Goal, Narrative Hook, Climax, Key Events).
   - Phân định triệt để `Fact vs Inference`: `FACT` (chắc chắn -> khẳng định), `INFERENCE` (suy luận logic -> phỏng đoán mềm), `UNKNOWN` (chưa rõ -> cấm bịa).
   - Sinh `WriterGuidance` phân tách thoại bắt buộc (`must_include_lines`) và kịch bản hệ thống (`ocr_plan`).
4. **Tier 4: Narration Writer & Revision Checker** (`app_backend/narration/writer_agent.py`, `qc_repair_agent.py`, `reviewer.py`)
   - **Narration Writer**: Văn phong YouTube Review triệu view (nguyên nhân -> kết quả, kịch tính, quy tắc gọi tên Main *Khương Thái Hằng* / *main* / *thanh niên* / *hắn*, câu ngắn tối ưu TTS).
   - **4-Way Revision QC Checker**: Kiểm duyệt 4 chiều (Fact Check, Continuity, Narrative Hook, TTS Flow).
   - **Targeted Surgical Rewrite**: Phẫu thuật viết lại CHỈ các frame lỗi, lặp lại tối đa 2 lần (`MAX_RETRIES = 2`).
5. **StateGraph Engine & Pipeline Wiring** (`app_backend/narration/graph.py`, `graph_state.py`, `pipeline.py`)
   - Kết nối 6 trạm StateGraph: `vision_station` -> `logic_station` -> `writer_station` -> `qc_station` -> `repair_station` / `memory_manager` -> `END`.
   - Hỗ trợ cả LangGraph và NativeStateGraph, checkpoint SQLite bền vững.

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| F1 | Factual Frame Extraction | Trích xuất sự kiện hình ảnh, OCR, nhân vật, cảm xúc sang JSON thuần túy | M2 | ORIGINAL_REQUEST §R1 |
| F2 | Lookahead Buffer Scan | Quét trước 5-10 frames thu thập ngữ cảnh chuỗi tranh và bong bóng thoại | M2 | ORIGINAL_REQUEST §R1 |
| F3 | Hallucination Elimination Guard | Cấm Vision viết văn xuôi phóng tác để triệt tiêu việc tự chế xuất thân | M2 | ORIGINAL_REQUEST §R1 |
| F4 | 4-Tier Memory Hierarchy | Quản lý 4 tầng ký ức (Global, Chapter, Scene 10 frames, Page/Frame) | M2 | ORIGINAL_REQUEST §R2 |
| F5 | Sliding Compaction (<4000 tokens) | Nén trượt ký ức lũy kế đảm bảo prompt luôn <4000 tokens cho 500-1000 frames | M2 | ORIGINAL_REQUEST §R2 |
| F6 | SQLite Checkpoint Saver | Lưu vết trạng thái graph sau mỗi trạm vào SQLite (`narration_checkpoints`) | M2 | ORIGINAL_REQUEST §R1-R2 |
| F7 | Scene Intent & Goal Framing | Định hướng mục đích phân cảnh (Scene Goal, Hook, Climax, Key Events) | M3 | ORIGINAL_REQUEST §R3 |
| F8 | Fact vs Inference vs Unknown Tagging | Phân loại FACT (khẳng định), INFERENCE (mềm), UNKNOWN (cấm bịa) | M3 | ORIGINAL_REQUEST §R3 |
| F9 | YouTube Review Narration Generation | Sinh lời dẫn review cuốn hút (nguyên nhân -> kết quả, hook, suspense) | M4 | ORIGINAL_REQUEST §R4 |
| F10 | Protagonist Naming Rules | Luân chuyển gọi tên nhân vật chính (*Khương Thái Hằng*, *main*, *thanh niên*, *hắn*) | M4 | ORIGINAL_REQUEST §R4 |
| F11 | TTS Flow Optimization | Tối ưu nhịp đọc TTS: câu ngắn 8-18 từ, ngắt câu mượt, thoại trong ngoặc kép | M4 | ORIGINAL_REQUEST §R4 |
| F12 | Regex Sanitizer Guardrails | Tự động xóa từ mô tả tranh ("trong ảnh"), ID rò rỉ (`char_001`), lọc CJK | M4 | ORIGINAL_REQUEST §R4 |
| F13 | 4-Way Cross Inspection | Kiểm duyệt 4 chiều: Fact Check, Continuity, Narrative Hook, TTS Flow | M4 | ORIGINAL_REQUEST §R4 |
| F14 | Targeted Surgical Repair Loop | Phẫu thuật viết lại CHỈ các frame lỗi, bảo vệ với `repair_count < 2` | M4 | ORIGINAL_REQUEST §R4 |
| F15 | StateGraph Engine & Pipeline Wiring | Hoàn thiện StateGraph 6 trạm, tương thích API routes và JobManager | M5 | ORIGINAL_REQUEST §R1-R4 |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Schemas & Test Infrastructure | Định nghĩa đầy đủ data models (`models.py`, `graph_state.py`) và thiết lập E2E test suite framework (`tests/narration/`) | none | DONE |
| M2 | Tier 1 (Vision Reader) & Tier 2 (Story Memory) | Cài đặt `LookaheadBuffer`, Factual Vision Extraction, 4-Level Story Memory & `SlidingCompactor` (<4000 tokens) | M1 | DONE |
| M3 | Tier 3 (Story Planner: Fact vs Inference) | Cài đặt `StoryPlanner` (`PlanGuidance`, Fact vs Inference vs Unknown, Scene Goal, Narrative Hook) | M1, M2 | IN_PROGRESS |
| M4 | Tier 4 (Writer, 4-Way QC & Targeted Repair) | Cài đặt YouTube Review Writer, Protagonist Naming, TTS Flow, 4D QC Checker & Targeted Surgical Repair | M1, M3 | PLANNED |
| M5 | StateGraph Assembly, E2E Passing & Audit | Tích hợp StateGraph hoàn chỉnh, chạy 100% test suite, stress testing, adversarial hardening và Forensic Audit | M2, M3, M4 | PLANNED |

## Interface Contracts
### Tier 1 (Vision) ↔ Tier 3 (Planner) & Tier 4 (Writer)
- `FrameEvidence`: `frame_index`, `frame_type`, `characters`, `location`, `visual_events`, `dialogue_ocr`, `emotion`, `importance`
- `LookaheadBuffer`: `get_preview_evidences(current_fid, window_size=5..10) -> list[FrameEvidence]`

### Tier 2 (Memory) ↔ All Tiers
- `GlobalMemory`: `story_id`, `character_bible`, `world_setting`, `style_guide`, `forbidden_terms`
- `ChapterMemory`: `chapter_index`, `chapter_goal`, `rolling_summary`, `key_milestones`
- `SceneMemory`: `scene_id`, `scene_goal`, `frame_indices`, `recent_narrations`, `compressed_scene_history`
- `PageFrameMemory`: `frame_index`, `evidence`, `plan_guidance`, `writer_guidance`
- `SlidingCompactor.compact(rolling_summary, new_events, max_chars=5000) -> str`

### Tier 3 (Planner) ↔ Tier 4 (Writer)
- `PlanGuidance`: `scene_goal`, `narrative_hook`, `climax_target`, `key_events`, `epistemic_tags: dict[str, EpistemicStatus]`
- `WriterGuidance`: `focus`, `must_include_lines`, `ocr_plan`, `naming_directive`, `avoid`, `tone`

### Tier 4 (Writer) ↔ Tier 4 (QC/Repair)
- `draft_scripts`: `dict[int, str]` (Lời dẫn thô từng frame)
- `QCReport`: `status: "pass" | "fail"`, `issues: list[QCIssue]`, `repair_instruction: dict[int, str]`
- `final_scripts`: `dict[int, str]` (Kịch bản hoàn thiện cuối cùng)

## Code Layout
```
app_backend/narration/
├── models.py                   # Data models: EpistemicStatus, FrameEvidence, 4-Tier Memory, PlanGuidance, QCReport
├── graph_state.py              # NarrationGraphState TypedDict & create_initial_state
├── vision_stream.py            # Tier 1: VisionAnalyzer & LookaheadBuffer
├── chapter_context.py          # Tier 2: 4-Level Memory Manager & SlidingCompactor
├── logic_agent.py              # Tier 3: StoryPlanner (Fact vs Inference, Scene Goal, WriterGuidance)
├── writer_agent.py             # Tier 4: YouTube Review Style Writer (Naming, TTS Flow)
├── qc_repair_agent.py          # Tier 4: 4-Way QC Checker & Targeted Surgical Repair
├── reviewer.py                 # Tier 4: Sanitizer, Regex Guardrails, Anti-leak filters
├── station_nodes.py            # 6 Station Nodes & qc_router
├── graph.py                    # StateGraph Engine (LangGraph & NativeStateGraph + SqliteCheckpointer)
└── pipeline.py                 # Batch executor, Service wiring

tests/narration/
├── test_tier1_vision_reader.py # Unit tests Tier 1 (Factual extraction, Lookahead buffer, Anti-hallucination)
├── test_tier2_story_memory.py  # Unit tests Tier 2 (4 memory tiers, Sliding compaction, Token budget <4000)
├── test_tier3_story_planner.py # Unit tests Tier 3 (Fact vs Inference, Scene goal, Narrative hook)
├── test_tier4_writer_checker.py# Unit tests Tier 4 (YouTube style, Naming, TTS flow, 4D QC, Surgical repair)
└── test_narration_stategraph_e2e.py # E2E Integration tests (Happy path, Repair loop, Checkpointer, Invariants)
```
