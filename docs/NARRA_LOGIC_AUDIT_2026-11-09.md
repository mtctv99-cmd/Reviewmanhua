# Audit logic Narra — 09/11/2026

## Kết luận

Source được audit: phiên bản **2.3.44**, HEAD **6a8e103**. Đây là audit source và chạy kiểm chứng bằng provider HTTP giả lập, không phải bản sửa hay bản release.

**Chưa nên coi đầu ra Narra hiện tại là đã được kiểm duyệt đầy đủ trước TTS.** Có ba lỗi P1 đã tái hiện qua engine thật: mất thoại bắt buộc sau fallback hộp dẫn truyện; sai recent context/checkpoint khi ranh giới batch không trùng cửa sổ lưu 10 frame; và lời kể chứa số/thời gian không có evidence vẫn được nhận ở nhánh call gộp. Ngoài ra QC bị tắt trong constructor dù UI vẫn cho cấu hình QC.

Không có lỗi P0 được chứng minh trong phạm vi này. Không coi giả thuyết, code không có caller production, hay lựa chọn đã được test cố ý là lỗi chắc chắn.

## Căn cứ và giới hạn

- Knowledge graph `.ua/knowledge-graph.json` được dùng làm chỉ mục file/quan hệ. Metadata chỉ tới commit `af43c31`, ngày 01/10/2026; Git cho thấy các module Narra đã đổi lớn sau mốc đó. Mọi kết luận bên dưới dựa trên source hiện tại.
- Settings tại đường dẫn APPDATA đã được đọc chọn lọc, không xuất API key: batch thực tế **3**, `max_script_chars=180`, analyst timeout **180 giây**, hai provider bật. QC đã có hai tier được lưu nhưng không được chạy bởi engine hiện tại.
- Không gọi provider thật, không dùng ảnh/truyện thật, không render/TTS có phí, không sửa project hoặc database đang dùng của người dùng. Các probe dùng ảnh tổng hợp 16×16, HTTP localhost và SQLite trong thư mục tạm.
- Các kiểm tra mock xác minh điều phối và biến đổi dữ liệu; không chứng minh chất lượng nhận diện ảnh, bản dịch, giọng kể hoặc năng lực model thật.

## Luồng thực tế từ khởi chạy đến kết quả

| Bước | Source chính | Hành vi đã kiểm tra |
|---|---|---|
| 1. Người dùng chạy/tiếp tục | `src/pages/editor/usePipelineJobs.ts:450` | Gửi force, continue_review, start_frame_index tới `/pipeline/run-batch`; NO_TIMEOUT; nhận job và theo dõi SSE. Render toàn bộ có đường streaming riêng. |
| 2. Adapter/command/HTTP | `src/api/tauriAdapter.ts`, `src-tauri/src/http_server.rs:1788`, `src-tauri/src/lib.rs` | Có đường HTTP và Tauri. Backend tạo options rồi giao JobManager; local HTTP dùng cơ chế auth của app. |
| 3. Khóa và chọn frame | `src-tauri/src/jobs.rs:372` | Đăng ký job/cancel flag, khóa project, làm phẳng các chapter. Fill-missing bỏ frame có text. Index gốc được giữ khi có khoảng trống. |
| 4. Context cấp story | `src-tauri/src/jobs.rs:74` | Với story liên kết DB: bỏ global runtime Brain để tránh dùng nhầm bộ truyện; nạp profile, Character Bible, alias, world notes, lore và cast đã confirmed trước vị trí bắt đầu. Không có story liên kết thì dùng Brain. |
| 5. Khôi phục/run mới | `src-tauri/src/narration_v2/engine.rs:183` | Khóa story trong process và liên process; phục hồi journal prepared khớp text, fingerprint nguồn, xử lý rewind/lineage, import evidence trước điểm chạy, chọn checkpoint của project hoặc predecessor. |
| 6. Chia batch và prefetch | `engine.rs:254` | Tách ở gap index hoặc đổi chapter. Có semaphore và channel giới hạn lookahead. Story có session Vision chạy tuần tự; nhánh không có session có thể prefetch song song. |
| 7. Ảnh và prompt | `analyst.rs:327`, `ai_call.rs:116` | Resize cạnh dài tối đa 960 px, JPEG quality 75, base64. Bắt buộc số ảnh encode bằng số frame; thiếu ảnh thì lỗi, không trượt thứ tự. |
| 8. Provider/router | `router.rs`, `ai_call.rs:171` | Resolve tier/provider, bỏ model được heuristic coi text-only, budget stage/tier, cooldown, retry có feedback, recovery session/stateless. Payload nhiệt độ 0.7, JSON object, stream=false; vẫn đọc được SSE trả về. |
| 9. Call Vision gộp | `analyst.rs:230` | Trả evidence/OCR/cast/arc/memory_updates **và tts_script**. Validator kiểm JSON, số frame, numeric ID, evidence và bản dịch cho OCR bắt buộc. Không kiểm toàn bộ hợp đồng Writer đối với tts_script gộp. |
| 10. Memory và Speaker Lock | `engine.rs:815` | Scrub danh tính, preview Story Art, chuẩn hóa alias, resolve cast và người nói. Evidence được sửa sau khi script gộp đã được sinh. |
| 11. Chọn script | `engine.rs:898` | Có bất kỳ script gộp nào thì dùng map đó. Chỉ khi map rỗng mới gọi BatchNarrator riêng. Frame thiếu script trong map được cứu bằng fallback tất định từ evidence. |
| 12. Gate và hậu xử lý | `engine.rs:909`, `gate.rs` | Gate bảo toàn quote OCR bắt buộc theo thứ tự/số lần, sửa nhãn nhân vật, bỏ ngoại hình/camera/filler/SFX quote, giới hạn prose và TTS. Sau đó còn repair attribution, fallback hộp dẫn truyện, rồi prepare_for_tts. Các bước sau gate chưa có một kiểm định tổng cuối. |
| 13. Lưu từng cửa sổ | `engine.rs:729`, `engine.rs:1485` | Mỗi 10 frame: sửa rolling history, stage journal → callback lưu text/evidence và phát SSE → commit journal/checkpoint → thêm vào results. Cửa sổ dư được flush cuối run. QC code có nhưng bị tắt. |
| 14. TTS và kết thúc | `jobs.rs:1072`, `engine.rs:757` | Streaming callback chuyển scene sang TTS khi tts_ready. Cuối run còn đợi cleaner xóa quảng cáo/logo. Chỉ complete run khi engine không lỗi và không bị cancel. |

**Tên `TwoCallNarrationEngine` và mô tả hai-call trong AGENTS/comments không còn mô tả đúng đường chạy chính.** Hiện tại là một-call gộp, Writer riêng là fallback, QC không hoạt động. Đây là khác biệt kiến trúc có ảnh hưởng tới hiệu lực các validator.

## Phát hiện cần sửa

### 1. [P1] Fallback hộp dẫn truyện xóa thoại đã được gate bảo toàn

**Source:** `src-tauri/src/narration_v2/engine.rs:967–978`; helper `narrator.rs:364–379`.

Trigger: cùng frame có OCR `type=narration` và dialogue/thought. Script đã chứa dialogue đúng nhưng chưa đạt kiểm tra keyword coverage của hộp dẫn truyện. Engine gọi `author_narration_source`, helper chỉ ghép các mục narration, rồi `insert` đè nguyên script. Sau đó chỉ chuẩn hóa TTS và kiểm tra không rỗng; không chạy lại gate bảo toàn dialogue.

**Tái hiện:** narration box “Người chiến binh vượt qua thung lũng hoang vắng dưới ánh trăng lạnh lẽo.”, dialogue “Hãy cứu tôi ngay!”, script gộp có đúng câu thoại. Kết quả cuối chỉ còn hộp dẫn truyện; `AUDIT_MIXED_DIALOGUE_PRESENT=false`. Engine vẫn trả thành công.

**Hậu quả:** mất thông tin truyện bắt buộc ngay trước lưu/TTS, dù gate trước đó làm đúng. Cùng đường thay script còn có thể bỏ phần system được gate khôi phục hoặc đưa prose vượt budget trở lại.

**Sửa nhỏ nhất:** fallback phải giữ/ghép các quote bắt buộc theo evidence, rồi kiểm định toàn bộ text cuối sau tất cả phép thay thế. Không chỉ chạy gate lại rồi vô tình bỏ nội dung hộp dẫn truyện vừa khôi phục. Thêm regression test frame trộn narration + dialogue + thought/system.

### 2. [P1] Cửa sổ lưu 10 frame làm sai recent và chứa summary tương lai

**Source:** `engine.rs:729–733`, `engine.rs:1486–1503`, `engine.rs:1965–1974`; `story_memory.rs:1131–1132`.

Trigger: batch không chia hết cửa sổ 10, ví dụ **batch 3 đang lưu trong settings** hoặc mặc định 4. `process_batch` đã cập nhật state cho cả 12 frame; flush lấy 10 frame đầu nhưng `replace_tail` thay 10 phần tử **cuối** của state 12 phần tử. Journal còn lấy toàn bộ summary/recent ở state này và gắn cho last_frame=9.

**Tái hiện bằng cả batch 3 và 4, index tính từ 0:**

```text
Đúng:        [0,1,2,3,4,5,6,7,8,9,10,11]
Recent cuối: [0,1,0,1,2,3,4,5,6,7,10,11]
Checkpoint last_frame=9: summary chứa cả F10 và F11.
```

**Hậu quả:** recent lặp và mất đoạn, banned opening/nối mạch sai; resume/rewind từ checkpoint có thể nhìn lời kể của frame chưa thuộc checkpoint. Đây là lỗi context/checkpoint, không phải kết luận rằng output frame list bị đảo (12 output frame vẫn đúng thứ tự).

**Sửa nhỏ nhất:** giữ state của prefix đã commit riêng với phần pending; tạo recent và summary tại đúng frame cuối cửa sổ đang lưu. Nếu patch gắn index cho history thì thay đúng vùng frame, không dùng độ dài tail. Không chỉ đổi batch mặc định vì gap/chapter boundary vẫn làm phát sinh cửa sổ lệch.

### 3. [P1] Nhánh call gộp bỏ qua validator chống bịa của Writer

**Source:** `engine.rs:898–905`; `analyst.rs:282–313`; đối chiếu `narrator.rs:231–314`, `narrator.rs:489–525`.

Trigger: Vision trả evidence hợp lệ và tts_script không rỗng nhưng script thêm số/thời gian không có trong evidence. Script gộp đi thẳng sang gate; chỉ Writer fallback mới dùng `validate_writer_scripts` và `validate_evidence_claims`.

**Tái hiện:** evidence chỉ có một cánh cửa mở ở khu vực 0; script là “Sau 300 năm, hắn trở thành hoàng đế.”. Output engine: **“Sau ba trăm năm, hắn trở thành hoàng đế.”**, `warnings=[]`, run thành công. Số 300 không có trong evidence; validator Writer có code chặn chính loại lỗi này nhưng không được gọi ở đây.

**Hậu quả:** các bảo đảm đã có test ở Writer không tự áp dụng cho đường chạy chính. Việc OCR/evidence hợp lệ không chứng minh script gộp trung thành với evidence.

**Sửa nhỏ nhất:** dùng chung bước kiểm hợp đồng script cho cả output gộp và Writer, sau khi evidence đã được chuẩn hóa; lỗi hợp đồng phải có retry/repair/fallback phù hợp. Gate regex hiện tại không thay thế được kiểm số/thời gian/scene-break/placement. Validator này cũng chỉ là một lớp chặn hữu hạn, không chứng minh mọi claim đều đúng về ngữ nghĩa.

### 4. [P2] QC bị tắt hoàn toàn nhưng UI và settings vẫn cho cấu hình

**Source:** `engine.rs:85`, `engine.rs:583`, `engine.rs:1662`; UI `src/pages/editor/EditorUnifiedSettingsModal.tsx:63–74`, `:831`.

Constructor đặt `qc_enabled=false`; không có đường production bật lại. `without_qc` chỉ tiếp tục đặt false. Vì vậy QC review/repair không chạy, còn `tts_ready_flag(false,...)` trả true mà không cần QC.

**Cấu hình thực tế:** settings đang lưu QC tier `gemini-3.1-pro` và `gemini-3.8-flash`. Các lựa chọn đó không tạo request QC trong luồng hiện tại.

**Hậu quả:** người dùng có thể hiểu rằng đã chọn model kiểm duyệt, nhưng lời kể vẫn đi TTS chỉ qua các bước tất định. Test helper tts_ready hoặc test QcReviewer riêng không phát hiện được constructor tắt stage.

**Sửa:** xác định đúng chính sách sản phẩm rồi nối enable vào đường production; nếu chủ đích tắt QC thì UI phải nói rõ stage không hoạt động. Không nên bật lại một dòng và mặc nhiên coi an toàn: callback batch hiện có nhánh báo lỗi khi tts_ready=false, cần test cả cancel/error/partial commit khi bật QC.

### 5. [P2] Giới hạn 20 lần cleaner fallback không đếm request thất bại; cancel vẫn đợi cleaner

**Source:** `engine.rs:298–310`, `engine.rs:757–760`, `engine.rs:2498–2531`.

`fallbacks_used` chỉ tăng trong nhánh AI trả `Some(regions)`. Timeout, HTTP error, JSON hỏng trả None nên không tốn quota 20 lần. Nhiều frame unresolved và provider lỗi có thể tạo quá 20 request. Mỗi request locator có timeout 120 giây.

Cleaner là task riêng, không nhận cancel_check. Sau consumer dừng/cancel, engine vẫn await cleaner xử lý hàng đợi đã nhận.

**Hậu quả:** run/cancel có thể chờ rất lâu sau khi phần text đã kết thúc, làm người dùng tưởng Narra bị treo. Đây là kết luận từ control flow; không tạo thử hàng loạt request timeout thật trong audit.

**Sửa nhỏ nhất:** tăng bộ đếm trước mỗi request, kiểm cancel trước từng frame và khi chờ AI; giữ an toàn thao tác ghi ảnh khi hủy. Áp budget cho cả cleanup stage thay vì chỉ số kết quả thành công.

### 6. [P2] Rerun force_text xóa text/audio nhưng giữ NarrationState cũ

**Source:** `src-tauri/src/jobs.rs:961–987`, `:1047`; frontend `src/pages/editor/usePipelineJobs.ts:487–500`; type `src/pages/editor/editorTypes.ts`.

Trigger: render chạy lại từ text rồi lỗi/hủy trước khi một frame được sinh lại. Backend đã xóa narration_text/audio_path nhưng giữ `pipeline_state.narration` cũ và trạng thái review cũ. UI reset bằng spread cũng dễ giữ metadata narration vì TS type không khai báo trường đó.

**Hậu quả chắc chắn:** frame có text rỗng nhưng evidence/text/provider/model/generated_at vẫn thuộc lần sinh cũ. Metadata không còn mô tả trạng thái scene. Engine có nhận source_evidence từ trường này, nhưng việc import vào durable memory còn có điều kiện đối chiếu text; không kết luận mọi metadata cũ đều tự động trở thành canon.

**Sửa nhỏ nhất:** reset NarrationState và review metadata cùng lúc vô hiệu hóa text/audio; đồng bộ type frontend. Test force_text + provider fail/cancel trước batch đầu.

### 7. [P2] Hot reload giới hạn lời kể không đồng bộ giữa prompt Vision và gate

**Source:** `engine.rs:339–378`, `engine.rs:1589`, `engine.rs:817`; `analyst.rs:328–335`.

Producer lấy config mới để chọn provider/timeout, nhưng `live_pack → build_pack` vẫn đặt max_script_chars từ `self.cfg` lúc tạo engine. Chỉ pack ở `process_batch` và gate được đặt theo config mới; lúc đó script gộp đã được sinh bằng prompt cũ.

Trigger: thay max_script_chars khi run đang chạy. Các batch Vision được tạo sau thay đổi vẫn nhận word budget cũ, trong khi gate dùng char budget mới. Batch đã prefetch trước thay đổi là trường hợp khác, có độ trễ tự nhiên; lỗi này áp dụng cả pack được xây sau thay đổi.

**Sửa nhỏ nhất:** đặt max_script_chars từ cfg vừa resolve lên current_pack trước gọi Analyst. Batch size hiện cũng được chốt đầu run; nên ghi rõ tham số nào chỉ có hiệu lực ở lần chạy kế tiếp.

## Kiểm kê context và prompt

### Thông tin được nạp và nơi đi vào model

| Nguồn | Cách xử lý hiện tại | Điểm cần hiểu đúng |
|---|---|---|
| Story profile | summary/tone/style/narration_notes/tts_notes/forbidden_patterns từ DB | live_pack refresh nhiều trường theo batch; world_notes vẫn là snapshot caller. Forbidden patterns là hướng dẫn prompt, không phải danh sách được gate thực thi tất định. |
| Character Bible | tên, alias, vai trò, giới tính, ngoại hình, speech style, mô tả | Ngoại hình chủ yếu dùng để nhận diện; tên còn qua speaker confidence và alias. Có marker STORY ART CAST thì live_pack giữ bible snapshot của caller thay vì dựng lại hoàn toàn. |
| Alias/glossary | alias rõ ràng và glossary confirmed | Có chặn alias mơ hồ, alias nằm trong canonical name, đại từ/xưng hô tự thân; một số chuẩn hóa có áp cả trong quote. Cần phân biệt OCR gốc, bản dịch chuẩn hóa và text đọc TTS. |
| Manual story facts | StoryMemorySnapshot.render | In vào prompt với ưu tiên người dùng; không lấy narration prose tự do làm nguồn canon. |
| Learned entities/facts | replay journal + checkpoint + preview pending trước frame hiện tại | fact cần source quote/giá trị được grounding; candidate không trình bày như confirmed. Grounding là theo evidence do model đọc, không phải đối chiếu ảnh độc lập. |
| Lineage | predecessor cùng story và context trước vị trí bắt đầu | Có bảo vệ rewind/cycle và session retirement. Lỗi checkpoint #2 phá giới hạn thời gian của recent/summary dù ledger frame evidence có lọc riêng. |
| Rolling summary | giữ tối đa 5.000 ký tự trong state; Analyst lấy tail thông minh 1.500 | Đây là ghép/tỉa sự kiện, không phải một call tóm tắt LLM mới. Nội dung cũ có thể bị cắt để vừa budget. |
| Recent narration | state giữ 20 câu; Analyst thực tế lấy cố định 4 | session_window_size được Writer fallback dùng, không điều khiển recent=4 ở đường gộp chính. Không nên hiểu setting này tăng toàn bộ context Vision. |
| Vision history / previous_scene / location / emotion | state và topic retrieval được cập nhật | Analyst.build_messages không in trực tiếp mọi field này. Một phần chỉ tác động gián tiếp qua chọn topic/Story Art; việc tồn tại trong ContextPack không có nghĩa đã đi vào request. |
| Lore/world | Analyst world tối đa ~1.000 ký tự, lore ~1.500; live_pack lore cap 2.400 trước đó | Có nhiều tầng cắt; toàn bộ nội dung lưu trong DB không đồng nghĩa toàn bộ được gửi model. |
| Bible/story summary | Analyst bible smart 8.000, story summary smart 4.000 | Không có truy xuất thích nghi cho mọi field; nhân vật/fact ngoài ngân sách có thể không xuất hiện trong request. |

### Nội dung/chính sách prompt

- `analyst.rs::system_prompt` ghép SINGLE_CALL_NARRATION_RULES trước ANALYST_SYSTEM_PROMPT và ANALYST_POLICY. Call này vừa đọc ảnh vừa viết tts_script, không phải Analyst thuần evidence như tên cũ.
- Prompt quy định phân loại dialogue, inner_thought, narration, system, sound_effect, irrelevant; nhấn mạnh dịch OCR, không đoán tên/speaker, không lấy arc làm sự kiện thật, giữ quote dialogue/thought, không đọc SFX, tránh lặp tên và mẫu mở đầu.
- Prompt Writer riêng có validator cho OCR, placement, số/thời gian, scene-break, SFX, mở đầu lặp và schema scripts. Hiệu lực của chúng hiện không bao phủ đường script gộp (#3).
- Có căng thẳng giữa các quy tắc: hộp dẫn truyện phải kể đủ ý, nhưng NARRATOR_POLICY vẫn cho frame narration rút ngắn/bỏ khi hình đã nói đủ; cho mô tả nhận diện lần xuất hiện đầu trong một số đoạn trong khi Bible/gate cấm/bỏ ngoại hình. Đây là điểm cần thống nhất chính sách, chưa gán thêm bug runtime ngoài ca đã tái hiện.
- Quy tắc chống lặp mở đầu trong prompt mạnh hơn mức gate thực thi: một phần chỉ warning; khi không có Writer riêng và QC tắt thì không có bước model tự viết lại vì warning đó.
- Độ đúng bản dịch OCR không được một nguồn độc lập kiểm lại. Gate kiểm lời kể với OCR/bản dịch do chính call Vision trả; hai phần cùng sai vẫn có thể nhất quán nội bộ.

## Các bảo vệ đang có và test đã xác nhận

- Thiếu ảnh encode không bị lặng lẽ ghép nhầm ảnh/frame.
- Không có evidence hợp lệ sau retry/split thì dừng run; có partial results thay vì bịa một frame generic để đi tiếp.
- Gate có test exact OCR theo thứ tự/số lần, câu trùng từ hai speaker, inner_thought cue, quote continuation, loại SFX, technical ID, ngoại hình, budget không tính mandatory OCR.
- Speaker Lock có cast ledger, alias, confidence, loại người được gọi trong quote khỏi ứng viên speaker và repair attribution.
- Story memory có journal prepared/committed, recovery, snapshot theo project/frame, khóa người dùng, lineage và rewind invalidation.
- Router có test timeout budget, tier fallback, circuit breaker theo provider identity, session recovery và response-format/SSE handling.
- Callback lưu narration đồng thời vô hiệu hóa audio cũ; TTS phải sinh lại cho text vừa thay.

Những bảo vệ này có giá trị nhưng không loại trừ lỗi ở vị trí nối các bước, như ba probe đã chỉ ra.

## Kiểm chứng và bằng chứng lưu lại

| Kiểm tra | Kết quả |
|---|---|
| `cargo test --lib narration_v2 -- --test-threads=2` | **241 passed**, 0 failed |
| `cargo test --lib story_ -- --test-threads=2` | **48 passed**, 0 failed; filter này có một phần trùng nhóm Narra và có cả test contract story HTTP/watermark liên quan |
| `npm test` | **9 files, 53 tests passed**, 0 failed |
| Probe integration tạm | **4 diagnostic probes chạy thành công**, chứng minh các hành vi lỗi #1/#2/#3; đây không phải 4 regression test chứng nhận logic đúng |

Artifacts trong `test_output/`:

- `audit_narra_2026-11-09-narra-tests.log`
- `audit_narra_2026-11-09-memory-tests.log`
- `audit_narra_2026-11-09-frontend-tests.log`
- `audit_narra_2026-11-09-probes.log`
- `audit_narra_2026-11-09-probe-{0,1,2,3}.json` — output Unicode, evidence, warning và snapshot quan sát từ DB.
- `audit_narra_2026-11-09-probe-source.rs` — source probe để tái chạy; dùng làm integration test dưới `src-tauri/tests/` khi cần. File tạm trong tests đã được gỡ sau chạy.

Không sửa logic ứng dụng, không tăng version, không build installer hay copy release vì đây là yêu cầu review. Không thay đổi thư mục backup có sẵn.

## Thứ tự xử lý đề xuất

1. Sửa #1 và thêm kiểm định hợp đồng cuối sau mọi fallback/hậu xử lý.
2. Sửa #2 bằng state theo prefix đã commit, test cả batch 3/4, gap và chapter boundary.
3. Sửa #3 bằng validator chung cho script gộp và Writer.
4. Làm rõ/bật đúng QC (#4), rồi kiểm cancel/error/tts_ready từ UI đến persistence.
5. Hoàn thiện cleanup cancellation/budget, reset metadata và config reload (#5–#7).
6. Sau các bản sửa: chạy bộ test hiện có + regression mới, rồi mới benchmark bằng truyện thật để đánh giá OCR/bản dịch/speaker/giọng kể trên ảnh. Không dùng số test pass thay cho đánh giá nội dung.

**Chưa kiểm tra:** live provider, GUI click-through trên app đang chạy, OCR ảnh thật, TTS/audio/video, chất lượng kể xuyên một chương dài và installer. Audit source bao phủ các bước liệt kê; không khẳng định đã thực thi mọi nhánh hay có thể chứng minh không còn lỗi.
