# Spec: Viết lại Engine Narration theo kiến trúc Agent tự điều phối

> Ngày: 2026-05-29 · Trạng thái: **Đã implement** trong `app_backend/narration/` (xem commit narration v3) · Tài liệu này giữ nguyên để theo dõi quyết định thiết kế. Các tham chiếu `streaming_pipeline/` và `services/narrator_agent/` bên dưới mô tả hiện trạng **trước** khi rewrite — cả hai đã bị xoá.
> Mục tiêu: chất lượng narration, RAG mạnh hơn, AI config per-call, agent tự điều phối tận dụng Copilot (vision 5 ảnh/lần) + provider API.

---

## Phần 1 — Hiện trạng (đã đọc code, không suy đoán)

### 1.1 Hai engine song song, một cái tốt đang nằm chết

Repo hiện có **hai** đường sinh text, và phần "agent" xịn nhất lại không được dùng:

| Thành phần | Vai trò | Có chạy trong luồng Run? |
|---|---|---|
| `streaming_pipeline/` (V→S→W) | Engine thật, 3-pool async | **CÓ** — là đường duy nhất khi bấm Run |
| `services/narrator_agent/agent.py` | Agent 4-stage, provider-agnostic, có vòng rewrite theo critic score | **KHÔNG** — không nơi nào gọi `NarratorAgent(...)` |
| `services/narrator_agent/service.py` | Chỉ cleanup hậu kỳ (sửa serialization/encoding/lặp opener) | Được wire nhưng route gọi nó đã bị gỡ |

Điểm mấu chốt: `agent.py` đã là **đúng hình dạng kiến trúc đích** bạn muốn (nhận `llm_adapter` bất kỳ, tách LLM khỏi logic, có scene planner + critic loop), nhưng nó được viết cho luồng review_agent cũ và không bao giờ chạy. `streaming_pipeline` mới hơn về mặt vận hành nhưng **đóng cứng vào Copilot**.

### 1.2 Luồng V→S→W hiện tại

`orchestrator.py` chạy 3 coroutine song song qua `asyncio.Queue`, mỗi pool 1 `Semaphore(1)`:
- **Pool_V (Vision)** `pools/vision.py`: xử lý **từng ảnh một** (`_process_frame`, dòng 178), gửi 1 image + registry + last_event → JSON evidence (visual_event, ocr_typed, characters_visible, continuity_type...).
- **Pool_S (Summary)** `pools/summary.py`: gom evidence của batch, cập nhật `PermanentContext` (character registry, scene arc) → `EnrichedBatch`.
- **Pool_W (Writer)** `pools/writer.py`: với mỗi frame, chạy resolver layer (CharacterResolver, OcrRouteResolver, FrameContextBuilder) → gọi AI sinh narration → anti-repeat guard → Critic (có AI-repair) → polish. File này 1339 dòng, là nơi quyết định chất lượng.

3 file context ghi riêng: `permanent.json` (S), `batch_local.json` (V), `narration.json` (W); checkpoint ở `pipeline_progress.json`.

### 1.3 Điểm chặn kiến trúc lớn nhất: LLM client đóng cứng

Trong `pools/base.py` dòng 111, **mọi** pool gọi AI qua đúng một đường:
```
raw_response = await asyncio.to_thread(self._client.chat_completion, call_messages)
```
`self._client` luôn là `_RotatingCopilotClient` (browser Copilot), khởi tạo trong `service._create_orchestrator()`. **Không có chỗ** chọn provider API (OpenAI/Gemini/Ollama) per-pool, dù `OpenAICompatibleClient` đã tồn tại và rất hoàn chỉnh. Đây là seam phải đập đầu tiên.

### 1.4 RAG đã xây xong nhưng KHÔNG wire vào vòng sinh text

Đây là lý do trực tiếp khiến "RAG chưa mạnh":
- `StoryContextSQLiteAdapter` (`core/adapters/story_db.py`) đã có bảng `vector_chunks`, cosine similarity, và `query_vector_chunks`.
- `StoryContextService.hybrid_retrieve()` + `retrieve_story_context()` (`core/story_context_service.py:260,338`) có hybrid BM25+vector với rerank theo stage/recency/character — **rất bài bản**.
- **NHƯNG**: grep toàn `streaming_pipeline/` cho `retrieve_story_context|hybrid_retrieve` → **0 kết quả**. Streaming chỉ gọi `apply_story_context_seed()` **một lần** lúc đầu run (`story_context_bridge.py`), nhồi story bible vào `PermanentContext`. Per-frame KHÔNG hề truy hồi vector. Toàn bộ RAG engine đang chạy không tải.

Hệ quả: writer chỉ thấy "story memory" tĩnh seed lúc đầu + recent narrations trong batch, không truy hồi được lore/fact liên quan ngữ nghĩa tới frame hiện tại.

### 1.5 Hạn chế chất lượng narration (trích cụ thể)

- **Vision 1 ảnh/lần** (`vision.py:178`) → không có ngữ cảnh liền kề khi phân tích, dễ sai continuity. Trong khi Copilot engine **đã hỗ trợ 5 ảnh/call** (`copilot_engine/service.py:28` `MAX_ATTACHMENTS = 5`). Năng lực có sẵn nhưng pipeline không dùng.
- **Anti-repeat bằng rule cứng** (`writer.py` + `validation/anti_repeat.py`): chống lặp opener/connector qua danh sách + regex, dễ tạo câu gượng.
- **Critic chủ yếu rule-based** (`resolvers/critic.py`): 9 check (forbidden token, CJK, độ dài, OCR must-include, lặp opener). AI-repair chỉ chạy **1 lần/frame** khi có lỗi, không có vòng lặp chất lượng đa lượt như `agent.py` có.
- **Mất ngữ cảnh xuyên batch**: `permanent_ctx` có thể "lag 1 batch" (orchestrator.py:129 ghi rõ "may lag by 1 batch — accepted") → xưng hô/scene có thể trễ.

### 1.6 AI settings — đã có khung per-stage nhưng chưa đủ

`core/settings.py` đã có `narration_pipeline.stage_pools` cho 6 stage (vision/summary/context/writer/final_check/repair) với field `model`/`provider`/`pool_key`/`profile` (dòng 119-126, 173-207). **Nhưng**:
- `resolve_ai_runtime()` (dòng 484) chỉ map ra **model name** per-stage; KHÔNG có temperature/max_tokens/base_url/api_key per-stage.
- `engine_mode` là **toàn cục** (`copilot` HOẶC `provider`, dòng 271) — không chọn được "vision dùng Copilot, writer dùng API" trong cùng một run.
- Field `provider` trong stage_pool được đọc nhưng runtime không thực sự route theo nó (pipeline luôn tạo Copilot client).

→ Khung dữ liệu gần đủ; thiếu tầng *resolve* biến config per-stage thành client thật per-call.

---

## Phần 2 — Kiến trúc đích

### 2.1 Nguyên tắc

1. **Tách LLM khỏi logic**: mọi lời gọi AI đi qua một `ChatPort` chung. Copilot và provider API là 2 implementation thay thế được, chọn per-call.
2. **Agent điều phối, không phải pipeline cứng**: một `NarrationAgent` quyết định bước tiếp theo (cần OCR lại? cần truy hồi lore? cần rewrite?), thay vì 3 pool chạy mù.
3. **RAG là tool của agent**, gọi per-frame/per-scene, không seed một lần.
4. **Config per-call là công dân hạng nhất**: mỗi "call site" (vision/summary/writer/critic/repair) có một `CallProfile` riêng.

### 2.2 Sơ đồ thành phần

```
                   ┌─────────────────────────────────────────┐
                   │            NarrationAgent                │
                   │  (điều phối: plan → execute → critic loop)│
                   └───────────────┬─────────────────────────┘
                                   │ dùng tools:
        ┌──────────────┬───────────┼────────────┬───────────────┐
        ▼              ▼           ▼            ▼               ▼
   VisionTool     RagTool    CharacterTool  WriterTool    CriticTool
   (5 ảnh/call)  (hybrid     (registry/     (sinh text)   (đa lượt
                  retrieve)   resolve tên)                  rewrite)
        │              │           │            │               │
        └──────────────┴─────┬─────┴────────────┴───────────────┘
                             ▼
                    ┌──────────────────┐
                    │    ChatPort      │  ← chọn impl per-call qua CallProfile
                    └────────┬─────────┘
                  ┌──────────┴──────────┐
                  ▼                     ▼
          CopilotChatAdapter    ProviderChatAdapter
          (browser, 5 ảnh)      (OpenAI/Gemini/Ollama)
                  │                     │
                  └─── fallback khi lỗi ─┘
```

### 2.3 ChatPort — interface hợp nhất

```python
# app_backend/ai/chat_port.py
from dataclasses import dataclass, field
from typing import Protocol

@dataclass(slots=True)
class ChatMessage:
    role: str                     # system | user | assistant
    text: str = ""
    image_paths: list[str] = field(default_factory=list)  # ≤5 cho Copilot

@dataclass(slots=True)
class ChatResult:
    text: str
    raw: dict | None = None
    provider: str = ""
    model: str = ""
    usage: dict | None = None

class ChatPort(Protocol):
    def complete(
        self,
        messages: list[ChatMessage],
        *,
        profile: "CallProfile",
    ) -> ChatResult: ...
    @property
    def supports_images(self) -> bool: ...
    @property
    def max_images_per_call(self) -> int: ...
```

Hai adapter bọc code SẴN CÓ (không viết lại transport):
- `CopilotChatAdapter` bọc `BuiltinCopilotClient` (đã hỗ trợ 5 ảnh, `MAX_ATTACHMENTS=5`).
- `ProviderChatAdapter` bọc `OpenAICompatibleClient` (đã có OpenAI/Gemini/Ollama + retry/SSE).

### 2.4 CallProfile + Router — config per-call

```python
# app_backend/ai/call_profile.py
@dataclass(slots=True)
class CallProfile:
    call_site: str            # "vision" | "summary" | "writer" | "critic" | "repair"
    backend: str              # "copilot" | "provider" | "auto"
    model: str = ""
    temperature: float = 0.4
    max_tokens: int = 2000
    fallback: list[str] = field(default_factory=list)  # vd ["provider","copilot"]

class ChatRouter:
    """Chọn ChatPort theo CallProfile; tự fallback khi lỗi/ratelimit."""
    def __init__(self, copilot: ChatPort, provider: ChatPort): ...
    def complete(self, messages, *, profile: CallProfile) -> ChatResult:
        chain = self._resolve_chain(profile)   # [primary, *fallback]
        for backend in chain:
            try:
                return self._port(backend).complete(messages, profile=profile)
            except (RateLimited, ProviderError) as e:
                continue
        raise AllBackendsFailed(profile.call_site)
```

`CallProfile` đọc từ `settings.json` mở rộng (xem 2.6). Đây chính là "AI setting cho từng việc gọi AI".

### 2.5 NarrationAgent — vòng điều phối

Giữ tư duy 4-stage của `agent.py` SẴN CÓ nhưng nâng thành agent thật:

```python
# app_backend/narration/agent.py
class NarrationAgent:
    def __init__(self, router: ChatRouter, rag: RagTool,
                 char: CharacterTool, settings: NarrationSettings): ...

    async def run(self, frames, *, on_progress, cancel_check) -> list[Narration]:
        scenes = await self.plan_scenes(frames)        # group + tempo
        for scene in scenes:
            # 1. VISION: 5 ảnh/call (tận dụng Copilot multi-image)
            evid = await self.vision_tool.analyze(scene.frames,
                       profile=self.settings.profile("vision"))
            # 2. RAG per-scene: truy hồi lore/fact liên quan (KHÁC hiện tại!)
            ctx = await self.rag.retrieve(scene.query_text(), scene.char_ids)
            # 3. WRITE từng frame với evidence + ctx + character locks
            for f in scene.frames:
                draft = await self.writer_tool.write(f, evid, ctx,
                            profile=self.settings.profile("writer"))
                # 4. CRITIC LOOP: tối đa N lượt rewrite tới khi đạt ngưỡng
                final = await self.critic_loop(draft, f, evid, ctx,
                            max_rounds=self.settings.critic_rounds)
                yield final
```

Khác biệt cốt lõi so với pipeline hiện tại:
- **Vision 5 ảnh/call** thay vì 1 (chất lượng continuity + tiết kiệm call).
- **RAG gọi per-scene** thay vì seed 1 lần.
- **Critic loop đa lượt** thay vì repair 1 lần.
- **Mỗi bước chọn backend riêng** qua CallProfile (vd vision=Copilot vì rẻ + đọc ảnh tốt, writer=provider API vì cần văn phong ổn định).

### 2.6 settings.json mở rộng cho per-call

```jsonc
{
  "narration_engine_v3": {
    "executor": "agent",
    "critic_rounds": 2,                    // số lượt rewrite tối đa
    "vision_images_per_call": 5,           // tận dụng Copilot multi-image
    "rag": { "enabled": true, "top_k": 6, "per_scene": true },
    "call_profiles": {
      "vision":  { "backend": "copilot",  "model": "copilot",
                   "temperature": 0.3, "max_tokens": 1500,
                   "fallback": ["provider"] },
      "summary": { "backend": "provider", "model": "gemini-3-flash",
                   "temperature": 0.2, "fallback": ["copilot"] },
      "writer":  { "backend": "provider", "model": "gpt-5.4",
                   "temperature": 0.55, "max_tokens": 600,
                   "fallback": ["copilot"] },
      "critic":  { "backend": "provider", "model": "gpt-5-mini",
                   "temperature": 0.0 },
      "repair":  { "backend": "provider", "model": "gpt-5.4",
                   "temperature": 0.5 }
    }
  }
}
```

So với schema hiện tại (`narration_pipeline.stage_pools`), điểm mới là: `backend` per-call, `temperature`/`max_tokens` per-call, `fallback` chain per-call, và `rag.per_scene`. Có thể migrate trực tiếp từ `stage_pools` cũ (giữ `model`/`provider`, thêm field mới với default).

---

## Phần 3 — Giữ / Đập / Viết mới

### GIỮ NGUYÊN (tài sản đã tôi luyện)
- `OpenAICompatibleClient` (`adapters/ai/openai_compatible_adapter.py`) — transport OpenAI/Gemini/Ollama + retry/SSE. **Không đụng.**
- `copilot_engine/` — browser client, multi-image, account rotation. Chỉ bọc thêm adapter.
- `StoryContextSQLiteAdapter` + `StoryContextService.hybrid_retrieve/retrieve_story_context` — RAG bài bản. **Giữ, chỉ wire vào agent.**
- `embedding_factory` (fastembed local + remote). **Giữ.**
- Prompt domain trong `pools/vision.py`, `pools/writer.py` (system prompt manhwa, OCR typing rules, naming rules) — đây là tài sản chất lượng, **bê sang agent gần như nguyên văn.**
- `resolvers/` (CharacterResolver, OcrRouteResolver) + `validation/anti_repeat` — tái dùng làm tool/post-proc.

### ĐẬP / THAY
- `pools/base.py` đường gọi cứng `self._client.chat_completion` → thay bằng `ChatRouter`.
- `orchestrator.py` 3-pool queue → thay bằng `NarrationAgent` loop (đơn giản hơn, dễ chèn RAG + critic loop).
- `service._create_orchestrator()` tạo 3 `_RotatingCopilotClient` → thay bằng khởi tạo `ChatRouter` + tools.
- `engine_mode` toàn cục → thay bằng `call_profiles` per-call.

### VIẾT MỚI
- `app_backend/ai/chat_port.py`, `chat_adapters.py`, `call_profile.py`, `router.py`
- `app_backend/narration/agent.py`, `tools/{vision,rag,character,writer,critic}.py`
- Migration settings `narration_pipeline` → `narration_engine_v3`.

### CÂN NHẮC (không vội)
- `narrator_agent/agent.py` cũ: dùng làm **tham chiếu thiết kế** cho agent mới rồi xóa, hoặc refactor tại chỗ thành `narration/agent.py`. Đừng giữ song song 2 bản.

---

## Phần 4 — Lộ trình triển khai (tăng dần, mỗi bước chạy được)

**Giai đoạn 0 — Móng (không đổi hành vi)**
1. Viết `ChatPort` + 2 adapter (Copilot, Provider) bọc client sẵn có. Test: cùng 1 prompt, 2 backend trả `ChatResult` cùng shape.
2. Viết `CallProfile` + `ChatRouter` với fallback. Test: ép primary lỗi → router rơi sang fallback.

**Giai đoạn 1 — Per-call config (giá trị tức thì)**
3. Mở rộng settings → `narration_engine_v3.call_profiles` + migration từ `stage_pools`.
4. Cho `pools/base.py` đọc `ChatRouter` thay vì client cứng (bước đệm: pipeline cũ vẫn chạy nhưng giờ chọn được backend per-pool). → Đã đạt "AI config từng việc gọi" mà chưa cần viết agent.

**Giai đoạn 2 — RAG per-frame (đánh thẳng vào chất lượng)**
5. Thêm `RagTool` gọi `retrieve_story_context()` per-scene, embed query bằng `embedding_factory`.
6. Chèn ctx RAG vào prompt writer. Test A/B: bật/tắt RAG trên cùng project, so chất lượng.

**Giai đoạn 3 — Vision multi-image**
7. Gom 5 frame/call ở vision tool, sửa prompt để trả mảng evidence theo frame_index. Test: 5 ảnh in 1 call khớp số evidence.

**Giai đoạn 4 — Agent loop + critic đa lượt**
8. Viết `NarrationAgent` thay orchestrator; critic loop N vòng.
9. Wire vào `StreamingPipelineService.run_batch` (giữ nguyên API job để frontend/SSE không đổi).

**Giai đoạn 5 — Dọn**
10. Gỡ orchestrator/pool cũ + `narrator_agent` mồ côi sau khi agent mới chạy ổn định.

Nguyên tắc: **không big-bang**. Mỗi giai đoạn merge được, có test, frontend không phải đổi (giữ nguyên `/pipeline/run-batch` + SSE events).

## Phần 5 — Rủi ro & quyết định cần chốt

- **SSE contract**: frontend đang nghe `streaming_pipeline.frame.completed`, `pipeline.run-batch` progress. Agent mới PHẢI phát đúng event này để UI không vỡ. (Giữ `events.py`.)
- **Copilot là browser, chậm + dễ rate-limit**: dùng cho vision (đọc ảnh) hợp lý; dùng cho writer số lượng lớn sẽ chậm. Khuyến nghị mặc định writer=provider API, vision=Copilot.
- **Idempotency**: `pipeline_version` là một phần cache key (CLAUDE.md). Khi đổi engine, cân nhắc bump version cho project mới, KHÔNG rewrite giá trị project cũ.
- **Câu hỏi chốt**: (a) Có chấp nhận bump `pipeline_version` cho engine v3? (b) Vision 5 ảnh/call — gom theo scene (số ảnh thay đổi) hay cố định 5? (c) Critic loop tối đa mấy vòng (chi phí vs chất lượng)?

---

## Phụ lục — Bản đồ file (đường dẫn thật)

| Quan tâm | File |
|---|---|
| Entry pipeline | `app_backend/streaming_pipeline/service.py` (`run_batch`) |
| Điều phối 3-pool | `app_backend/streaming_pipeline/orchestrator.py` |
| Gọi AI (seam đập) | `app_backend/streaming_pipeline/pools/base.py:111` |
| Writer chất lượng | `app_backend/streaming_pipeline/pools/writer.py` |
| Critic rule-based | `app_backend/streaming_pipeline/resolvers/critic.py` |
| Provider client (giữ) | `app_backend/adapters/ai/openai_compatible_adapter.py` |
| Copilot multi-image | `app_backend/copilot_engine/service.py` (`MAX_ATTACHMENTS=5`) |
| RAG (giữ, chưa wire) | `app_backend/core/story_context_service.py:260,338` |
| Settings per-stage | `app_backend/core/settings.py:119,484` |
| Agent tham chiếu | `app_backend/services/narrator_agent/agent.py` |
