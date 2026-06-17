# Story Brain — Bộ Não Dài Hạn Cho Narration

Tài liệu thiết kế cho hệ thống bộ nhớ dùng cho NarrationAgent.
Trạng thái: **DRAFT** (2026-05-31). Replace mọi dấu vết "story bible" cũ.

> **Lưu ý (2026-06-17):** Đây là tài liệu lịch sử. Kiến trúc pipeline đã
> chuyển sang 3 trạm streaming (VisionAnalyzer → ContextBuilder → Scriptwriter)
> với `ChapterContext` 3-tier memory. Mẫu tiêu thụ ContextPack bằng
> ScenePlanner/WriterTool/CriticTool trong tài liệu này không còn phản ánh
> code hiện tại. Xem `docs/current-logic-build.md` để biết kiến trúc mới.

---

## 1. Tại Sao

Audit ngày 2026-05-31 phát hiện toàn bộ hạ tầng bộ nhớ (RAG, character
registry, story profile) đang **bị bypass** vì:

- File `.mk` không bind story → `story_id` rỗng.
- `RagTool.retrieve` skip ngay khi `story_id` rỗng.
- `story_profile` (tone, style_guide) load được nhưng KHÔNG inject vào
  Writer prompt.
- `characters` table chỉ chứa data rác từ auto-detect cũ.
- `lore_docs`, `chapters.rolling_summary` rỗng — chưa ai populate.

Hệ quả: chất lượng narration phụ thuộc 100% vào (Vision + few-shot +
3 frame trước trong cùng run). Sang chap mới = quên hết.

## 2. Mục Tiêu

- Mỗi LLM call (Vision / Writer / Critic / ScenePlanner) nhận đúng
  context cần thiết, không thừa không thiếu.
- User có thể edit context bằng file markdown trực tiếp.
- Auto-populate từ vision evidence (WikiBuilder) sau mỗi chap.
- Một story dùng được cho nhiều project (mỗi chap = 1 project).
- Reset/test không đụng DB user.

## 3. Naming Convention

Loại bỏ hoàn toàn từ "bible" / "review_agent" / "knowledge_*" cũ.
Naming mới đồng nhất theo "brain":

| Cũ (đã xóa)              | Mới                          |
|--------------------------|------------------------------|
| StoryBibleService        | StoryBrainStore              |
| story_bible_service.py   | app_backend/story_brain/store.py |
| story_bible_entries (DB) | brain_entries (nếu cần)     |
| ReviewAgent              | WikiBuilder                  |
| review_scenes / review_* | (đã drop)                    |
| ContextBundle            | ContextPack                  |
| StoryContextSeed         | BrainSeed                    |

## 4. Kiến Trúc 4 Lớp

```
┌─ L1: WORKING MEMORY (luôn inject vào MỌI LLM call) ─┐
│ story_brain.md  ≤ 1500 token                         │
│ - tone, vibe, forbidden, xưng hô, glossary, style    │
│ - User edit trực tiếp                                │
└──────────────────────────────────────────────────────┘
                  ↓
┌─ L2: CHARACTER CARDS (inject các char active) ──────┐
│ characters.md  ~150 token / char                     │
│ - canonical_name, aliases, ngoại hình, speech, role  │
│ - Auto-built bởi WikiBuilder, user xác nhận          │
└──────────────────────────────────────────────────────┘
                  ↓
┌─ L3: CHAPTER ARC MEMORY (temporal/episodic) ────────┐
│ chapters/<n>.md  ~500 token / chap                   │
│ - beats: hook → setup → twist → climax → aftermath   │
│ - frame_range, key_dialogues, emotional_arc          │
│ - Auto-built sau mỗi run, append-only                │
└──────────────────────────────────────────────────────┘
                  ↓
┌─ L4: SEMANTIC RAG (on-demand, hybrid) ──────────────┐
│ memory_docs + vector_chunks (đã có)                  │
│ - Query by visual_event + char_ids                   │
│ - Top-k 6 (deep 10 cho reveal/character_intro)       │
└──────────────────────────────────────────────────────┘
```

### Luồng Đọc

```
NarrationAgent.run()
  → BrainLoader(story_id) đọc L1..L4 từ FS + DB
  → ContextPack
       ├─ working_memory   (L1, ~1500 tok)
       ├─ active_characters[] (L2, top 5)
       ├─ chapter_summaries[] (L3, last 3 chaps)
       └─ rag_block        (L4, ~1200 tok)

ScenePlanner   nhận: working_memory + chapter_summaries
VisionTool     nhận: working_memory + active_characters
Writer         nhận: working_memory + active_characters + chapter_summaries + rag_block
Critic         nhận: working_memory + active_characters + rag_block
```

### Luồng Ghi (WikiBuilder)

Sau khi `agent.run()` hoàn tất 1 chap (1 project = 1 chap):

```
WikiBuilder.consolidate(story_id, chapter_index, frame_results)
  ├─ Update L2 characters từ vision evidence:
  │    - new chars phát hiện → upsert vào DB + characters.md
  │    - status_notes update theo chap
  ├─ Append L3 chapters/<n>.md:
  │    - LLM extract beats từ frame_results
  ├─ Index L4 RAG:
  │    - frame_results → memory_docs (story_fact)
  │    - embed vào vector_chunks
  └─ Optionally suggest L1 updates (user duyệt)
```

## 5. File Layout

```
<story_root>/                            (~/.mk-studio/story-brain/<story_id>/)
├── story_brain.md                       L1 — user editable
├── characters/
│   ├── <char_id>.md                     L2 — 1 file/char, mirror DB
│   └── _index.md                        list of all chars
└── chapters/
    ├── chap_001.md                      L3
    ├── chap_002.md
    └── ...
```

DB tiếp tục giữ nguyên schema 8 bảng:
`stories, project_bindings, chapters, frames, memory_docs,
vector_chunks, characters, lore_docs`.

Files .md là **mirror** của DB cho user edit; sync 2 chiều khi user lưu.
DB là source of truth cho RAG; .md là source of truth cho user view.

## 6. Module Mới (app_backend/story_brain/)

```
app_backend/story_brain/
├── __init__.py
├── models.py             dataclasses: WorkingMemory, CharacterCard,
│                          ChapterArc, ContextPack
├── store.py              StoryBrainStore — facade trên StoryContextService
│                          + filesystem mirror
├── loader.py             BrainLoader — assembled ContextPack từ store
├── packer.py             ContextPacker — render từng lớp thành prompt block
├── builder.py            WikiBuilder — consolidate sau run (LLM extract)
├── md_io.py              parse/serialize markdown ↔ dataclass
└── tests/                unit tests
```

`app_backend/narration/story_context_bridge.py` sẽ được REPLACE bởi
`story_brain.loader.BrainLoader`. Engine_builder gọi loader thay bridge.

## 7. ContextPack Spec

```python
@dataclass
class ContextPack:
    story_id: str
    working_memory: WorkingMemory     # L1
    active_characters: list[CharacterCard]  # L2 (filtered)
    chapter_summaries: list[ChapterArc]     # L3 (last 3)
    rag_block: str                          # L4 (rendered)

    def for_writer(self) -> str: ...
    def for_vision(self) -> str: ...
    def for_critic(self) -> str: ...
    def for_scene_planner(self) -> str: ...
```

Mỗi tool gọi `pack.for_<role>()` để lấy đúng phần context của nó.

## 8. Migration Plan

| Bước | Thay đổi | Tương thích ngược |
|------|----------|-------------------|
| 1 | Tạo `story_brain/` package + dataclasses | Không phá gì |
| 2 | Tạo `BrainLoader` đọc DB hiện tại | story_id rỗng → trả empty pack |
| 3 | Inject pack vào WriterTool prompt | Default pack rỗng = behavior cũ |
| 4 | Thêm bind UX (route + frontend) | Project cũ không bind = hoạt động cũ |
| 5 | WikiBuilder auto-consolidate sau run | Optional flag |
| 6 | UI tab "Story Brain" để user edit md | Read-only cho phase đầu |
| 7 | Deprecate `story_context_bridge` | Giữ shim 1 release |

## 9. Test Strategy

- Unit: `tests/story_brain/test_models.py`, `test_packer.py`,
  `test_md_io.py`.
- Integration: `tests/test_narration_brain_integration.py` — agent
  chạy với pack rỗng (regression) và pack đầy đủ (new path).
- Smoke E2E: `scripts/bench_brain_pack.py` chạy 5 frame thật.

## 10. Decision Log

- **Markdown vs JSON cho file user edit**: chọn markdown (NovelCrafter
  style), dễ đọc, dễ diff, hỗ trợ free-form note.
- **DB vs file là source of truth**: DB cho RAG (cần index), file cho
  user view. Sync 2 chiều khi save.
- **Bỏ "bible" naming**: confusing với religious context; "brain" trực
  quan hơn cho dev và user.
- **WikiBuilder không phải agent loop**: đơn giản 1 LLM call sau run,
  không tool-calling, để rẻ và predictable.
- **ContextPack immutable**: tránh side-effect, dễ test và cache.
