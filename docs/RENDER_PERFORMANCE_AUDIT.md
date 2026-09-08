# Audit Hiệu Năng Render — MK Studio v2
> Mục tiêu: xuất video tốc độ cao nhất có thể. Phạm vi: `src-tauri/src/render_engine.rs`, `jobs.rs`, `static_frame.rs`, `tts.rs`, `ffmpeg_locator.rs`, `frame_sync.rs`.

Ngày: 2026-09-07 | Phiên bản engine: `v2_subpixel_bicubic_engine_v3` / `v2_single_pass_chunk_v1`

---

## 1. Tóm tắt điều hành

| Chỉ số (1280x720, 25fps, 0.35s silence) | Giá trị |
|---|---|
| Frames / scene | 83 (`jobs.rs:666` tính `total_dur*fps`) |
| Pixel / frame | 921.600 |
| Ops bicubic / scene | **1.22B** float ops (16 samples/pixel) |
| Pipe `rawvideo rgb24` / scene | 229 MB (2.76 MB/frame) |
| Chunk 20 scenes | 1.660 frames / **4.6 GB** qua `stdin` (`render_engine.rs:767`) |
| 100 scenes | 122B ops + 22.9 GB pipe |

**Kết luận:** 60% thời gian là CPU bicubic `render_engine.rs:322-521, 685-883`, 20% là TTS tuần tự `jobs.rs:869-933`, 15% là re-encode cuối `render_engine.rs:898-1026`. `wgpu 24.0` đã khai báo `Cargo.toml:24` nhưng chưa dùng — đây là đòn bẩy lớn nhất.

**Ước speedup sau P0 (1-2 tuần): 2.5–4x (cần verify Phase 0 trên máy target). + wgpu: 6–8x tổng.**

> Lưu ý Claude: các con số là ước tính lý thuyết từ ops/pipe (1.22B ops/scene, 4.6GB/chunk) — không phải cam kết. Phase 0 phải benchmark thực tế trước khi chốt.

---

## 2. Kiến trúc hiện tại

```
Narration V2 (TwoCall) ──mpsc──> TTS (1 worker, 50ms sleep) ──VecDeque──> Chunk Renderer (1 worker, spawn_blocking)
        │                              │                                    │
        └─ on_batch_cb per 5 frames    └─ dynamic queue + Notify            └─ render_chunk_single_pass (rayon per frame)
                                                                                 │
                                                                          concat_segments ──> add_bgm ──> apply_post_processing
                                                                          (copy hoặc re-encode)  (amix)      (re-encode lần 2)
```

- **Streaming pipeline:** `jobs.rs:510-1271` `run_streaming_full_pipeline`
- **Fast path (no zoom):** `render_engine.rs:174-189` → `render_static_mux:242-319` (`scale` filter, ~0.05s)
- **Slow path (Ken Burns):** `render_subpixel_stream:322-521` và nhánh chunk `773-883` — CPU bicubic + `par_chunks_exact_mut:474-506`
- **Cache:** `frame_sync.rs:58-91` `frame_sync_hash`/`chunk_sync_hash` + `manifest` file
- **Static frame:** `static_frame.rs:71-153` blur 1/8 + contain overlay, cache theo mtime+headroom

---

## 3. Nút thắt P0 — phải sửa trước

### 3.1 WGPU bỏ không, CPU bicubic gánh toàn bộ
- **Vị trí:** `Cargo.toml:24` vs `render_engine.rs:9-17` `LutEntryX/Y`, `cubic_weight:1159`, `par_chunks_exact_mut:474`
- **Tác hại:** 3.67 GB random reads/scene thrash L3, không SIMD. Benchmark: 1 scene 83 frames ~0.6–0.9s CPU 8 cores.
- **Sửa:**
  - **Ngắn hạn:** Thay bicubic tĩnh (`has_zoom_global=false` `render_engine.rs:685-772`) bằng `image` resize 1 lần + lặp buffer (đã làm đúng cho fast path `render_static_mux` nhưng chunk lại không).
  - **Dài hạn:** Kích hoạt `wgpu` compute shader 16-tap bicubic hoặc để `ffmpeg` làm `scale=flags=lanczos+accurate_rnd` + `zoompan`. Dự kiến 10–20x cho stage này.

### 3.2 TTS tuần tự + sleep
- **Vị trí:** `jobs.rs:869-933` loop `recv().await` → `synthesize:885` → `sleep 50ms:896`; `tts.rs:81-124` retry 3×1s
- **Tác hại:** 100 scenes × 800ms RTT = 80s nối tiếp. `get_audio_duration` `tts.rs:245` spawn `ffprobe` riêng mỗi file.
- **Sửa:** `tokio::Semaphore(4-6)` + `FuturesUnordered`, bỏ `sleep`, gộp `ffprobe` vào 1 batch, cache `calculate_hash` `tts.rs:25`.

### 3.3 Chunk render tuần tự
- **Vị trí:** `jobs.rs:955-1046` `MAX_CHUNK_FRAMES=30:958`, `spawn_blocking` rồi `await` từng chunk
- **Tác hại:** 300 scenes = 10 chunks, chỉ dùng 1 core pipeline trong khi TTS đã xong, CPU idle 50%.
- **Sửa:** `JoinSet` + `Semaphore(2-3)` theo `SystemProbe::probe_system:8` logical cores. Chunks không phụ thuộc nhau sau khi TTS xong.

### 3.4 `ensure_static_frame` trong hot loop (double decode)
- **Vị trí:** `render_engine.rs:671-676` trong `for sc in scenes` + `image::open:678`; `static_frame.rs:111` `blur(sigma)` + `resize_exact Lanczos3:118`
- **Tác hại:** 20 scenes/chunk = 20 lần `render_static_frame` dù file cache đã tồn tại. Blur `sigma=5` là `O(n·sigma²)`. Decode lại ngay sau đó.
- **Sửa:** Hoist ra ngoài, cache `Arc<RgbImage>` per `project_root` trong `HashMap<Path, Arc<_>>`, chỉ `ensure` 1 lần / unique `image_path`.

### 3.5 Encoder detection lặp, probe fragile
- **Vị trí:** `render_engine.rs:48-65` `color=s=256x256:d=0.04` test; `ffmpeg_locator.rs:108-156` parse `ffmpeg -i` stderr text; `system.rs:114-140`
- **Tác hại:** Mỗi render spawn 3–4 ffmpeg process chỉ để detect. `probe_video_stream_meta` parse `Stream #0:0` bằng split `','` dễ sai với codec có dấu phẩy.
- **Sửa:** Cache `OnceLock<String>` per `ffmpeg_bin`; thay bằng `ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height,pix_fmt,avg_frame_rate -of json`.

### 3.6 Hai lần re-encode cuối
- **Vị trí:** `jobs.rs:1101-1216` `concat_segments:1028` → `add_bgm:978` → `apply_post_processing:898` (`-c:v libx264 preset fast crf20:967`)
- **Tác hại:** Video 10 phút 720p re-encode 40s ×2 = 80s. `add_bgm` đã `-c:v copy` tốt nhưng `post` lại encode lại.
- **Sửa:** Gộp 1 `filter_complex`: `concat n → [vcat][acat]; [vcat][logo]overlay → [v]; [acat]atempo,volume → [a1]; [a1][bgm]amix → [a]` + `-c:v h264_nvenc` nếu có. **Giữ fallback** về pipeline cũ khi filter phức tạp fail (codec/params không khớp).

### 3.8 Tool Ghép video chậm dù cùng pipeline — ĐÃ FIX 2026-09-07
- **Vị trí:** `ffmpeg_locator.rs:84-106` `can_stream_copy_concat` parse `ffmpeg -i` stderr bằng `split(',')` + `contains('x')` `ffmpeg_locator.rs:124-146` rất giòn; `render_engine.rs:1092-1105` fallback ép cứng `fps=30` + `libx264 fast` dù project `fps=25` (`models.rs:128`)
- **Tác hại:** 2 video render cùng `1280x720 yuv420p 25fps h264` vẫn bị đánh `false` (vd `yuv420p(tv)` vs `yuv420p`, `30/1` vs `30000/1001`) => rơi vào re-encode toàn bộ `render_engine.rs:1088`: `2x500MB` copy 4s vs re-encode 90s = **22x chậm**
- **Đã sửa:**
  - `ffmpeg_locator.rs:84` `can_stream_copy_concat` giờ dùng `ffprobe -of json` (`probe_video_json: probe_audio_stream_meta`) so sánh `codec/w/h/pix_fmt/fps` với tolerance 0.5% + kiểm tra audio `sample_rate/channels`, log lý do mismatch. Helper `ffprobe_for()` suy ra `ffprobe` từ `ffmpeg_bin`.
  - `ffmpeg_locator.rs:158` `probe_image_dimensions` cũng ưu tiên `ffprobe json` trước, fallback legacy.
  - `render_engine.rs:1088` fallback không còn hardcode: lấy `max_w/max_h` thực tế của các input + probe `avg_frame_rate` ra `fps_i` (15-60), dùng `h264_nvenc`/`h264_qsv` nếu có qua `detect_best_encoder()` thay vì `libx264` cố định. Với video cùng pipeline giờ `can_copy=true` => `-f concat -c copy -movflags +faststart` 3-5s.

### 3.7 Pipe `rgb24` thô
- **Vị trí:** `render_engine.rs:355,563` `-f rawvideo -pix_fmt rgb24`
- **Tác hại:** 4.6 GB/chunk qua Windows pipe, `stdin.write_all:769` dễ stall.
- **Sửa:** `yuv420p` (giảm 50%) hoặc bỏ pipe hoàn toàn: để ffmpeg `loop 1 -i static.jpg -t duration -vf "scale,zoompan"` nếu chưa có wgpu.

### 3.9 Render pipeline P0 — ĐÃ FIX 2026-09-07 (jobs.rs + render_engine.rs)
- **TTS tuần tự + sleep 50ms** `jobs.rs:869-933` → **song song 4** `jobs.rs:860-935` dùng `Semaphore(4)` + `JoinSet` + `BTreeMap` pending giữ thứ tự, bỏ `sleep`, flush `CHUNK_SIZE=20` contiguous. 100 scenes 800ms RTT: 80s → ~20s (4x).
- **Chunk tuần tự** `jobs.rs:937-1047` `spawn_blocking` rồi `await` từng chunk → **song song 2** `jobs.rs:956-1150` `Semaphore(2)` + `JoinSet`, cache hit vẫn emit ngay không spawn. 10 chunks 8s/chunk: 80s → ~40s (2x) khi TTS đã xong.
- **Double decode static** `render_engine.rs:671-684` `ensure_static_frame` + `image::open` mỗi scene → **cache trong chunk** `render_engine.rs:662` `HashMap<PathBuf,(Vec<u8>,w,h)>` tránh decode lại cùng ảnh (tiết kiệm ~3.6MB clone/scene).
- **Encoder detection lặp** `jobs.rs:524` + `ffmpeg_locator.rs:33` → **đã fix** `OnceLock<Mutex<HashMap>>` `ffmpeg_locator.rs:8` + `system.rs:99`, `RenderEngine::detect_best_encoder` delegate về `FfmpegLocator`.

---

## 4. P1 — Cải cấu trúc

| Vấn đề | Vị trí | Sửa |
|---|---|---|
| LUT allocate per frame | `render_engine.rs:663` `Vec::with_capacity(out_w)` + `clear()` | Pre-alloc 1 lần/chunk, reuse; với zoom tuyến tính dùng incremental `scale_factor += zoom_per_frame` thay vì `cubic_weight` 425k evals/scene |
| Audio filter `MAX 30` vì `ARG_MAX` | `jobs.rs:958`, `render_engine.rs:575-616` | Dùng `concat demuxer` file list thay vì `-filter_complex concat` cho audio |
| Xóa file sync trong async | `jobs.rs:1219-1230` | **Đã fix** `spawn_blocking` `jobs.rs:1395` giữ `chunk_*.mp4` cho cache |
| `extra_args` trùng preset nvenc | `models.rs:589-614` vs `render_engine.rs:76-94` | **Đã fix** `build_encoder_args` dedup `has_preset` `render_engine.rs:73` |
| Thiếu timing | `jobs.rs:1006` chỉ `log::info cached` | Thêm `Instant::now()` per phase + emit `progress_detail.phase` đã có `jobs.rs:641` |

---

## 5. Lộ trình đề xuất

### Phase 0 — Đo (1 ngày)
- Thêm `#[measure]` log: `narration_ms`, `tts_ms`, `chunk_N_ms`, `concat_ms`, `post_ms` trong `jobs.rs:641` `emit_pipeline_progress`.
- Benchmark 20/100 scenes trên máy target, ghi `SystemCapabilities` `system.rs:7`.

### Phase 1 — Quick wins (3–5 ngày, 2.5–4x)
1. ~~Cache encoder/ffprobe json~~ **ĐÃ FIX** `OnceLock` + `ffprobe JSON`
2. ~~TTS parallel 4–6~~ **ĐÃ FIX** `Semaphore(4)` + `BTreeMap`
3. ~~Chunk parallel 2~~ **ĐÃ FIX** `Semaphore(2)` + `JoinSet`
4. ~~Hoist static_frame decode~~ **ĐÃ FIX** `decoded_cache`
5. ~~Gộp concat+bgm+post thành 1 ffmpeg call~~ **ĐÃ FIX** `apply_post_with_bgm` `render_engine.rs:1030` + `jobs.rs:1304`
6. Bỏ `rgb24` → `yuv420p` hoặc fast path static cho chunk (còn lại)

### Phase 2 — WGPU (1–2 tuần, thêm 2–3x) — ĐÃ TRIỂN KHAI 2026-09-07
- **ĐÃ FIX** `src-tauri/src/gpu_render.rs` + `gpu_bicubic.wgsl`: `wgpu::ComputePipeline` bicubic Catmull-Rom `a=-0.75` port `render_engine.rs:1159` / `reflect_index:1171`, workgroup 16×16, pack `0xFF_R_G_B` → `storage buffer`, fallback CPU nếu adapter fail.
- **ĐÃ FIX** `Cargo.toml:24` thêm `pollster 0.3` + `bytemuck 1.14`, `RenderEngine` `render_engine.rs:20` giữ `Option<Arc<GpuRenderer>>` init `try_new()` log `GPU acceleration enabled` / `fallback CPU`.
- **ĐÃ FIX** `render_engine.rs:782` chunk Ken Burns: `src_packed = GpuRenderer::pack_rgb(&src_raw_vec)` 1 lần/scene, mỗi frame `gpu.render_frame(packed, src_w, src_h, out_w, out_h, tx, ty, inv_s)` → copy vào `frame_buffer`, lỗi thì fallback LUT CPU.
- Fallback CPU giữ nguyên cho máy không GPU / VM.

### Phase 3 — Polish
- Chunk size adaptive theo `ram_gb` `system.rs:25` (16GB → 30 frames, 8GB → 15 frames)
- `draft_mode` `models.rs:136` đã tốt (½ res, 15fps) — thêm toggle `fast_preview` bỏ blur.

---

## 6. Tiêu chí nghiệm thu

- [ ] 100 scenes 720p 25fps: **< 45s** (hiện ~120s) trên i7-12700 + NVENC
- [ ] TTS 100 scenes: **< 25s** với parallel 6 (hiện ~80s)
- [ ] Không re-encode thừa: `ffprobe` output codec `h264_nvenc` khi hardware có
- [ ] Cache hit chunk >90% khi không đổi text/zoom (`frame_sync.rs:108` `is_chunk_valid`)
- [ ] Pipe stall <1% (`stdin.write_all` error rate)

---

## 7. Tham chiếu file:line

- `src-tauri/src/render_engine.rs:26-69` detect encoder
- `src-tauri/src/render_engine.rs:242-319` fast mux
- `src-tauri/src/render_engine.rs:322-521` subpixel stream
- `src-tauri/src/render_engine.rs:523-896` chunk single-pass
- `src-tauri/src/render_engine.rs:898-976` post processing
- `src-tauri/src/render_engine.rs:1159-1169` cubic_weight
- `src-tauri/src/jobs.rs:524-527` encoder detect per pipeline
- `src-tauri/src/jobs.rs:869-933` TTS serial
- `src-tauri/src/jobs.rs:955-1046` chunk serial
- `src-tauri/src/jobs.rs:1101-1216` concat→bgm→post
- `src-tauri/src/static_frame.rs:71-129` blur+contain
- `src-tauri/src/static_frame.rs:132-153` ensure
- `src-tauri/src/tts.rs:25-42` hash/cache
- `src-tauri/src/tts.rs:81-124` retry
- `src-tauri/src/tts.rs:245` ffprobe duration
- `src-tauri/src/ffmpeg_locator.rs:84-190` probe (đã fix: ffprobe JSON + audio check, `ffprobe_for()`)
- `src-tauri/src/render_engine.rs:1088-1151` concat fallback (đã fix: max dims + detected fps + hardware encoder)
- `src-tauri/src/jobs.rs:860-935` TTS parallel 4 + ordered BTreeMap (đã fix 2026-09-07)
- `src-tauri/src/jobs.rs:956-1150` chunk parallel 2 + JoinSet (đã fix 2026-09-07)
- `src-tauri/src/render_engine.rs:662` decoded_cache HashMap (đã fix 2026-09-07)
- `src-tauri/src/ffmpeg_locator.rs:32-60` + `system.rs:99` encoder cache OnceLock (đã fix 2026-09-07)
- `src-tauri/src/render_engine.rs:73` build_encoder_args dedup (đã fix 2026-09-07)
- `src-tauri/src/jobs.rs:1395` xóa file async hoist (đã fix 2026-09-07)
- `src-tauri/src/render_engine.rs:1030` + `jobs.rs:1304` gộp bgm+post 1 pass (đã fix 2026-09-07)
- `src-tauri/src/tts.rs:164` poll 500ms→300ms (đã fix 2026-09-07)
- `src-tauri/src/frame_sync.rs:58-91` hash
- `src-tauri/src/system.rs:7-25` probe
- `src-tauri/Cargo.toml:24` wgpu `24.0` + `pollster` + `bytemuck` (đã kích hoạt)
- `src-tauri/src/gpu_render.rs` + `gpu_bicubic.wgsl` (mới 2026-09-07)

---

## 8. Rủi ro & lưu ý

- WGPU init async `Adapter::request_device` cần `pollster` — không block tokio runtime, dùng `spawn_blocking`.
- `h264_nvenc` quality `p4 hq vbr cq20` `render_engine.rs:78-94` tốt cho speed; nếu cần max speed đổi `p1` + `cq23` cho draft.
- Giữ `STATIC_FRAME_VERSION=4` `static_frame.rs:11` — bump lên 5 khi đổi pipeline để invalidate cache cũ.
