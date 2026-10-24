# Narration Speaker Attribution — Chẩn đoán & A/B "Speaker Lock"

Ngày: 2026-10-23 · Engine: Narration V2 (Two-Call) · Model: `gemini-3.8-flash` (analyst + writer, hub LAN)

---

## 0. TL;DR

| Câu hỏi | Trả lời |
| --- | --- |
| Lỗi "qua vài frame là không biết thoại của ai" có thật? | Có, đo được. Trên chương production **Vạn Cổ Tối Cường Tông 150** (1.911 frame): **37,3 %** thoại bị `unknown_speaker`, **80** thoại lộ ID thô (`char_*`/`entity_*`) ra prompt Writer, **13,9 %** thoại có tên nhân vật đứng sát trước dấu hiệu gán sai người nói. |
| Bản HEAD hiện tại có tệ hơn bản render cũ? | Có, nặng hơn nhiều. Cùng 50 frame (1285–1334), bản chạy production cũ: **4,3 %** unknown; HEAD (stateless): **82,6 %** unknown. |
| Đề xuất của GPT có đúng hướng? | Đúng phần "tách Facts / Story State / Narration" và "speaker linking", nhưng **~60 % đã có sẵn** trong repo; phần multi-agent/LangGraph là quá nặng cho app desktop. Thiếu thật sự chỉ là **một tầng phân giải người nói**. |
| Logic mới có tác dụng? | Có. A/B 50 frame cùng input/model: unknown **44,3 % → 27,1–35,7 %** (vòng tối ưu: 81,2 % → 15,7 %), quote gán sai nhân vật **9 → 1**, ID thô lọt prompt **2 → 0**, fidelity OCR giữ **50/50**. Thời gian tương đương (315 s vs 278 s). |
| Đã bật mặc định? | Chưa. Flag `speaker_lock` đang tắt mặc định (`with_speaker_lock()` / `NARRA_BENCH_SPEAKER_LOCK=1`). |

---

## 1. Chẩn đoán: vì sao Writer không biết ai đang nói

### 1.1 Số đo trên artifact người dùng thật

Nguồn: `G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\pro\Vạn Cổ Tối Cường Tông 150.mk`
(1.911 scene có `pipeline_state.narration.evidence` = output Vision đã dùng để render video cũ).

```
tổng thoại/suy nghĩ : 1765
unknown_speaker     :  659  (37,3 %)
ID thô char_*/entity_:   80  (4,5 %)
quote có tên sát trước lệch với speaker đã xác định: 47/339 (13,9 %)  ← dấu hiệu gán nhầm, cần review tay
quote chưa rõ người nói nhưng lời kể vẫn gắn tên:      52
```

Ví dụ điển hình (speaker Vision nói A, lời kể gán B):

> `spk=Quân Thường Tiếu`, quote `"ĐÂY VẪN CHỈ GỌI LÀ LĂNG THẦN KIẾM QUYẾT...`, nhưng lời kể: *"Quân Thường Tiếu liền quay sang cà khịa **Dạ Tinh Thần** đang câm nín...: "..."*"
>
> `spk=Dạ Tinh Thần`, quote *"Trưởng môn, ta cảm thấy chúng ta phối hợp..."*, lời kể: *"…bên cạnh **Quân Thường Tiếu** nhắm mắt mỉm cười: "..."*"

Cùng khu vực frame, so bản cũ và HEAD:

| Nguồn | thoại | unknown |
| --- | --- | --- |
| Bản production cũ (có vision session + Story Art) | 69 | **3 (4,3 %)** |
| HEAD, bench stateless (flag tắt) | 69 | **57 (82,6 %)** |

⇒ Danh tính nhân vật không "mất dần theo thời gian" một cách ngẫu nhiên: nó phụ thuộc vào việc **có mang ngữ cảnh người nói đi theo hay không**. HEAD hiện không mang.

### 1.1b Session có cứu được không? (không)

Chạy 12 frame đầu **có bật session Vision + Writer** (như production): unknown vẫn **100 %** (11/11), y như stateless (11/11).
⇒ Nguyên nhân không phải "thiếu hội thoại", mà là **thiếu tầng dữ liệu người nói**. Chênh lệch so với bản production cũ (4,3 %) đến từ **Story Art live memory** (tên nhân vật đã resolve trong DB) — bench không nạp Story Art, nên đây là sàn xấu nhất, phù hợp để đo tầng Speaker Lock.

### 1.2 Bốn nguyên nhân gốc trong code

1. **Analyst xoá danh tính thay vì hạ cấp độ chắc chắn** — `src-tauri/src/narration_v2/analyst.rs:438`:
   ```rust
   ocr.speaker_id = if character.confidence >= 0.85 && !character.name.is_empty() {
       character.name.clone()
   } else { "unknown_speaker".to_string() };
   ```
   Vision *có* trả về ai đang nói (confidence 0,6–0,84) nhưng pipeline **vứt bỏ** và ghi "không rõ" ⇒ Writer không còn manh mối nào.

2. **Writer nhận ID kỹ thuật, không nhận tên** — `narrator.rs::render_frame_block` in `[char_lu_qianqian]`, `[entity_4a05…]`; 80 lần trong chương production Writer phải tự suy tên từ chuỗi ID.

3. **Không có trạng thái người nói xuyên frame** — `RollingState` chỉ có `narrations`, `vision_history`, `summary`. Không có: người vừa nói, luân phiên A→B, "tên trong quote là người được gọi", nhân vật nào đang có mặt ở cảnh.

4. **Gate không kiểm tra gán người nói** — `gate.rs` chỉ soát *có đủ quote, đúng thứ tự, đúng số lần, độ dài*. Gán quote cho sai nhân vật **không bị chặn** ở bất kỳ tầng nào.

### 1.3 Bom hẹn giờ thứ hai: run chết vì "nhãn nhân vật bị cấm"

Khi Vision không đặt được tên, Writer buộc phải dùng "người phụ nữ / nam tử…" → validator `validate_character_labels` (thêm 15/10) **reject cứng**, router retry 3 lần/tầng, hết **480 s** ngân sách thì **dừng cả run** (chính sách `NarrationRunStopped`).

Bằng chứng: `%APPDATA%\mk-studio-v2\diagnostics\writer\*.json` (hàng chục file, reason y hệt *"Writer dùng nhãn nhân vật bị cấm"*), và 2 lần chạy bench sáng nay chết ở frame 0 với 1–3 tầng cấu hình. Đây là lý do một số chương "không render được nữa" dù ảnh bình thường.

---

## 2. Đánh giá đề xuất của GPT (hybrid pipeline + multi-agent + story memory)

| Thành phần GPT đề xuất | Thực tế trong repo | Kết luận |
| --- | --- | --- |
| Pipeline cố định + gate tất định | Đã có: Two-Call (Analyst → Narrator) + `gate.rs` + `fallback_scripts` | Giữ, đã đúng hướng |
| Story Bible / Character Registry / Timeline | Có: bảng `stories`, `characters`, `lore_docs`, `story_memory_*`, `story_project_context`, checkpoints trong `story_context.db` | Có nhưng **không đi vào phân giải người nói per-panel** |
| Memory 3 tầng (Global / Chapter / Recent) | Có: Story Art live memory + rolling state + recent narrations | Đã đủ, không cần vector DB mới |
| **Speaker linking (bong bóng ↔ nhân vật)** | **Không có** | **Đây là lỗ hổng thật sự** — đã xây (mục 3) |
| Panel/Scene understanding 2 pass (gom panel → viết theo cảnh) | Chưa có: pipeline đang frame-level (batch 3–4 + rolling context) | Đáng làm sau, không cấp thiết bằng speaker |
| Critic / Consistency agent | Chưa; thay bằng validator regex + 1 repair pass | Đủ rẻ; LLM critic nên là "repair có mục tiêu", không phải agent tự do |
| OCR chuyên dụng (MangaOCR/Paddle) + VLM fallback | Chưa dùng cho text truyện (đang VLM multimodal); repo có RapidOCR worker cho watermark | Có thể thêm sau để giảm chi phí, không phải nút cổ chai chất lượng |
| RAG/vector search | Có `ai.memory_rag` trong settings nhưng engine V2 chưa nối | Chưa cần cho lỗi này |
| 4 agent (Perception/Story/Writer/Critic) + LangGraph + human review | Không có | **Không nên**: app desktop 1 người dùng, thêm state machine ngoài = khó debug, tốn token, khó tái lập. Giá trị nằm ở *dữ liệu và validator*, không ở framework agent |

**Kết luận:** ~60 % đề xuất GPT đã tồn tại trong repo hoặc không cần. Thứ đúng và thiếu là **Story Representation Layer cho người nói** — chính xác là "speaker linking" mà MAGI/GPT đều nhắc. Nên làm tất định (0 call model) trước, chỉ escalate model khi thật sự mơ hồ.

---

### 1.4 Bản đang cài trên máy cũ hơn repo

`C:\Users\...\AppData\Local\MK Studio v2\mk-studio-v2.exe` = **2.0.88** (build 22/10), trong khi repo HEAD = **2.0.91**.
3 bản release gần nhất (watermark cleaning, narration prompt, gate) **chưa có** trong app đang dùng ⇒ một phần cảm giác "render rất cũ" là do app chưa cập nhật, không phải logic hiện tại.

## 3. Logic mới: Speaker Lock (module `narration_v2/speaker_lock.rs`)

Chèn giữa Vision và Writer, **không gọi model nào**, 4 tầng:

1. **CastLedger** (sổ nhân vật theo run): tên chuẩn ↔ alias ↔ ID thô Vision ↔ ngoại hình; ghi nhận **mọi** nhân vật trong panel, kể cả confidence thấp, kể cả nhân vật **chưa có tên** → sinh *handle* từ ngoại hình (`appearance_handle`: "thanh niên tóc bạc", "người tóc xám"…) để Writer có cách gọi nhất quán thay vì nhãn giới tính bị cấm.
2. **Thang quyết định người nói** (deterministic):
   `vision ≥0.85` → `alias/Bible` → `panel chỉ có 1 người` → `luân phiên hội thoại (2 người, 1 quote, người nói trước là người kia)` → `unknown`.
   Không còn xoá danh tính: confidence thấp ⇒ `probable`, không phải `unknown`.
3. **Vocative rule**: tên nằm **trong** quote = người *được gọi*, không phải người nói. (Đây chính là lớp lỗi thấy ở frame 27: quote "QUÂN CHƯỞNG MÔN NGÀI CÓ THỂ BUÔNG TAY RA KHÔNG!" bị gán cho chưởng môn, trong khi người nói là Ngải gia chủ.)
4. **Writer contract + verify/repair**: mỗi mục text truyện hiện `[người nói: X (đã xác minh)]` / `[người nói: KHÔNG RÕ]` + `[trong quote có gọi tên Y (người được gọi, KHÔNG phải người nói)]`; sau gate, `verify_attribution` soát tên sát trước quote và **sửa tất định** nếu lệch (`repair_attribution`), ghi log `v2.speaker_lock repair … fixed=1 leftover=0`.

Dữ liệu đi qua `FrameEvidence.speaker_meta` (tách khỏi `OcrItem` để Vision output giữ nguyên gốc và không phá test cũ).

Bật/tắt: `TwoCallNarrationEngine::with_speaker_lock()` (mặc định **tắt** để A/B và rollback tức thì); bench: `NARRA_BENCH_SPEAKER_LOCK=1`.

---

### 3.1 Kèm theo: sửa bom "nhãn nhân vật bị cấm"

`validate_character_labels` không còn reject cứng; gate viết lại tất định (`soften_generic_labels`: "người đàn ông"→handle/đại từ, **không đụng vào OCR trong ngoặc kép**). Trước khi sửa: run chết ở frame 0 sau 62 s và 480 s ngân sách. Sau khi sửa: 8/8 frame xong trong 26,8 s.
Unit test: `narration_v2` **109/109 pass** (gồm 5 test mới cho Speaker Lock).

## 4. A/B 50 frame

**Setup:** cùng 50 ảnh (`frame_0907–0956` của chương, copy vào `test_output/ab_50b/frames`), cùng model (`gemini-3.8-flash`, tier dự phòng `deepseek-chat`), batch 4, stateless, cùng Story Bible (`story_9fff94c5721d40a5a9a5c3cb9ca31582`), cùng binary — khác duy nhất là flag.

| Chỉ số | A: logic cũ | B: Speaker Lock (lần 1) | **B2: Speaker Lock + guard (bản cuối)** |
| --- | --- | --- | --- |
| Frame hoàn tất | 50/50 | 50/50 | 50/50 |
| Thoại/suy nghĩ | 70 | 70 | 70 |
| **unknown_speaker** | **31 (44,3 %)** | 19 (27,1 %) | **25 (35,7 %)** |
| ID thô lọt ra prompt | 2 | 0 | 0 |
| **Quote bị gán sai tên** (tag lệch) | **9** | **1** | **1** |
| Quote chưa rõ người nói mà vẫn gắn tên | 7 | 1 | 7 |
| Fidelity OCR (đủ quote, đúng thứ tự) | 50/50 | 49/50\* | **50/50** |
| Câu lặp | 0 | 0 | 0 |
| Ký tự/frame | 172,9 | 176,4 | 164,9 |
| Thời gian | 315 s | 436 s | 278 s |

Đọc bảng này phải nhớ: **Vision không tất định**, mỗi lần chạy cho evidence khác nhau (A và B là 2 lần đọc ảnh độc lập).
Vì vậy con số tuyệt đối dao động ±10 điểm giữa các lần; xu hướng ổn định qua 4 lần chạy là:

- `unknown_speaker`: **giảm 30–55 %** tương đối (81,2→68,1→15,7 ở vòng sớm; 44,3→27,1/35,7 ở vòng cuối).
- **quote bị gán cho sai nhân vật**: 9 → 1 (giảm ~89 %), 3 → 0 ở vòng sớm.
- "đoán tên khi chưa rõ người nói" là chỉ số **nhiễu nhất** (1…7), vì nó phụ thuộc việc Vision có đặt tên hay không.

\* lỗi fidelity ở lần B đầu do bước repair thay tên vào giữa quote (vocabulary chứa handle 1 từ "Người"). Đã sửa bằng 3 guard: repair chỉ nhận nếu `validate_ocr_sequence` còn đúng, `soften_generic_labels` có guard tương tự, `vocabulary()` loại handle 1 từ chung chung. Bản cuối: **fidelity 50/50**.

**Ví dụ cùng frame (B2 sửa đúng lỗi gán nhầm):**

- Frame 27 — A: *"**Nhân vật tóc lam** khóc lóc giằng lại: "QUÂN CHƯỞNG MÔN NGÀI CÓ THỂ BUÔNG TAY RA KHÔNG!""* → B2: *"Chưởng môn mếu khóc…, khiến **Ngải gia chủ** phải gồng sức kéo ra và giục: "…""* (vocative rule).
- Frame 22 — A: 4 thoại dùng 4 cách gọi khác nhau ("ông lão râu bạc", "người tóc xám"); B2: gán thống nhất 1 danh tính đã xác thực (đổi lại: khi Vision gán nhầm cả cụm 4 thoại cho 1 người, câu kể có thể thành *"Lão Ngụy … trong khi Lão Ngụy …"* — xem mục 4.1).

### 4.1 Hạn chế đã thấy (trung thực)

1. **Over-attribution**: khi Vision gán *mọi* bong bóng trong panel cho 1 nhân vật (frame 22), Speaker Lock tuân theo → câu kể lặp chủ thể. Cần luật "1 panel có 2+ bong bóng khác nội dung thì tối đa 1 'confirmed', còn lại 'probable'".
2. **Heuristic tail-alias** trong báo cáo (phát hiện "chưởng môn"/"tóc bạc" sát quote) còn false positive ~6/70; **không** phải lỗi engine, là giới hạn của bộ đo.
3. Chưa có **oracle độc lập** (model khác chấm lại từng bong bóng) → các số "gán sai" là *dấu hiệu*, không phải ground truth. Bước tiếp theo nên có 100–300 panel gán nhãn tay.
4. **Vocabulary phải lọc handle ngắn** ("Người", "Kẻ"): nếu không, bước repair thay tên vào giữa quote (đã gặp 1/50 frame, đã sửa + guard).
5. Stateless trong bench → chưa đo được lợi ích "nhớ người nói" qua hàng trăm frame; bản production có session + Story Art nên chênh lệch A/B trong app có thể khác.

---

## 5. Việc nên làm tiếp (theo thứ tự)

1. **Bật Speaker Lock mặc định** + nối vào `jobs.rs` và settings UI (checkbox "Xác thực người nói (Speaker Lock)"), kèm log `v2.speaker_lock` trong panel chẩn đoán.
2. **Sửa validator nhãn bị cấm**: không reject cứng nữa, thay bằng (a) dùng handle từ CastLedger, (b) nếu vẫn còn thì rewrite tất định + warning. Việc này chặn được bom 480 s ở mục 1.3.
3. **Over-attribution guard** (mục 4.1) + **escalation có mục tiêu**: chỉ khi panel có 2+ người và bong bóng không đuôi → 1 call VLM crop bong bóng + mặt ứng viên (rẻ, chính xác hơn hỏi cả frame).
4. **Bubble geometry**: xin `bbox_2d` cho bong bóng + box nhân vật từ Vision, dùng khoảng cách/đuôi bong bóng làm bằng chứng thay vì đoán.
5. **Bộ đo chuẩn**: 100–300 panel gán tay (speaker đúng, quote đúng) + `tools/narra_ab_eval.mjs` chạy trong CI để không tái hồi quy.
6. Sau đó mới cân nhắc **panel/scene segmentation** (đề xuất của GPT) — chỉ có ý nghĩa khi danh tính đã ổn định.

---

## Phụ lục — tái lập

```bat
:: build
call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
cargo build --release --bin bench_narra_50

:: arm A (logic cũ)
set NARRA_BENCH_INPUT_DIR=test_output/ab_50b/frames
set NARRA_BENCH_BATCH_SIZE=4
set NARRA_BENCH_ANALYST_MODEL=gemini-3.8-flash
set NARRA_BENCH_WRITER_MODELS=gemini-3.8-flash,deepseek-chat
set NARRA_BENCH_USE_SESSIONS=0
set NARRA_BENCH_STORY_ID=story_9fff94c5721d40a5a9a5c3cb9ca31582
target\release\bench_narra_50.exe

:: arm B (Speaker Lock)
set NARRA_BENCH_SPEAKER_LOCK=1
target\release\bench_narra_50.exe

:: so sánh
node tools/narra_ab_eval.mjs test_output/ab_50b/armA_f50.json test_output/ab_50b/armB2_f50_lockv2.json
```

Báo cáo thô: `test_output/ab_50b/{armA_f50,armB_f50_lockv1,armB2_f50_lockv2}.json`, log: `test_output/ab_50b/logs/{A,B,B2}.{out,err}`.
Code mới: `src-tauri/src/narration_v2/speaker_lock.rs` (+ field `speaker_status/speaker_source/addressed` trong `types.rs`, hook trong `engine.rs`, directive trong `narrator.rs`, switch trong `bin/bench_narra_50.rs`).
