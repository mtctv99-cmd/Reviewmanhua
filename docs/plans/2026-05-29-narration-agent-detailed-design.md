# Design sâu: NarrationAgent (engine kể chuyện v3)

> Ngày: 2026-05-29 · Trạng thái: **Thiết kế chi tiết** (tiếp nối spec v3) · Bổ sung cho `2026-05-29-narration-engine-v3-agent-spec.md`
> Quyết định đã chốt với user: điều phối **hybrid**, critic dừng **ngưỡng điểm + max vòng**, vision gom **theo scene (≤5 ảnh)**.

---

## 1. Quyết định kiến trúc (đã chốt)

| Vấn đề | Quyết định | Hệ quả thiết kế |
|---|---|---|
| Kiểu điều phối | **Hybrid**: khung pipeline cố định + LLM quyết nhánh tại điểm then chốt | Agent có "decision points" rõ ràng, không tự do hoàn toàn → dễ debug, vẫn linh hoạt |
| Dừng critic | **score ≥ ngưỡng (mặc định 7/10) HOẶC đạt max vòng (mặc định 3)** | CriticTool trả score; agent lặp writer↔critic tới khi thỏa |
| Gom ảnh vision | **Theo scene (≤5 ảnh/call)** | ScenePlanner chạy TRƯỚC vision; vision nhận cả scene |

## 2. Khung điều phối hybrid — pipeline cố định + 3 decision point

```
run(frames)
  │
  ├─ [A] ScenePlanner.plan(frames)         # gom scene + tempo (1 AI call/batch)
  │
  └─ for each scene:
       ├─ [B] VisionTool.analyze(scene.frames ≤5)   # 1 call Copilot, nhiều ảnh
       │       └─ DECISION 1: evidence "mỏng"/ocr nghi ngờ → vision lại 1 ảnh/frame
       │
       ├─ [C] RagTool.retrieve(scene.query, char_ids)  # hybrid BM25+vector
       │       └─ DECISION 2: scene "nặng lore" (reveal/intro) → top_k cao hơn
       │
       ├─ [D] CharacterTool.resolve(scene, evidence)   # registry + discovery
       │
       └─ for each frame in scene:
            ├─ [E] WriterTool.write(frame, evidence, rag_ctx, char_locks)
            └─ [F] critic_loop(draft):                 # DECISION 3
                     round = 0
                     while round < max_rounds:
                        report = CriticTool.review(text)   # rule + AI score
                        if report.score >= threshold and report.passed: break
                        text = CriticTool.repair(text, report.issues)  # hoặc Writer rewrite
                        round += 1
                     persist + emit SSE
```

**3 decision point** là nơi "hybrid" thể hiện — pipeline cố định nhưng LLM/heuristic quyết có rẽ nhánh hay không:
- **D1 (vision retry)**: nếu evidence của một frame trong scene bị `extraction_failed` hoặc confidence thấp → tách riêng frame đó, vision lại đơn lẻ. Tránh 1 frame xấu kéo cả scene.
- **D2 (rag depth)**: scene purpose ∈ {reveal, character_intro} → top_k RAG cao hơn (nhiều lore); scene transition → bỏ qua RAG cho rẻ.
- **D3 (critic loop)**: vòng lặp writer↔critic theo ngưỡng điểm.

## 3. Hợp đồng từng tool (interface chốt)

Tất cả tool nhận `ChatRouter` + `CallProfile` qua resolver (Stage 0/1 đã xong). Không tool nào tự tạo client.

### 3.1 ScenePlanner
```python
class ScenePlanner:
    def __init__(self, router: ChatRouter, profile: CallProfile): ...
    async def plan(self, frames: list[FrameRef]) -> list[Scene]:
        # 1 AI call cho cả batch: gom frame liền kề thành scene + tempo + purpose.
        # Fallback rule-based khi AI lỗi (gom theo importance_score).
```
`Scene`: `{scene_id, frame_indices[≤5], purpose, tempo, emotion, primary_beat_frame}`. Ràng buộc cứng: `len(frame_indices) ≤ 5` để khớp `MAX_ATTACHMENTS` Copilot. Scene dài hơn 5 frame → planner tự chia nhỏ.

### 3.2 VisionTool (Stage 3)
```python
class VisionTool:
    async def analyze(self, scene: Scene, registry: CharacterRegistry
                      ) -> list[Evidence]:
        # 1 ChatMessage, nhiều image_paths (≤5). Prompt yêu cầu trả MẢNG
        # evidence theo frame_index. Bê system prompt + OCR typing rules
        # từ pools/vision.py (tài sản chất lượng).
    async def analyze_single(self, frame: FrameRef, ...) -> Evidence:
        # D1 fallback: 1 ảnh/call khi multi-image trả evidence thiếu/lỗi.
```
**Rủi ro multi-image**: model có thể lẫn evidence giữa các ảnh. Giảm thiểu: đánh số ảnh rõ ("Ảnh 1/5 = frame 12"), validate đủ N evidence khớp frame_index, thiếu → D1 retry đơn lẻ.

### 3.3 RagTool (Stage 2 — ĐÃ XONG)
Đã có `narration/tools/rag_tool.py`. Agent gọi 1 lần/scene, truyền `query_text` = visual_event gộp của scene, `char_ids` từ evidence. D2 điều chỉnh `top_k`.

### 3.4 CharacterTool (Stage 4b)
```python
class CharacterTool:
    def resolve(self, scene, evidence_list, registry) -> dict[frame_idx, CharLocks]:
        # Bê CharacterResolver + Pool_S discovery: match nhân vật đã biết,
        # tạo entry cho unmatched_candidates, quyết usage_rule (can_name/
        # describe_only), trả character locks cho writer mỗi frame.
```
Đây là logic bê từ `streaming_pipeline/pools/summary.py` + `resolvers/character_resolver.py`. Không gọi AI riêng (thuần logic + registry), trừ khi cần đặt tên mới.

### 3.5 WriterTool (Stage 4a)
```python
class WriterTool:
    async def write(self, frame, evidence, rag_ctx, char_locks,
                    recent_narrations, scene) -> Draft:
        # Bê _WRITER_SYSTEM_PROMPT từ pools/writer.py (gần nguyên văn).
        # Inject: evidence + rag_ctx.to_prompt_block() + char_locks +
        # recent_narrations (anti-repeat) + scene tempo/purpose.
```

### 3.6 CriticTool (Stage 4a)
```python
class CriticTool:
    async def review(self, text, ctx) -> CriticReport:
        # 2 lớp: rule_check (bê resolvers/critic.py: CJK, cấm từ, độ dài,
        # OCR must-include, lặp opener) → nếu pass rule, AI score 0-10.
    async def repair(self, text, issues, ctx) -> str:
        # 1 call sửa theo issues. Agent quyết lặp lại (D3).
report = {passed: bool, score: float(0-10), issues: list, needs_review: bool}
```

## 4. Mô hình dữ liệu (dataclass trong narration/models.py)

```python
@dataclass FrameRef:        index:int; image_path:str; image_hash:str=""
@dataclass Scene:           scene_id:str; frame_indices:list[int]; purpose:str
                            tempo:str; emotion:str=""; primary_beat_frame:int=0
@dataclass Evidence:        frame_index:int; visual_event:str; scene:str
                            ocr_typed:list[dict]; characters_visible:list[str]
                            unmatched_candidates:list[dict]; emotion:str
                            continuity_type:str; importance_score:float
                            confidence:float; extraction_failed:bool=False
@dataclass CharLocks:       allowed_names:list[str]; forbidden_names:list[str]
                            speaker_ref:str; usage_rule:str
@dataclass Draft:           frame_index:int; text:str; opener:str; connector:str
                            speaker_id:str=""
@dataclass CriticReport:    passed:bool; score:float; issues:list[str]
                            repaired_text:str=""; needs_review:bool=False
@dataclass FrameResult:     frame_index:int; narration_text:str; critic_score:float
                            needs_review:bool; rounds:int
```

`Evidence` cố ý gần với `streaming_pipeline/models.Evidence` để tái dùng prompt + validation. KHÔNG kế thừa — copy field cần thiết để cắt phụ thuộc engine cũ (sẽ xóa).

## 5. Tích hợp hệ thống (giữ contract, không vỡ frontend)

### 5.1 SSE — phát đúng event cũ
Agent phát đúng 3 event ở `streaming_pipeline/events.py` để editor live-update không đổi:
- `streaming_pipeline.frame.completed` sau mỗi frame xong (frame_index, narration_text, batch_index→scene_id, batch_progress).
- `streaming_pipeline.batch.stage_changed` khi đổi stage (vision/write/critic).
- `streaming_pipeline.pool.paused` khi rate-limit (giữ UX pause hiện có).
→ Giai đoạn chuyển tiếp: import lại từ `events.py`; khi xóa engine cũ thì DỜI 3 hằng + payload builder sang `narration/events.py`, giữ NGUYÊN tên string.

### 5.2 Persistence
Sau critic loop mỗi frame: `project_service.save_generated_frame_text(frame_index, text)`. Full-rerun từ đầu: `clear_generated_frame_texts(0)` trước khi chạy (khớp optimistic clear ở UI). Lưu thêm debug (critic_score, needs_review, rounds) qua `update_frame_pipeline_state` nếu có.

### 5.3 Vỏ giữ cho app boot
`StreamingPipelineService` giữ NGUYÊN 3 method (`run_batch`, `run_frame`, `validate_ai_runtime_ready`) để `service_container.py` + `jobs/manager.py` không đổi. Ruột 3 method gọi `NarrationAgent`. JobManager + route `/pipeline/run-batch` KHÔNG đổi.

### 5.4 Checkpoint/resume
Giữ `pipeline_progress.json` (scene-level thay vì batch-level): `{last_completed_scene, total_scenes, status}`. `start_frame_index` từ route map sang "bỏ qua scene đã xong". Cancel: check giữa scene và giữa frame (như hiện tại).

## 6. Per-call profile cho từng tool (khớp Stage 1)

| Tool | call_site | backend mặc định | lý do |
|---|---|---|---|
| ScenePlanner | `scene_plan` | provider | suy luận cấu trúc, cần model mạnh, ít call |
| VisionTool | `vision` | copilot | đọc ảnh tốt + rẻ + 5 ảnh/call; fallback provider |
| (RAG embed) | — | embedder local | fastembed, không qua router |
| WriterTool | `writer` | provider | văn phong ổn định; fallback copilot |
| CriticTool.review | `critic` | provider | chấm điểm cần nhất quán, temp=0 |
| CriticTool.repair | `repair` | provider | sửa văn; fallback copilot |

User chỉnh tất cả qua `narration_engine_v3.call_profiles` (Stage 1 resolver đã đọc được).

## 7. Thứ tự build (cập nhật, khớp task)

| Stage | Nội dung | Phụ thuộc | Trạng thái |
|---|---|---|---|
| 0 | ChatPort + adapters + Router | — | ✅ xong (6 test) |
| 1 | settings resolver → CallProfile | schema settings* | ✅ xong (6 test) — *cần đồng bộ sau khi task settings của user xong |
| 2 | RagTool per-scene | 0 | ✅ xong (6 test) |
| 3 | VisionTool (5 ảnh/scene) + ScenePlanner | 0 | ⏳ |
| 4a | WriterTool + CriticTool (loop) | 0,2 | ⏳ |
| 4b | CharacterTool (registry + discovery) | — | ⏳ |
| 5 | NarrationAgent orchestrator (hybrid loop + SSE + persist) | 3,4a,4b | ⏳ |
| 6 | Wire vào StreamingPipelineService.run_batch, verify, xóa V→S→W | 5 | ⏳ |

Nguyên tắc giữ nguyên: mỗi stage merge được + có unit test; KHÔNG đụng `streaming_pipeline` tới Stage 6; frontend/SSE/job API không đổi.

## 8. Rủi ro & cách giảm thiểu

- **Multi-image lẫn evidence** (rủi ro chất lượng cao nhất): đánh số ảnh trong prompt, validate đủ N evidence khớp frame_index, thiếu/lẫn → D1 retry đơn lẻ. Cần test thật trên máy có Copilot.
- **Copilot chậm cho writer số lượng lớn**: mặc định writer=provider API, vision=copilot. User đổi được per-call.
- **Verify end-to-end cần máy user**: VM Cowork thiếu fastapi + Copilot browser. Unit test chạy được trong VM; integration test (boot backend, chạy Run thật) phải làm trên Windows có venv đầy đủ.
- **Schema settings đổi**: Stage 1 resolver giả định `narration_engine_v3.call_profiles`. Khi task settings của user xong, đồng bộ resolver theo schema thật trước khi build tiếp.
- **pipeline_version / idempotency**: cân nhắc bump version cho engine v3 (CLAUDE.md ghi version là cache key); KHÔNG rewrite giá trị project cũ.

## 9. Câu cần user chốt trước Stage 5

1. Ngưỡng điểm critic mặc định (đề xuất 7/10) và max vòng (đề xuất 3) — ok chưa?
2. Khi critic không đạt sau max vòng: giữ bản điểm cao nhất + cờ `needs_review`, hay giữ bản cuối? (đề xuất: bản điểm cao nhất + cờ).
3. ScenePlanner: cho LLM gom scene (chất lượng hơn, +1 call/batch) hay rule-based theo importance_score (rẻ, nhanh)? (đề xuất: LLM, fallback rule).
