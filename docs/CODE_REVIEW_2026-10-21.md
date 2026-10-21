# Review tổng thể MK Studio v2 — 2026-10-21

## 1. Phạm vi

- HEAD: `0294b93` (release 2.0.86), nhánh `main` tracking `origin/v2`, working tree sạch tại thời điểm bắt đầu review.
- 36 commit chưa push (`git diff origin/v2..HEAD`): 55 file, +4546 / −3072 dòng.
- Review theo 3 hướng: frontend React/TS, backend Rust/Tauri, diff + release/security. Mọi phát hiện dưới đây đã được đọc code thực tế (file:line) trước khi kết luận.
- Kiểm chứng bằng build/test thật (xem mục 3).
- Trong phiên review, một commit ngoài luồng `8e5d3e3` ("chore(release): finalize release 2.0.86 bundle and server endpoints") được tạo cho 4 file (package-lock, xoá `crop_reference_guide.jpg`, `http_server.rs`, `watermark_service.rs`). Commit này được giữ nguyên; các thay đổi backend watermark/http ở trên nằm trong commit đó.

## 2. Tóm tắt 36 commit đang chờ push

- Watermark: OCR sidecar (`tools/ocr_worker.py`, RapidOCR) + inpainting LaMa/ONNX, cache theo session, xoá quảng cáo "text-stroke".
- Crop: bỏ AI crop (xoá `ai_vision_crop_service.rs` 1146 dòng + 2 test), thay bằng heuristic + bảo vệ bong bóng thoại.
- Render: overlay bong bóng 8%, logo mặc định góc phải 8%, tắt neon border, cat GIF, asset overlays.
- Narration V2: siết quy tắc tên Hán Việt, memory/continuity, tier fallback đa provider.
- Hạ tầng: OCR worker build script + third-party notices, bump 2.0.36 → 2.0.86, lockfile/Cargo.

**Điểm tốt đã xác nhận:** xoá AI crop không để lại tham chiếu chết; defaults render Rust ↔ TS đồng bộ; field mới có `#[serde(default)]`; SQL đều parameterized; chính sách dừng Narration V2 đúng thiết kế; ffmpeg gọi bằng argv (không shell injection).

## 3. Kết quả kiểm chứng

| Bước | Trước fix | Sau fix |
| --- | --- | --- |
| `npx tsc --noEmit` | pass | pass |
| `npm test` | 7 file / 44 test pass | **9 file / 52 test pass** (+8 regression test) |
| `npm run build` | pass | pass |
| `cargo check --all-targets` | pass | pass |
| `cargo test --lib` | 182 pass | **185 pass** |

Lưu ý: `src-tauri/tests/*` (integration) không chạy trên CI và nhiều test phụ thuộc đường dẫn máy cá nhân (`G:/My Drive/...`, `bin/ffmpeg.exe`), nên không phản ánh được mức độ an toàn thực tế.

## 4. Phát hiện P1 và trạng thái

### Đã sửa trong commit review

1. **Autosave làm mất text / ghi nhầm frame** — `useFrameAutosave.ts`, `useEditorProjectActions.ts`
   Debounce 300ms không được flush trước Ctrl+S/đóng dự án; draft + timer keyed theo frame **index** nhưng delete/insert/clear-all làm index dịch → PATCH ghi vào frame khác hoặc hồi sinh text đã xoá. Nay: flush timer trước Save/Close, đóng dự án abort nếu autosave lỗi, discard draft + epoch-guard trước thao tác đổi index, bỏ giới hạn 10 queue âm thầm drop.
2. **Merge-videos hỏng trên bản Tauri** — `src/api/tauriAdapter.ts`
   Adapter đọc sai khoá (`video_paths/output_path`) và gọi `merge_videos` sai chữ ký, trong khi HTTP handler đúng contract `{payload:{input_files,output_file}} → job {id}`. Nay bỏ mapping IPC để route đi qua HTTP (đã có test).
3. **Lưu AI settings reset field ẩn** — `editorUtils.ts`, `editorTypes.ts`
   Normalize chỉ giữ `models.main_model` + `memory_rag.top_k` → mỗi lần Save bị `serde(default)` ghi đè `fallback_model`, `embedding`, `memory_rag.enabled/mode/prefer_recent_frames`. Nay giữ đủ field (có round-trip test).
4. **Tool window nuốt lỗi** — `src/main.tsx`
   Download/Crop/Merge window không mount `<Toaster/>` nên mọi `showToast` vô hình. Nay có wrapper chung, đúng 1 Toaster/window.
5. **Deadlock ProjectManager** — `src-tauri/src/settings.rs`
   `record_snapshot` giữ `current_project` rồi lấy `undo_stack`, còn `undo()/redo()` lấy ngược lại → chu trình khoá. Nay áp một thứ tự khoá duy nhất `current_project → undo_stack → redo_stack → modified`.
6. **Path traversal xoá thư mục tuỳ ý** — `src-tauri/src/image_workflow.rs`
   `session_dir(id) = base.join(id)` rồi `remove_dir_all`; id `%2e%2e%2f...` có thể xoá ngoài thư mục session. Nay validate `[A-Za-z0-9_-]{1,100}`, canonicalize + `starts_with(base)`, invalid id thành no-op (có test traversal).
7. **Watermark báo thành công giả** — `watermark_service.rs`, `http_server.rs`
   Khi thiếu/hỏng OCR sidecar, lỗi bị nuốt và trả `Ok(0)` → session ghi `watermarks_cleaned=true` + marker cache. Nay `clean_file_batch` trả `Result`, toàn bộ lô lỗi → lỗi tiếng Việt cho UI, không set marker; force re-clean xoá cache trước khi chạy.
8. **Tier fallback rỗng** — `narration_v2/router.rs`
   Guard `targets.is_empty() && tiers.is_empty()` không bao giờ đúng sau khi `tiers` rỗng đã return sớm; nếu mọi tier trỏ provider bị tắt → không còn target, narration chết. Nay luôn chèn provider chính làm fallback (có test).
9. **Version/lockfile lệch** — bump 2.0.87 đồng bộ `package.json`, `Cargo.toml`, `tauri.conf.json`, `Cargo.lock`, `package-lock.json`; xoá `src-tauri/Cargo.lock` (bản trùng cũ, workspace root lock mới là bản có hiệu lực).
10. **README template + AGENTS lỗi thời** — viết lại README (prereq, dev/build/release, test), cập nhật AGENTS (Vite 6, modal AI đang dùng, cảnh báo build prerequisite).

### Chưa sửa — cần quyết định/đầu tư thêm

- **[P1] `/pipeline/run-frame` không tồn tại**: "Chạy khung này"/Ctrl+Enter luôn 404 (không có route HTTP, không có mapping adapter). Cần thiết kế chạy 1 frame trong `jobs.rs` (hiện chỉ có `start_frame_index` chạy từ frame đó đến hết) hoặc tạm ẩn/đổi phím tắt.
- **[P1] Credentials hard-code**: `sk-sp-unlimited-master-key` + endpoint hub/LAN (`hub.maika.sbs`, `192.168.1.117:18080`) nằm trong bundle Rust lẫn TS. Nếu key còn hiệu lực phải rotate ngay; lý tưởng là bắt buộc người dùng nhập, lưu OS keychain/env, bỏ special-case tự chèn key.
- **[P1] Clone sạch/CI không build được**: `tauri.conf.json` bundle `bin/*` + `bin/mk-ocr-worker/**` nhưng `src-tauri/bin/` bị gitignore; `tauri-build` exit 1 khi glob không khớp (đã xác nhận trong source `tauri-build 2.7.1`/`tauri-utils 2.10.1`). README/AGENTS đã ghi prerequisite; cần thêm bước provisioning (script/CI) hoặc chuyển worker sang `externalBin`/tải runtime.

## 5. Phát hiện P2/P3 (khuyến nghị xử lý tiếp)

- **Settings**: ghi file không atomic (tmp+rename), parse lỗi → reset toàn bộ settings (mất API key/providers) không cảnh báo; thêm `#[serde(default)]` cấp struct; tránh lost-update khi 2 cửa sổ cùng lưu.
- **HTTP nội bộ**: bỏ Origin `:5173` không dùng; `/auth/token` chỉ chặn bằng Origin (spoofable bởi tiến trình local); token lộ qua query string; `/assets/*` đọc nguyên file vào RAM (MP4 lớn), không hỗ trợ Range, chấp nhận absolute path (cần allowlist + canonicalize).
- **Runtime**: CPU/IO nặng chạy trực tiếp trên async runtime (decode/scale ảnh, ffmpeg `.status()`); tiến trình ffmpeg có thể mồ côi khi đóng app (taskkill fire-and-forget, đa số PID không đăng ký).
- **Ổn định**: `.expect` khi mở story DB, `SystemTime` unwrap, `.lock().unwrap()` → panic dây chuyền khi poison; job id trả trước khi đăng ký; Scene id dùng timestamp ms dễ trùng; cancellation trả `Ok` thay vì tín hiệu riêng.
- **Test/CI**: test tích hợp dùng path máy cá nhân, ép encoder Intel QSV, chỉ chạy `cargo test --lib` trên CI; test crop mới mang tính tautology; thiếu contract test cho route/payload.
- **Licensing/release**: model LaMa không pin URL/hash, không nằm trong third-party notices; ffmpeg GPL/LGPL redistribution chưa kèm license; GIF overlay chưa rõ nguồn; chưa có release/bundle CI; `tools/ocr_worker.py` ghi đè ảnh gốc không atomic; scraper + artifact 3.7MB (`scripts/all_chapters_*.json`) và path `G:\My Drive` còn trong repo.
- **Dead code/docs**: `EditorAISettingsModal.tsx` (507 dòng, không được import), `src/App.css`, `useCropAutoScroll`, `tauriClient` trùng type; `docs/plans/2026-09-23-ai-crop-two-tier-design.md` mô tả feature đã xoá; token Handjet bị override bởi IBM Plex Sans; CSS import trùng lặp; blur/bo góc còn sót trong CSS feature.

## 6. Thứ tự ưu tiên trước khi phát hành 2.0.87

1. Rotate key hub + bỏ credentials mặc định (hoặc xác nhận đây là key công khai có chủ đích).
2. Implement hoặc vô hiệu hoá `/pipeline/run-frame`; thêm contract test route ↔ adapter ↔ handler.
3. Provisioning sidecar (script/CI) + `cargo test` integration với fixture tự sinh.
4. Settings atomic + `#[serde(default)]`; giới hạn `/assets` theo allowlist; stream + Range.
5. Dọn dead code/docs, bổ sung license notice, thêm CI version-check.

## 7. Cách chạy lại kiểm chứng

```powershell
npx tsc --noEmit
npm test
npm run build
cargo check --manifest-path src-tauri/Cargo.toml --all-targets
cargo test --manifest-path src-tauri/Cargo.toml --lib
```
