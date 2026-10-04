# Audit Story Art và vòng cập nhật Narra — 2026-10-04

## Phạm vi và kết luận

Đối chiếu mã nguồn tại `6daf777` trên checkout chính, nhánh `main` theo dõi `origin/v2`. Knowledge graph ở `.ua` thuộc commit `af43c31`, đã cũ; chỉ dùng để định vị, kết luận dựa trên source hiện tại. Đây là audit và kế hoạch, chưa sửa app, chưa chạy thêm benchmark hoặc xác nhận GUI bản cài.

Yêu cầu sản phẩm: Story Art là bộ nhớ truyện sống. Project/chapter là một đoạn thuộc truyện; Vision và Writer đọc bộ nhớ đúng thời điểm, tạo kết quả, đề xuất cập nhật có bằng chứng, ghi cập nhật theo thứ tự, rồi batch/chapter tiếp theo sử dụng bộ nhớ mới. Session AI là một thành phần của Story Art, không thay thế bộ nhớ được lưu trong app.

Hiện tại đã có hồ sơ thủ công, Bible/lore, registry session, rolling history và checkpoint. Vòng tự cập nhật tri thức dài hạn còn thiếu. Không có cơ sở đo chính xác tỷ lệ “20%”, nhưng nhận xét của người dùng về thiếu bộ mạch truyện sống phù hợp với source.

## 1. Luồng đang chạy

1. StartScreen tải danh sách story. Tạo story mới chỉ INSERT tên, ID, timestamp; nội dung còn rỗng. Tạo project gắn `story_id`/`story_arc_name`, không dựng bộ nhớ truyện, không chọn chương tiền nhiệm ngay tại bước này.
2. StoryMemoryModal sửa profile, nhân vật, lore và một bảng memories riêng. Các lớp này chưa được hợp nhất thành một nguồn bộ nhớ truyện.
3. jobs::build_prompt_ctx đọc profile/Bible/lore một lần trước run. Với project có story_id + DB, bỏ runtime StoryBrain toàn cục để tránh lẫn truyện.
4. Engine khóa story, kiểm tra fingerprint/rewind, đọc checkpoint của project hoặc predecessor đã chọn. Seed recent từ text đã có được ưu tiên; chỉ khi seed rỗng mới lấy recent của checkpoint.
5. Vision nhận ảnh + context pack: tóm tắt cố định, Bible, lore, rolling tail, recent, visual history. Vision trả facts từng frame và ArcPlan của batch.
6. Writer nhận facts, ArcPlan, context cố định, rolling tail và recent; trả scripts. Gate giữ text bắt buộc, kiểm tra một số lỗi cơ học.
7. Engine thêm script và đoạn visual ngắn vào rolling state. Callback lưu text/evidence/provider/model vào .mk. Sau đó DB lưu summary/recent/last_frame và checkpoint.
8. Batch tiếp theo dùng rolling state mới; Bible, aliases, lore, tone vẫn là snapshot đầu run. Khi run hoàn tất chỉ đánh dấu completed; chưa có chốt tri thức/chapter recap thực sự.

## 2. Bằng chứng và thiếu sót

### F01 — P0: Chưa có cập nhật tri thức Story Art từ Narra

- `narration_v2/types.rs:225`: AnalystOutput chỉ có frames và arc.
- `narration_v2/narrator.rs:34,297`: output/parse Writer chỉ thu scripts; không có memory delta được xử lý.
- `narration_v2/engine.rs:533,379`: tự cập nhật rolling state và save_project_context; không gọi tạo/cập nhật nhân vật, quan hệ, lore hay thuật ngữ.
- `story_db.rs:286`: persisted checkpoint chỉ chứa summary/recent/last_frame/fingerprint.

Hệ quả: nhân vật mới nhận ra ở batch A không được đưa vào Bible cho batch B. Tri thức mới của truyện không được chuẩn hóa và tích lũy.

### F02 — P0: Bộ nhớ thủ công chưa vào prompt, scope và API lệch nhau

- `StoryMemoryModal.tsx:472`: add gửi memory_text; adapter và HTTP nhận content.
- `StoryMemoryModal.tsx:499,524`: delete/update gửi memory_id/new_text với DELETE/PATCH; backend đăng ký POST và đọc id/content.
- `story_db.rs:47,424,465`: memories không có story_id/project_id; list và clear là toàn bảng.
- `jobs.rs:75`: context builder không đọc list_memories; cả Analyst/Narrator không có kênh manual facts từ bảng này.

Hệ quả: add có thể báo thành công nhưng ghi content rỗng; edit/delete sai contract; UI chọn project không làm backend scope theo project. “Xóa context project” hiện có thể xóa cả bảng memories chung. Những fact người dùng nhập tại đây không tác động Narra qua context builder hiện tại.

### F03 — P0: Bible và lore bị đóng băng đầu run

- `jobs.rs:363,947`: build_prompt_ctx gọi trước engine.run.
- `engine.rs:550`: build_pack clone Bible/aliases/lore từ ctx cố định.

Hệ quả: sửa hồ sơ khi Narra chạy không vào các batch tiếp theo. Thêm bước ghi DB đơn thuần vẫn chưa giải quyết vòng học; phải xây snapshot có revision cho từng batch.

### F04 — P1: “Summary” hiện là cửa sổ transcript, chưa là bộ mạch truyện

- `engine.rs:21,22,634`: budget 5000 ký tự, recent 20; event là F + snippet visual 50 ký tự + toàn script.
- `context_pack.rs:179`: quá budget thì bỏ dòng cũ; không tổng hợp ý nghĩa.
- Analyst chỉ đọc tail 1200; Writer tail 2000 (`analyst.rs:207`, `narrator.rs:145`).

Hệ quả: quan hệ, mục tiêu, lời hứa, vật phẩm hay nguyên nhân ở xa rơi khỏi context. Sai sót trong lời kể có thể quay lại prompt như sự kiện đã xác nhận.

### F05 — P1: Chưa có entity ID bền vững và cơ chế xác nhận nhân vật

FrameCharacter có ID do Vision cung cấp, name/confidence/appearance; không có resolver xuyên batch nối với DB character ID, unknown entity registry, lịch sử observation hay trạng thái confirmed/candidate/conflicted. Bible có ID trong DB nhưng bản render prompt chỉ đưa tên/alias/role/ngoại hình. Confidence tự model báo không tự chứng minh danh tính.

Hệ quả: cùng người có thể đổi ID/cách gọi; người tóc đen bị lẫn main; tên OCR có thể được gắn sai người. Giảm confidence chỉ giúp giấu tên đoán, chưa làm người đó được nhận diện tốt hơn ở batch sau.

### F06 — P1: Thiếu state của cảnh, quan hệ, người nói và thuật ngữ

Facts có location/emotion/transition/characters, nhưng không lưu có cấu trúc ai đang ở đâu, ai nói với ai, hành động chưa kết thúc, mục tiêu, quan hệ, vật phẩm/kỹ năng, cách dịch chuẩn và thread chưa giải quyết. Các dữ kiện này chủ yếu nằm trong prose có thể bị cắt.

Hệ quả: nối câu mang tính văn phong nhưng thiếu quan hệ nhân quả và chủ thể. Tên kỹ năng có thể đổi giữa model/batch.

### F07 — P1: Vision chạy trước chưa cập nhật bộ nhớ từ chính kết quả Vision

- `engine.rs:225,264`: Vision snapshot shared state khi bắt đầu; cùng session chạy tuần tự, còn stateless tối đa 5 batch song song.
- `engine.rs:377`: shared state được cập nhật sau khi Writer hoàn tất và callback lưu thành công.

Vì vậy Vision batch tiếp theo có thể dùng context Writer còn chậm; chế độ stateless dùng vision_pack ban đầu. Session Vision có thể nhớ upstream, nhưng app không chuyển observation của Vision trước thành entity/state bền vững. Khi chạy trước nhiều batch, chưa có memory revision trong evidence để biết kết quả dựa trên kiến thức nào.

### F08 — P1: Session có registry, chưa có cơ chế tái dựng kiến thức đầy đủ

`router.rs:50,281` tạo/lấy session theo story/role/provider/model, gửi context messages hiện có. Không có state machine xác nhận upstream session còn sống, revision đã bootstrap, hoặc refresh bằng đầy đủ tri thức khi gateway mất phiên. Tier mới nhận Bible/lore tĩnh và rolling context hiện có; không có bộ nhớ đầy đủ để phục hồi phần đã rơi khỏi cửa sổ.

Hệ quả: fallback hoạt động về request nhưng phong cách/identity/thuật ngữ có thể đổi. Session ID tồn tại trong SQLite không chứng minh upstream còn giữ lịch sử đó.

### F09 — P1: Khởi tạo và tái sử dụng Story Art chưa đủ

`StartScreenPage.tsx:317` tự chọn story đầu danh sách nếu không có lựa chọn hợp lệ, có nguy cơ gắn truyện sai. Có thể tạo project không story. Chọn story cũ không tự mang predecessor đã xác nhận; phải vào modal chọn sau. Chưa có màn cho biết bộ nhớ sẵn có, chapter trước, vị trí tiếp tục và độ hoàn chỉnh.

Đề xuất cho Narra cần truyện liên tục: bắt buộc thao tác rõ “truyện mới” hoặc “tiếp tục truyện này”; cho standalone bằng lựa chọn riêng. Đề xuất chapter trước nhưng chỉ xác nhận một lần lúc tạo/link project, không tự đổi theo updated_at.

### F10 — P1: Chapter identity và visual history chưa đi xuyên luồng

jobs flatten scenes để không bỏ chapter, nhưng FrameRef chỉ có index/image_path, chapter_index truyền cho run là một giá trị. Checkpoint theo project + frame, chưa có chapter/frame identity đầy đủ. Visual history runtime không nằm trong save_project_context; evidence trong .mk không được dựng lại thành visual/entity memory khi mở lại.

Hệ quả: project nhiều chapter xử lý được text nhưng bộ nhớ khó hiểu ranh giới chapter; resume chỉ hồi phục một phần context.

### F11 — P1: Fingerprint chưa phù hợp với bộ nhớ tự cập nhật

`engine.rs:166` hash cả StoryPromptContext + config + prompt + image metadata. `story_db.rs:prepare_narration_run` xóa context/checkpoint project nếu fingerprint đổi.

Nếu thêm auto-update Bible/lore vào hệ thống hiện tại mà không đổi cơ chế này, run sau sẽ coi kiến thức vừa học là đổi input và có thể reset context đã tích lũy. Cần tách config/prompt version, nguồn frame, memory revision và nhánh/chapter; rollback phải phục hồi toàn bộ projection đúng thời điểm.

### F12 — P1: Chưa có nguồn sự thật và kiểm soát mâu thuẫn cho cập nhật tự động

Không có fact ledger ghi nguồn frame/OCR, revision, confidence, người sửa, candidate/confirmed/conflicted hay validity range. Gate chủ yếu bảo toàn OCR/kiểm tra text, không kiểm chứng toàn bộ danh tính và logic. Chưa có memory delta Validator/merge policy.

Hệ quả: nếu bật “Writer ghi mọi điều vào Story Art” trực tiếp, suy diễn hoặc câu bình luận có thể thành canon và nhiễm các chapter sau.

### F13 — P2: UI chưa phản ánh bộ nhớ sống và một số thao tác bị adapter bắt sai

Modal dùng cờ profileLoaded/charactersLoaded/loreLoaded, không có subscriber cho revision cập nhật của Story Art. Người dùng không thấy Vision vừa học gì/Writer cập nhật gì. `tauriAdapter.ts:133` bắt mọi DELETE dưới /story/stories/ thành delete_story, gồm route xóa character/lore; cần match route chính xác và kiểm tra số row tác động.

Chưa có UI chỉnh đầy đủ nhận dạng/alias/quan hệ hay source review; forbidden_patterns được UI giữ nhưng không có field tương ứng trong profile DB/context builder hiện tại.

### F14 — P1: Benchmark trước chứng minh sinh text, chưa chứng minh bộ nhớ học

50/50 text, OCR retention và pipeline smoke là các kiểm tra có giá trị cho vận hành. Chưa có tiêu chí “nhân vật mới được học ở batch A và nhận ra ở B”, “fact từ đầu chapter vẫn có sau 100 frame”, “fallback giữ cùng memory revision”, “sửa thủ công không bị AI đè” hoặc “rewind không dùng tri thức tương lai”. Không quy đổi pass JSON thành phần trăm chất lượng Story Art.

## 3. Luồng đích

```mermaid
flowchart TD
    A[Tạo project: truyện mới / tiếp tục truyện] --> B[Gắn Story Art và chapter tiền nhiệm]
    B --> C[Nạp snapshot bộ nhớ đúng vị trí và revision]
    C --> D[Vision: ảnh, OCR, observation và delta đề xuất]
    D --> E[Resolve nhân vật, speaker, thuật ngữ; kiểm tra nguồn]
    E --> F[Writer: facts + bộ mạch truyện + recent + phong cách]
    F --> G[Text + delta trình bày, không tự xác nhận canon]
    G --> H[Gate text và kiểm tra delta với evidence]
    H --> I[Commit batch theo thứ tự: text + facts + memory revision]
    I --> J[Story Art mới: entity, state, timeline, glossary, summary]
    J --> C
    I --> K[Chốt chapter và tiếp tục project sau]
```

Story Art đề xuất gồm:

- Canon và chỉ dẫn người dùng: tên, alias, nhận dạng, quan hệ đã xác nhận, tone/style, facts thủ công, glossary; có khóa field và nguồn.
- Bộ mạch truyện: chapter recap, timeline, trạng thái cảnh, chủ thể/người nói, mục tiêu, thread chưa giải quyết, sự kiện nhân quả.
- Bằng chứng: OCR/facts/observations theo story/project/chapter/scene/image và revision; tách quan sát với suy luận.
- Trạng thái chạy: recent text, vị trí commit, checkpoint, run/branch revision và session của từng role/provider/model.

## 4. Kế hoạch fix theo thứ tự

### Giai đoạn 1 — Sửa liên kết và contract

1. Hợp nhất API UI/IPC/HTTP cho facts thủ công; scope bằng story_id, project_id chỉ là nguồn/phạm vi đoạn nếu cần.
2. Migration memories cũ: giữ nguyên dữ liệu, chưa có story thì để unassigned; không tự gán cho truyện đầu danh sách.
3. CRUD bắt buộc nonempty và xác nhận row count; clear chỉ đúng scope; sửa generic DELETE routing.
4. Tạo/link project với story và chapter tiền nhiệm rõ ràng. Hiển thị truyện đang dùng, dữ liệu đã có và checkpoint.
5. Facts thủ công thật sự đi vào context builder và prompt. Thống nhất StoryBrain/DB thành projection theo story, không tái dùng global Brain giữa truyện.

### Giai đoạn 2 — Cài vòng bộ nhớ sống

1. Thêm StoryMemorySnapshot, MemoryDelta, event/observation ledger, entity resolver và scene state; ID bền vững.
2. Vision trả thêm observation/delta trong cùng call; gắn source frame/OCR. Không để field confidence đơn lẻ quyết định main hoặc nhập hai người.
3. Writer có thể đề xuất cách gọi, referent, thuật ngữ và thông tin trình bày; facts phải có evidence, không ghi câu đùa hay suy diễn thành canon.
4. Merge deterministic: user-locked > fact đã xác nhận > candidate; mâu thuẫn không tự ghi đè. Unknown entity có cách gọi ổn định, nối tên thật khi đủ bằng chứng.
5. Commit theo batch với revision và journal/idempotency để phục hồi nếu .mk/DB lệch do crash. Chỉ batch commit mới được đưa vào committed memory.
6. Snapshot mới dùng cho batch Writer tiếp theo; refresh phần Bible/state/glossary cần thiết. Tách memory revision khỏi fingerprint gây reset.

### Giai đoạn 3 — Nhớ dài hạn, session và lịch chạy

1. Timeline có cấu trúc; short scene state + chapter recap + arc summary + facts được truy xuất theo entity/topic/time. Không cắt transcript thay cho summary.
2. Giữ 2 call chính; merge không thêm call AI mỗi frame. Chỉ compact summary định kỳ theo budget/chapter bằng tác vụ có checkpoint; không cho phụ thuộc thứ ba chặn mọi batch.
3. Vision có thể prefetch có giới hạn, ghi revision dùng để phân tích. Ordered resolver áp dụng observation trước Writer; chỉ re-analyze phần mơ hồ hoặc kết quả dựa trên memory không còn phù hợp. Request chung một session Vision vẫn tuần tự; stateless hoặc session độc lập mới song song.
4. Session bootstrap gửi snapshot cùng revision cho role/provider/model mới hoặc mất upstream history; lưu revision đã nạp. App memory đủ để phục hồi mà không phụ thuộc session nhớ mãi.
5. Rewind/branch dựng projection as-of đúng frame, kể cả entity/glossary đã học sau đó; user facts timeless giữ riêng. Chốt chapter không phát minh kết quả hoặc spoil chapter sau.
6. Khi user sửa text, Bible, relation hoặc fact, tính invalidation theo dependency; không reset cả truyện chỉ vì một thay đổi nhỏ.

### Giai đoạn 4 — UI quan sát và nghiệm thu

1. UI nhận story-memory.updated, hiển thị revision, frame cập nhật cuối, nhân vật mới, facts mới, conflicts, session đã bootstrap; không chỉ list ID/session.
2. Cho chỉnh/khóa/merge entity và sửa thuật ngữ; hiện nguồn bằng chứng. Prompt trace ghi thành phần, revision, entity được dùng, provenance; không log API key.
3. Regression contract cả IPC/HTTP, scope isolation, identity learning, candidate promotion, manual override, long-memory, fallback, rewind, chapter transition và crash recovery.
4. Benchmark cùng 100 frame thật trước/sau, mẫu có main + nhân vật phụ + unknown, đổi cảnh, text hệ thống, kỹ năng và đoạn nối project. Đo identity, speaker, omission, inventing, term consistency, scene continuity và latency; review bằng ảnh và lời kể.

## 5. Tiêu chí chấp nhận

- Facts người dùng nhập qua UI được lưu đúng story, xuất hiện trong prompt và tác động đúng mẫu; CRUD đọc lại được; clear không ảnh hưởng truyện khác.
- Nhân vật/thuật ngữ mới ở batch A được dùng nhất quán ở batch B và project tiếp theo, có nguồn; confidence thấp không trở thành canon.
- Fact quan trọng ở đầu 100 frame còn truy xuất được khi liên quan; không cần nhét toàn bộ lịch sử vào prompt.
- Writer fallback/session hết hạn không làm mất identity, glossary và state đã commit.
- Chạy lại frame cũ không thấy knowledge từ frame tương lai; run crash/resume không commit delta hai lần hoặc bỏ mất batch đã lưu.
- Sửa/khóa của người dùng có hiệu lực ở revision xác định, được UI báo rõ và không bị auto-update đè.
- Giữ đủ text truyện, không tự xóa OCR; tách nội dung trích từ ảnh với canonical labels của lời dẫn.
- Báo cáo latency Vision/Writer/memory riêng, cùng dữ liệu trước/sau; không dùng 50/50 JSON để kết luận chất lượng semantic đạt tuyệt đối.

## 6. Quyết định đề xuất

Auto-update theo batch có bằng chứng; Writer không được tự xác nhận mọi fact. Canon người dùng chỉnh giữ ưu tiên. Unknown được ghi như entity chưa xác nhận, không đoán tên. Story Art là nguồn bộ nhớ bền vững; session dùng để tăng liên tục và hiệu suất. Giữ mô hình Vision có thể chạy trước có giới hạn + Writer tuần tự. Cài và kiểm tra vòng này trước khi tune phong cách/meme tiếp.

Đây là kế hoạch và audit source. Các nhận định về API lệch và missing write-back là xác nhận từ code; ảnh hưởng lên một máy/app đang chạy cần kiểm tra runtime sau khi triển khai. Không sửa app hoặc làm release trong lượt audit này.
