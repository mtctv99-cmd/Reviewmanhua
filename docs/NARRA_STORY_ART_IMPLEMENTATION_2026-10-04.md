# Story Art sống — triển khai và kiểm chứng 2026-10-04

## Phạm vi và kết luận

Triển khai trên checkout `main`, nền `6daf777`, phiên bản ứng dụng **2.0.31**. Không tạo thêm worktree. Story Art hiện có vòng đọc → quan sát → đề xuất → kiểm chứng nguồn → commit → nạp lại cho batch/project tiếp theo. Hồ sơ và hướng dẫn do người dùng nhập được giữ ưu tiên; tri thức tự học có nguồn và trạng thái riêng.

Không quy đổi số test pass thành phần trăm chất lượng. `confirmed` tự động nghĩa là đề xuất có mức tin cậy đủ và giá trị/trích dẫn khớp bằng chứng được Vision cung cấp; nó không chứng minh Vision đã đọc đúng mọi chữ hoặc suy luận đúng mọi danh tính. Sửa/khóa của người dùng được phân biệt bằng nguồn `user`/`user_locked`.

## Luồng hiện tại

1. Tạo project: chọn truyện mới, chọn lại Story Art có sẵn, hoặc chạy độc lập. Chọn chapter/project tiền nhiệm rõ ràng; không tự gán truyện đầu danh sách. Link thất bại giữ project đã tạo để thử lại, không tạo bản trùng.
2. Nạp hồ sơ người dùng, Character Bible/alias, lore, giọng/phong cách, ghi chú Narra/TTS, forbidden patterns và facts thủ công đúng story.
3. Nạp snapshot theo project/lineage/vị trí frame. Các batch chưa commit và dữ kiện tương lai trong project hiện tại bị loại. Snapshot có revision; sửa đồng thời làm snapshot được đọc lại, tối đa ba lần.
4. Vision nhận bộ nhớ hiện hành, ảnh và ngữ cảnh. Trả OCR nguyên văn + Việt hóa, sự kiện/cảnh/nhân vật và `memory_updates` trong cùng call. Cấp độ/vị trí/số lượng đang thay đổi được hướng dẫn dùng state.
5. Bộ nhớ xem xét các quan sát mới; nhân vật chưa rõ giữ ID và trạng thái candidate. Tên mới phải có bằng chứng OCR và đủ confidence. Writer nhận projection đã resolve của batch đang đọc.
6. Writer nhận facts, Story Art, recent và phong cách; viết tuần tự, đồng thời có thể đề xuất cập nhật. Recent phục vụ nối câu; không được biến câu bình luận thành canon.
7. Gate giữ text truyện, kiểm tra và khôi phục OCR thiếu. Sanitizer cuối đã được sửa để giữ tiếng/thán từ có nguồn ngay trong câu, tránh xóa rồi thêm lại ở cuối.
8. Ghi journal prepared → callback lưu text/provenance trong `.mk` → transaction commit ledger/context/checkpoint. Crash giữa hai bước có thể phục hồi batch nếu text đã lưu khớp. Batch chưa commit không đi vào bộ nhớ sống.
9. Batch sau đọc lại snapshot mới. Project kế tiếp kế thừa đúng lineage. Rewind loại dữ kiện tự học từ vị trí chạy lại trở đi, giữ canon thủ công. Fingerprint nguồn tách khỏi revision tự học để mỗi lần học không reset run.
10. Mỗi role/provider/model có session riêng trong Story Art. Request chứa snapshot có thẩm quyền, kể cả fallback hoặc upstream mất lịch sử; lưu revision nạp thành công. Tier retry ba lần sau lần gọi đầu, rồi fallback; giới hạn thời gian áp dụng cho toàn bước.

## Nội dung Story Art tự cập nhật

- Entity: ID, tên nếu có bằng chứng, ngoại hình, nguồn project/frame, số quan sát, candidate/confirmed, khóa của người dùng.
- Fact/reference/relation/glossary/goal/thread/state: key/value, nguồn và trích dẫn, trạng thái; candidate không được trình bày như canon.
- Timeline sự kiện hình ảnh, text truyện đã đọc, trạng thái cảnh, recap có cấu trúc của các project tiền nhiệm.
- Truy xuất facts và sự kiện/text cũ theo entity/topic, cùng các sự kiện gần nhất. Không đưa toàn bộ transcript vào prompt.
- Revision, batch journal, checkpoint/lineage, session và revision snapshot đã nạp.
- Xung đột được giữ để review; AI không tự ghi đè khóa của người dùng. Gộp nối nhiều entity được resolve về ID đích cuối; entity đã gộp không bị thao tác đổi tên cũ làm sống lại.

Recap được tổng hợp từ quan sát/facts có nguồn và sự kiện mở/kết đoạn. Đây là cấu trúc deterministic, không phải một call AI mới viết lại toàn bộ cốt truyện. Summary/tone do người dùng nhập vẫn là chỉ dẫn riêng; không bị auto-update thay thế.

## Đối chiếu audit F01–F14

| Điểm | Thay đổi và chứng cứ |
|---|---|
| F01 | Ledger theo batch, proposals từ cả Vision/Writer, write-back sau lưu `.mk`; kiểm tra học và dùng ở batch kế. |
| F02 | Contract facts UI/IPC/HTTP thống nhất, story scope, migration giữ dữ liệu cũ unassigned, validate content/row count; test scope isolation/HTTP. |
| F03 | Profile/Bible/lore/facts/state được reload ở batch; revision tăng khi sửa dữ liệu thủ công. |
| F04 | Timeline, scene state, structured recap và retrieval; không dùng riêng transcript tail làm bộ nhớ dài hạn. |
| F05 | Entity ID bền vững, grounding tên, unknown candidate, review/khóa/gộp; test rehydration và merge chain. |
| F06 | Có relation/glossary/goal/thread/state và source ledger; đề xuất không đủ bằng chứng vẫn candidate. |
| F07 | Vision lấy snapshot mới; ordered resolver cập nhật bằng chứng trước Writer. Prefetch có giới hạn; Vision dùng chung session vẫn tuần tự. |
| F08 | Bootstrap snapshot/revision ở mọi request; session tách role/provider/model và lưu revision nạp thành công; mock fallback và benchmark thực tế. |
| F09 | Tạo/chọn Story Art và predecessor rõ ràng; tám test luồng tạo/link/retry giao diện. |
| F10 | `.mk` lưu chapter/scene identity và evidence; jobs truyền identity vào engine; smoke hai chapter, rewind/lineage tests. |
| F11 | Learned revision không nằm trong fingerprint nguồn; fingerprint có nguồn ảnh và prompt version. Manual override tồn tại qua rewind. |
| F12 | Grounding quote/value trong cùng một OCR item hoặc visual_event; glossary phải có thuật ngữ gốc trong item đó. Candidate có thể được promote khi có bằng chứng; xung đột không tự ghi đè. |
| F13 | UI live event, revision/nguồn/entity/fact/conflict, edit/confirm/merge và revision từng session. Exact nested DELETE routes và ownership checks. |
| F14 | E2E mock provider + SQLite + durable callback; hai lượt 100 frame cùng nguồn, kiểm tra OCR, model/latency; full Narra→TTS→MP4→resume. |

## Kiểm tra tự động

- TypeScript `npx tsc --noEmit`: pass.
- Frontend `npx vitest run`: **44/44**, bảy file test.
- Rust `cargo test --lib`: **117/117** sau bản sửa SFX cuối.
- E2E bộ nhớ gọi HTTP thật vào mock provider, dùng SQLite file và callback lưu text: học ở A, dùng ở batch kế, Writer retry/fallback, project B kế thừa A, manual override, rewind không đọc future knowledge.
- Regression khác: migration/scope, candidate promotion, fact nguồn bịa bị loại, fact sống qua 100 frame, prepared journal recovery/idempotency, session revision, entity ID khi rehydrate, merge chain.

## Hai lượt 100 frame thực tế

Nguồn: `G:\My Drive\1.Manhua\2. Chuyển chức! Pháp sư tử linh!\2. Chuyển chức! Pháp sư tử linh!.mk`, frame **67–166**. Mỗi lượt dùng hai project benchmark A/B, 50 frame mỗi project, B chọn A làm tiền nhiệm. Database là SQLite backup độc lập; không ghi đè `.mk`, Story Art hay settings đang dùng của người dùng.

Hai lượt so sánh dưới đây là **hai lần tune/kiểm chứng sau khi cài vòng bộ nhớ**, không phải benchmark 100 frame của binary cũ trước toàn bộ thay đổi. Provider trả lời không deterministic và tier thực tế khác nhau, nên thời gian không phải phép đo tốc độ thuần của code.

| Chỉ số | Lượt đầu | Lượt sau tune memory_updates, projection kiểm chứng bằng bản code mới |
|---|---:|---:|
| Text | 100/100 | 100/100 |
| Tổng thời gian | 533,17 s | 663,12 s |
| Timeline | 100 | 100 |
| Entity | 22: 7 confirmed / 15 candidate | 17: 9 confirmed / 8 candidate |
| Facts/proposals trong projection | 8, toàn bộ candidate | 98: 93 confirmed / 5 candidate |
| Glossary | Chưa có glossary usable | 19 mục, cần phân biệt số mục với chất lượng bản dịch |
| Xung đột còn lại | 0 | 1: hai cách dịch 伤害转移 |
| OCR nhận diện được | 287 | 289 |
| OCR nhận diện bị thiếu trong script | 0 | 0 |

OCR retention được đo đối với evidence Vision trả về. Nó **không** chứng minh Vision đã đọc đủ 100% chữ trên ảnh. Một số ảnh được đối chiếu trực tiếp, gồm frame 117, 118, 142 và 166; không có bộ gold labels cho toàn bộ 100 frame nên không báo tỷ lệ sai danh tính/speaker bằng một con số giả.

Model Writer thực tế lượt sau: Gemini 3.8 Flash **70 frame**, GPT 5.6 **6**, Ollama Gemma4 31B **24**. Vision dùng tier `9router/ag/gemini-3.7-flash-low`. Có session của cả tier thành công và tier đã thử nhưng lỗi; revision nạp thành công được theo dõi riêng.

### Thời gian lượt sau

| Thành phần | Median | Lớn nhất | Ghi chú |
|---|---:|---:|---|
| Vision / batch | 9,285 s | 12,526 s | 34 batch |
| Writer / batch | 7,257 s | 80,428 s | Bao gồm retry/fallback, 34 batch |
| Snapshot bộ nhớ | 16,859 ms | 59,077 ms | 103 lần, tổng 1,914 s |

Vision và Writer chạy gối nhau, không cộng hai tổng stage để suy ra wall-clock. Log ghi các trường hợp Writer Gemini bị gate từ chối vì gán sound effect thành lời nói, DeepSeek/GPT trả content rỗng và AGY báo quota/503. Lượt sau **chậm hơn khoảng 24,4%**; không có bằng chứng để tuyên bố bộ nhớ mới làm Narra nhanh hơn. Snapshot chưa là nút chậm chính trên mẫu 100 frame; độ lớn hàng nghìn frame cần đo riêng.

### Review kết quả và sửa sau benchmark

- Frame 117/118 giữ bảng chỉ số/kinh nghiệm; đoạn tiếp theo dùng thuật ngữ đã học trong nhiều frame, thay vì mỗi frame độc lập.
- Frame 142 giữ suy nghĩ về bốn đao/hiệu suất và thông báo kinh nghiệm; chủ thể câu có thể rõ hơn, không coi toàn bộ lời văn đã tối ưu.
- Lượt 100 còn câu rỗng quanh tiếng “Phù”: sanitizer xóa sound effect rồi gate khôi phục ở cuối. **Đã sửa sau lượt này** và thêm regression giữ source quote đúng vị trí. File 100 frame được ghi nhãn rõ là trước bản sửa sanitizer cuối, không sửa tay để làm đẹp bằng chứng benchmark.
- Chạy lại thật frame **163–166** sau sửa: **4/4**, **28,0 s**, Writer Gemini; không còn câu “kèm tiếng ,”, giữ “Phù——” ngay trong câu. Có chuyển “Ngày hôm sau…” và phân biệt Cao Dương / Lâm Mặc Ngữ / thầy Lục. Việc gọi âm thanh là gió vẫn là diễn giải của Vision, cần xem hình/bối cảnh; không báo chất lượng semantic tuyệt đối.
- Đã bổ sung hướng dẫn state cho thuộc tính thay đổi và không tự suy nguồn âm thanh chưa rõ. Conflicts/candidate vẫn được giữ để review; không hạ gate chỉ để tăng số confirmed.

## E2E video và resume

Smoke tạo project độc lập từ sáu ảnh thật, hai chapter, xóa text/audio/provenance trong bản sao trước khi chạy. Chạy Narra, đọc lại `.mk` kiểm tra text/evidence cả hai chapter, chạy TTS/render, đọc lại audio paths và chạy pipeline tiếp bằng resume.

Lượt smoke đầu: **6/6**, video **58,583 s**, H.264 **1280×720**, **24 fps**, `yuv420p`; AAC **48 kHz**, stereo. First run 58,54 s; resume 31,12 s. Lượt cuối sau sửa SFX nằm tại `test_output/story_art_pipeline_final_1791094353`: **6/6** ở hai chapter, first run **67,636 s**, resume **30,149 s**, MP4 **18.539.551 bytes**, duration **55,583 s**, cùng thông số codec kể trên. Đọc lại `.mk` xác nhận toàn bộ scene có audio reference, evidence đúng chapter/scene ID và **hai** batch ledger đều committed. Audio reference trỏ vào render cache, đã được cleanup sau hoàn tất; không gọi chúng là file audio còn tồn tại và không suy từ resume thành bằng chứng cache audio được giữ mãi. Video có stream AAC thật. Lưu `provenance_checks.json` và `ffprobe.json` riêng.

Đây là E2E qua JobManager/backend và file thật. Frontend có tests contract/luồng tạo; không gộp các test đó thành bằng chứng đã click hết thao tác trong EXE cài đặt hoặc đã kiểm tra máy 192.168.1.211.

## Artifact và phát hành

- Benchmark đầu: `test_output/story_art_live_1791092030`.
- Benchmark sau: `test_output/story_art_final_1791093219`: `results.json`, `100_FRAMES.md`, `memory_after.json`, `metrics.json`, `evaluation.json`, log stage và replay projection.
- SFX test và smoke cuối: đường dẫn trong `test_output/latest_story_art_sfx_path.txt` và `test_output/latest_story_art_pipeline_final_path.txt`.
- Chỉ đưa báo cáo/text/metrics cần review vào bản phân phối. Không phân phối database backup hoặc isolated settings có thông tin riêng.
- Version **2.0.31** đồng bộ package, lockfiles, Rust và Tauri. Production `tauri build` cuối đã thành công, đóng gói UI/resources; PE metadata `2.0.31`. Setup EXE và MSI được chép vào `G:\My Drive\Code\MK_Studio_v2\releases\2.0.31` và `G:\My Drive\1.Manhua\App`, xác minh SHA-256 source/destination, lưu `SHA256.txt` trong thư mục release.
- Copy lên ổ Drive cục bộ không chứng minh Google Drive đã đồng bộ cloud xong.
