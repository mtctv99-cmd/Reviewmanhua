# Rà soát tối ưu dựng video — 2026-10-01

## Cập nhật sau sửa concat

Lượt cuối đã pass cả assert r_frame_rate và avg_frame_rate chính xác 25/1, case nguồn 30 FPS về 25 FPS và clip B-frame ngoài chuẩn. Metadata giờ so sánh thêm has_b_frames; đoạn lệch được encode về kiểu reorder của nhóm chuẩn. Fixture chunk chuẩn dùng đúng B-frame 0/GOP48. Tổng lượt cuối vẫn 79 pass; log mới nhất là concat_fix_final_20261001.log. Cache v5 làm lần render đầu sau nâng cấp phải dựng lại chunk cũ; concat có thêm chi phí probe và encode audio, chưa đo trên dự án dài.

Đã sửa source: probe metadata một lần trước stream-copy; so sánh thêm time base; normalize chọn lọc intro/outro lệch kích thước/FPS/audio; ưu tiên nhóm kích thước lớn hơn khi số đoạn bằng nhau; chọn audio phổ biến trong nhóm video chuẩn. Đoạn cần normalize dùng cùng video timescale với nhóm chuẩn. Bộ encode 720p/2500k/3500k/5000k/GOP48/B-frame0 giữ nguyên.

Nguyên nhân nhịp hình lệch là `-use_editlist 0`: AAC priming làm frame đầu chunk dài thêm. Đã chuyển các đường xuất liên quan sang edit list 1 và bump chunk cache v5 để không dùng lại video cũ. Khi concat, hình được `-c:v copy`; audio được encode AAC 192k một lần với aresample async để bỏ DTS chồng nhau giữa các chunk. Vì thế đường ghép mới copy video, không còn copy nguyên cả hai stream. Việc encode audio có chi phí trên dự án dài; chưa có số đo release cho hàng giờ audio.

Lượt test đầy đủ sau sửa: 71 library + 4 effects + 2 E2E + 1 single-pass + 1 smart-concat = 79 pass. Smart-concat kiểm tra audio stereo 48k, kích thước, frame count, PTS video qua biên, khoảng cách AAC DTS, chênh lệch kết thúc audio/video <50ms và decode với -xerror. Đã chạy trường hợp intro khác kích thước/thiếu tiếng, outro thiếu tiếng, hai nhóm ngang nhau, time base 90000, intro mono 44100 và 20 chunk thật rất ngắn với libx264 và QSV. Hai file 20 chunk đều 100 frames, video duration 4 giây, r_frame_rate và avg_frame_rate 25/1; không còn cảnh báo Non-monotonic DTS trong lượt test này. Đã bổ sung thêm case nguồn 30 FPS về nhóm 25 FPS và chạy lại riêng smart-concat; xem log regression.

Log: `test_output/concat_fix_final_20261001.log`, `test_output/concat_fix_regression_20261001.log`. Artifact: `test_output/smart_concat_test/native_chunks_joined.mp4`, `native_hw_chunks_joined.mp4`, `out_pass2_smart_normalize.mp4`. Đây là source/test local; chưa build EXE mới, chưa triển khai máy .211. Các phần dưới đây giữ lại kết quả trước sửa để đối chiếu.

## Bổ sung: chuẩn 720p/bitrate để concat nhanh

Theo yêu cầu làm rõ, đã tìm chính xác commit `a1183c5`: thống nhất NVENC/QSV/AMF/libx264 với `-b:v 2500k -maxrate 3500k -bufsize 5000k -g 48 -keyint_min 24 -bf 0`. NVENC có forced-idr. Các tham số này vẫn còn trong build_encoder_args hiện tại và chunk gọi helper đó. Chunk lấy kích thước từ calculate_dimensions: 16:9 là 1280x720, 9:16 là 720x1280, 1:1 là 720x720; draft giảm kích thước. Output audio AAC 192k, 48000 Hz, 2 kênh; output CFR theo FPS profile, tắt edit list. QSV nhận nv12 nhưng file probe là H.264 yuv420p.

Probe file mới của ma trận: libx264 và QSV đều H.264 High level 3.1, 1280x720, yuv420p, r_frame_rate 25/1, video time_base 1/12800; AAC LC stereo 48000, audio time_base 1/48000. Bitrate thực trên mẫu 2 giây khác nhau (libx264 ~2,66 Mbps, QSV ~3,94 Mbps); tham số bitrate là mục tiêu/rate control, không đồng nghĩa file luôn đúng 2,5 Mbps.

Ghép thêm 2 chunk libx264 cùng chuẩn bằng đúng bộ tham số copy của app: exit 0, 71 ms, video 100 frames, audio có đủ, duration 4,042813 giây; decode toàn bộ bằng FFmpeg exit 0. Artifact: `test_output/audit_standard_concat.mp4`. Chưa suy rộng số này cho dự án dài. ffprobe báo r_frame_rate sau ghép 50/1 dù hai nguồn 25/1; cần kiểm tra timestamp ở biên chunk trước khi khẳng định metadata FPS đầu ra đã chuẩn hoàn toàn. Tổng frame/duration vẫn xấp xỉ 25 FPS.

Kết luận điều chỉnh: chuẩn hóa chunk 720p/bitrate đã được commit và vẫn được áp dụng; phép ghép cùng chuẩn vừa kiểm tra giữ audio và rất nhanh. Lỗi mất audio đã báo là trường hợp có đoạn ngoài chuẩn như intro/outro, không chứng minh các chunk chuẩn của app bị mất tiếng.

## Kết luận

Các tối ưu chính vẫn tồn tại và được gọi trong pipeline hiện tại. Tuy nhiên chưa thể nghiệm thu toàn bộ là nhẹ, nhanh, đúng: concat nhanh có thể mất audio, cache TTS có đường bỏ qua kiểm tra nội dung, và vẫn còn thay đổi chưa commit/chưa nằm trong EXE đã giao. Đây là rà soát code, lịch sử Git và chạy lại các test liên quan; không phải xác nhận trên máy 192.168.1.211.

## Phạm vi và trạng thái Git

- Checkout: `main`, HEAD `af43c31`, tracking `origin/v2`, ahead 5 theo remote refs hiện có.
- `origin/codex/crop-export-2.0.13` ở `af43c31`; `origin/v2` ở `8b144ac`. Năm commit mới đã có trên nhánh crop nhưng chưa tích hợp vào v2.
- `origin/main` ở `4906870`, không có merge base với HEAD. Không xem đây là một nhánh chỉ cần merge thông thường.
- Bốn file source chưa commit: jobs.rs, narration_v2/engine.rs, narrator.rs, router.rs; 113 dòng thêm, 28 dòng xóa tại thời điểm rà soát.
- Không sửa source, commit, push hoặc build trong lần rà soát này. Các file thử nghiệm Narra đang có được giữ nguyên.

## Commit và đường tối ưu hiện tại

| Commit | Thay đổi | Tình trạng hiện tại |
|---|---|---|
| 427707c | Kiểm tra encoder thực sự chạy được; cache lựa chọn; fallback CPU; wgpu và song song hóa | Vẫn tồn tại. Máy thử chọn QSV và encode thành công. |
| 57c9213 | Chunk 10, FPS 30, ffmpeg bundled, lưu project atomic | Chunk từng đổi thành 3 rồi quay lại 10; FPS do profile quyết định. |
| 2c95cac | Hiệu ứng hình | Một phần được chuyển sang bake ảnh tĩnh trong commit sau. |
| 1169c3a | Single-pass chunk; bake crop/màu/lật/vignette; toàn bộ profile vào hash; cache ảnh decode; gom hiệu ứng vào chunk | Đường render.full vẫn dùng. Không encode lại toàn bộ video sau concat. |
| 20a8e5e | TTS batch; tối ưu writer pipe/GPU session và xử lý nghẽn | Vẫn dùng batch + fallback từng câu. Pool 8 buffer RGB, session GPU tạo một lần mỗi scene. |
| a1183c5 | Các thay đổi narration/crop và bỏ final BGM | BGM vẫn có hàm nhưng render.full hiện không gọi bước trộn BGM. Đây là thay đổi hành vi đã commit. |
| 257c68c | Theo dõi 3 task cùng lúc, watchdog, tiếp tục bằng hình câm khi TTS thất bại | Vẫn dùng; hình câm có thể che lỗi TTS; đường JoinError còn thiếu xử lý như lỗi thường. |
| 8b144ac | Writer session theo story | Đã commit; liên quan thời gian cung cấp text cho TTS, không trực tiếp tăng FPS render. |
| 5e11635 | Cố định chunk 10 để resume dùng lại cache; watchdog lúc chunk đang chạy | Đã commit trên nhánh crop; chưa tích hợp origin/v2. |
| Diff hiện tại | Deadline AI toàn bước, watchdog có counter text/TTS, sửa context batch trước | Chưa commit. Deadline và watchdog mới chưa có trong EXE 2.0.13 được giao trước đó. |

Các bước còn hoạt động: disk cache ảnh tĩnh; cache decode trong mỗi chunk bằng Arc; template cho scene không zoom; GPU bicubic hoặc CPU fallback; tái sử dụng buffer; TTS song song tối đa 3 batch; render tối đa 3 chunk với encoder phần cứng hoặc 4 chunk với libx264 (project dưới 20 scene dùng 1); BTreeMap giữ thứ tự; cache chunk theo manifest; ghép copy trước, normalize/reencode khi copy báo lỗi.

## Đo lại trên máy hiện tại

CPU Intel Core Ultra 7 265, 20 logical processors. Có Intel Graphics và NVIDIA Quadro P620. Auto encoder chọn `h264_qsv`.

Benchmark dùng 10 ảnh truyện thật, mỗi scene 0,2 giây, 720p25, tổng 50 **khung hình video**, khoảng 2 giây. Không phải 50 scene có narration/TTS thật. Bản debug, cache ảnh đã chuẩn bị; máy còn mở MK Studio. Số đo là một lượt, không phải trung vị nhiều lần và không phải đo EXE release.

| Cấu hình | libx264 (giây) | QSV (giây) |
|---|---:|---:|
| Zoom, không hiệu ứng bổ sung | 4,381 | 3,811 |
| Zoom + grain | 4,156 | 3,886 |
| Zoom + video overlay | 3,833 | 3,967 |
| Zoom + đầy đủ hiệu ứng/logo/viền | 3,866 | 3,930 |

Trong benchmark độc lập trước đó full FX: libx264 3,738 giây; QSV 3,639 giây; lợi khoảng 2,7%. Benchmark đó đã in kết quả và tạo file nhưng không thoát sau hơn 60 giây; đã dừng riêng tiến trình benchmark. Chưa xác định nguyên nhân, không đánh dấu bài đó pass. Ma trận chạy riêng hoàn tất bình thường.

| Song song full FX, libx264 | Tổng khung hình video | Thời gian | Thông lượng |
|---|---:|---:|---:|
| 2 chunk tuần tự | 100 | 7,215 giây | 13,86 FPS |
| 2 chunk song song | 100 | 3,792 giây | 26,37 FPS |
| 4 chunk song song | 200 | 4,503 giây | 44,42 FPS |

Thông lượng song song 2 và 4 đạt khoảng 1,90x và 3,20x so với tuần tự trên mẫu ngắn. Không so trực tiếp thời gian 4 chunk với 2 chunk vì khối lượng khác nhau. Cả hai nhánh encoder cùng dùng RenderEngine có GPU tùy khả dụng, nên nhãn “CPU vs VGA” của test không chứng minh GPU bicubic nhanh hơn CPU bicubic.

Đã ffprobe 16 file ma trận: mỗi file 50 video frames, 1 audio stream, duration 2,021406 giây. File QSV benchmark độc lập cũng có 50 video frames và audio. Chưa đo peak RAM/VRAM, CPU theo thời gian hoặc chất lượng hình bằng chỉ số khách quan. RGB24 vẫn truyền khoảng 69,1 MB/s mỗi worker ở 720p25, tính từ độ phân giải; đây là lượng dữ liệu lý thuyết, không phải số đo RAM. Pool 8 buffer chỉ giới hạn buffer pipe, không giới hạn toàn bộ bộ nhớ của pipeline.

## Test đã chạy lại

| Lệnh/nhóm | Kết quả |
|---|---|
| cargo test --lib | 71 pass, 5,03 giây; gồm timeout provider, narration, static frame, bicubic, aspect ratio, watermark motion. |
| npm test | 26 pass / 5 file; 11,29 giây. |
| npx tsc --noEmit | Exit 0. |
| test_e2e_render | 2 pass; render/concat thực với ffmpeg. |
| test_encoder | 1 pass; QSV chạy được. Test có assert loại NVENC theo máy cụ thể, nên chưa portable. |
| test_single_pass_effects | 1 pass; xuất video full FX. |
| test_smart_concat | 1 pass theo assert hiện có, nhưng ffprobe phát hiện mất audio trong case intro khác thông số. |
| bench_matrix_50f | 1 pass, 49,50 giây; đo 8 cấu hình encoder/FX và concurrency. Một số nhánh concurrency bỏ qua Result, đã bù bằng probe file đầu ra. |
| test_anti_copyright | 4 pass; có trường hợp gọi hậu kỳ trực tiếp, không chứng minh render.full có gọi hậu kỳ đó. |
| test_watermark | Runner báo 1 pass nhưng fixture không tồn tại nên return sớm; không có bằng chứng chạy thuật toán. |
| bench_50_frames | Có số đo/output, tiến trình không thoát; đã dừng, không pass. |
| git diff --check | Không lỗi whitespace; có cảnh báo LF/CRLF. |

Runner tổng cộng báo 108 test pass khác nhau ở các nhóm trên, trong đó 1 watermark return sớm. Không chạy các bài integration mạng crop/download/AI không thuộc render. Test pass không đồng nghĩa đã kiểm tra audio, chất lượng hình và resume trên máy khác.

Log mới: `test_output/render_audit_lib_20261001.log`, `render_audit_frontend_20261001.log`, `render_audit_typecheck_20261001.log`, `render_audit_integration_20261001.log`, `render_audit_matrix_20261001.log`, `render_audit_effects_20261001.log`, `render_audit_20261001.log`.

## Lỗi và khoảng trống ưu tiên

1. **Concat mất audio với intro khác thông số.** render_engine.rs:2021 thử copy trước khi probe; :2058 chỉ kiểm tra exit/file size rồi chấp nhận. Trong test, chunk có AAC nhưng intro 640x360 không có audio; output out_pass2_smart_normalize.mp4 chỉ có video 640x360/125 frames/5 giây, không audio. Normalize chưa được gọi vì copy thành công. Cần quyết định copy sau kiểm tra tương thích và thêm assert audio/kích thước/decode.
2. **Cache TTS có thể dùng tiếng cũ.** jobs.rs:1257 kiểm tra audio tồn tại; :1292 cache theo index/id/size. Hai đường này không kiểm tra hash text/giọng/engine như synthesize. Hash chunk có text/profile/duration nhưng thiếu dấu vết nội dung audio. Đây là rủi ro từ đọc code, chưa tái hiện đổi giọng trên project thật.
3. **TTS thất bại vẫn hoàn thành bằng hình câm.** jobs.rs:1350 fallback từng câu; vẫn tiếp tục khi lỗi. Counter TTS đã xử lý không bảo đảm frame có tiếng. Cần phân biệt thành công, thất bại và chủ ý im lặng.
4. **Chưa commit/deploy deadline và watchdog mới.** Bốn file dirty; EXE đã giao chưa đồng nhất với source hiện tại. Không coi việc local test pass là máy .211 đã được sửa.
5. **Đường panic chưa dọn như lỗi thường.** jobs.rs:1726/1740/1754 dùng map_err(...)? trước nhánh abort/cancel/fail_job. Cần cho JoinError qua cùng đường kết thúc lỗi; chưa có test panic.
6. **BGM bị bỏ khỏi render.full ở a1183c5.** Nếu BGM vẫn là yêu cầu sản phẩm, cần khôi phục mix audio với copy video; không phải thiếu merge.
7. **Thiếu bằng chứng “nhẹ” và dự án dài.** Chưa benchmark 50–100 scene có độ dài thật, RAM/VRAM, cache resume sau đổi text/giọng, cancellation hoặc affected-machine EXE. Báo cáo cũ ngày 2026-09-07 ghi semaphore và acceptance checklist khác hiện trạng; các mức 2,5–4x/6–8x là dự tính, không lấy làm nghiệm thu.

## Thứ tự xử lý đề xuất

Sửa/kiểm chứng concat và TTS/cache trước; hoàn thiện error/cancel; tích hợp diff và nhánh đúng; chạy release benchmark 50–100 scene với audio thật, đo cold/warm cache và peak memory; build đúng commit rồi xác nhận trên .211. Chỉ tối ưu tiếp khi xác định đoạn nóng bằng số đo.
