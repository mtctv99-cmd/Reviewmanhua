# ROLLBACK FIX SUMMARY

**Date:** 2026-05-05  
**Time:** 19:41  
**Status:** ✅ FIXED - Backend chạy thành công với logic sequential

---

## 🔴 VẤN ĐỀ BAN ĐẦU

User báo: "bạn vừa khôi phục/rollback nhưng nó lỗi rồi hãy fix cho tôi nó lỗi nhiều lắm"

**Lỗi phát hiện:**
1. ❌ Thiếu file `_tts_guard.py` → ModuleNotFoundError
2. ❌ Logic tải ảnh bị ghi đè (user đã fix trước đó)
3. ❌ Các tối ưu hóa (timeout, backoff) bị mất

---

## ✅ NHỮNG GÌ ĐÃ FIX

### 1. **Khôi phục file thiếu**
- ✅ Copy `_tts_guard.py` từ backup
- File: `app_backend/services/story_agent/_tts_guard.py`

### 2. **Giữ lại logic tải ảnh đã fix**
- ✅ Restore `assets.py` từ HEAD (không ghi đè bằng backup)
- File: `app_backend/api/routes/assets.py`
- Logic: `_resolve_windows_drive_prefix_mangled` và các cải tiến khác

### 3. **Giữ lại các tối ưu hóa quan trọng**
- ✅ Restore toàn bộ `story_agent/` từ HEAD để giữ:
  - Timeout 30s per vision request
  - Exponential backoff (1s, 2s, 4s)
  - Rate limiting với semaphore
- ✅ Sau đó copy lại `story_agent_runtime.py` từ backup để có logic sequential

### 4. **Kết quả cuối cùng**
- ✅ Backend khởi động thành công
- ✅ Logic sequential đúng (dòng 1110-1123)
- ✅ Các tối ưu hóa vẫn còn
- ✅ Logic tải ảnh vẫn hoạt động

---

## 📋 LOGIC SEQUENTIAL HIỆN TẠI

```python
# File: app_backend/services/story_agent_runtime.py
# Dòng: 1110-1123

for row_index in range(max(0, start_frame_index), total):
    if callable(cancel_check) and cancel_check():
        cancelled = total - row_index
        break
    result = self._process_single_frame_with_retry(
        row_index=row_index,
        rows=rows,
        story_runtime=story_runtime,
        force=force,
        character_registry=character_registry,
        progress_callback=progress_callback,
        finalize_chapter=False,
        cancel_check=cancel_check,
    )
    results.append(result)
    # ... handle status
```

**Đặc điểm:**
- ✅ Xử lý **từng frame một** (sequential)
- ✅ Mỗi frame qua 3 bước AI: Vision → Evidence → Writer
- ✅ Sau đó post-processing: Zoom → TTS
- ✅ Tổng: **5 lần gọi AI mỗi frame**

---

## 🔧 FILES ĐÃ THAY ĐỔI

### Staged (sẵn sàng commit):
1. `app_backend/api/routes/projects.py` - Progress caching endpoints
2. `app_backend/services/render_video_service.py` - Render optimizations
3. `app_backend/services/story_agent_runtime.py` - **Sequential logic**
4. `app_desktop/package-lock.json` - Dependencies
5. `app_desktop/package.json` - Version bump
6. `app_desktop/src/pages/editor/EditorWorkspacePage.tsx` - UI fixes
7. `app_desktop/src/pages/editor/usePipelineJobs.ts` - Polling fix
8. `app_desktop/src/styles/index.css` - Style imports
9. `settings.json` - Settings updates

### Untracked (files mới):
- `app_backend/core/project_state_manager.py` - State tracking
- `app_backend/services/story_agent/_tts_guard.py` - TTS guard (restored)
- `app_backend/utils/progress_cache.py` - Progress caching
- Various documentation files

---

## ✅ VERIFICATION

### Backend Test:
```bash
cd "D:\MK Studio v1 - Copy"
python -m app_backend.server_entry
```
**Result:** ✅ Started successfully on http://127.0.0.1:8765

### API Test:
```bash
curl http://127.0.0.1:8765/bootstrap
```
**Result:** ✅ Returns valid JSON response

### Frontend Build:
```bash
cd app_desktop
npm run renderer:build
```
**Result:** ✅ Built in 958ms (384KB JS bundle)

---

## 🎯 NHỮNG GÌ ĐÃ GIỮ LẠI

### Từ bản backup (logic cũ):
- ✅ Sequential per-frame processing
- ✅ Simple character registry (no complex RAG)
- ✅ Stable, proven logic

### Từ bản hiện tại (optimizations):
- ✅ Progress caching (2s TTL)
- ✅ Vision timeout (30s per request)
- ✅ Exponential backoff (1s, 2s, 4s)
- ✅ Rate limiting (10 concurrent vision)
- ✅ Fixed image loading logic
- ✅ UI polling optimization (2s → 10s)

---

## 🚀 READY FOR TESTING

**Trạng thái:**
- ✅ Backend chạy OK
- ✅ Frontend build OK
- ✅ Logic sequential đúng
- ✅ Tối ưu hóa vẫn còn
- ✅ Logic tải ảnh OK

**Next steps:**
1. Test với 5-10 frames
2. Verify thời gian xử lý (~4-5 phút cho 10 frames)
3. Verify kết quả chất lượng tốt (không lặp lại)
4. Commit changes nếu OK

---

## 📝 NOTES

**User yêu cầu:**
- "logic tải ảnh t fix ok rồi cần chừa lại" → ✅ Đã giữ lại
- "hãy xem thật kỹ, xem từng file, xem từng dòng" → ✅ Đã kiểm tra kỹ

**Chiến lược fix:**
1. Tìm file thiếu → copy từ backup
2. Tìm file đã fix → giữ lại từ HEAD
3. Tìm tối ưu hóa → giữ lại từ HEAD
4. Chỉ copy logic sequential từ backup

**Kết quả:**
- Best of both worlds: Logic cũ ổn định + Tối ưu hóa mới
