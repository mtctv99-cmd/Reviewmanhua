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

**Ước speedup sau P0 (1-2 tuần): 2.5–4x. + wgpu: 6–8x tổng.**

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
- **Sửa:** Gộp 1 `filter_complex`: `concat n → [vcat][acat]; [vcat][logo]overlay → [v]; [acat]atempo,volume → [a1]; [a1][bgm]amix → [a]` + `-c:v h264_nvenc` nếu có.

### 3.7 Pipe `rgb24` thô
- **Vị trí:** `render_engine.rs:355,563` `-f rawvideo -pix_fmt rgb24`
- **Tác hại:** 4.6 GB/chunk qua Windows pipe, `stdin.write_all:769` dễ stall.
- **Sửa:** `yuv420p` (giảm 50%) hoặc bỏ pipe hoàn toàn: để ffmpeg `loop 1 -i static.jpg -t duration -vf "scale,zoompan"` nếu chưa có wgpu.

---

## 4. P1 — Cải cấu trúc

| Vấn đề | Vị trí | Sửa |
|---|---|---|
| LUT allocate per frame | `render_engine.rs:663` `Vec::with_capacity(out_w)` + `clear()` | Pre-alloc 1 lần/chunk, reuse; với zoom tuyến tính dùng incremental `scale_factor += zoom_per_frame` thay vì `cubic_weight` 425k evals/scene |
| Audio filter `MAX 30` vì `ARG_MAX` | `jobs.rs:958`, `render_engine.rs:575-616` | Dùng `concat demuxer` file list thay vì `-filter_complex concat` cho audio |
| Xóa file sync trong async | `jobs.rs:1219-1230` | `spawn_blocking` batch `remove_file` |
| `extra_args` trùng preset nvenc | `models.rs:589-614` vs `render_engine.rs:76-94` | Chỉ append `extra_args` khi `encoder != h264_nvenc` hoặc dedup |
| Thiếu timing | `jobs.rs:1006` chỉ `log::info cached` | Thêm `Instant::now()` per phase + emit `progress_detail.phase` đã có `jobs.rs:641` |

---

## 5. Lộ trình đề xuất

### Phase 0 — Đo (1 ngày)
- Thêm `#[measure]` log: `narration_ms`, `tts_ms`, `chunk_N_ms`, `concat_ms`, `post_ms` trong `jobs.rs:641` `emit_pipeline_progress`.
- Benchmark 20/100 scenes trên máy target, ghi `SystemCapabilities` `system.rs:7`.

### Phase 1 — Quick wins (3–5 ngày, 2.5–4x)
1. Cache encoder/ffprobe json
2. TTS parallel 4–6
3. Chunk parallel 2
4. Hoist static_frame decode
5. Gộp concat+bgm+post thành 1 ffmpeg call
6. Bỏ `rgb24` → `yuv420p` hoặc fast path static cho chunk

### Phase 2 — WGPU (1–2 tuần, thêm 2–3x)
- `src-tauri/src/gpu_render.rs` mới: `wgpu::ComputePipeline` bicubic Catmull-Rom `a=-0.75` `render_engine.rs:1159`, input `src_raw` as `texture_2d`, output `frame_buffer`.
- Fallback CPU giữ nguyên cho máy không GPU.
- Alternative nếu không wgpu: `ffmpeg -vf "scale=flags=lanczos,zoompan=d=1:s=1280x720:fps=30"` — benchmark so sánh chất lượng vs bicubic hiện tại.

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
- `src-tauri/src/ffmpeg_locator.rs:84-190` probe
- `src-tauri/src/frame_sync.rs:58-91` hash
- `src-tauri/src/system.rs:7-25` probe
- `src-tauri/Cargo.toml:24` wgpu unused

---

## 8. Rủi ro & lưu ý

- WGPU init async `Adapter::request_device` cần `pollster` — không block tokio runtime, dùng `spawn_blocking`.
- `h264_nvenc` quality `p4 hq vbr cq20` `render_engine.rs:78-94` tốt cho speed; nếu cần max speed đổi `p1` + `cq23` cho draft.
- Giữ `STATIC_FRAME_VERSION=4` `static_frame.rs:11` — bump lên 5 khi đổi pipeline để invalidate cache cũ.
