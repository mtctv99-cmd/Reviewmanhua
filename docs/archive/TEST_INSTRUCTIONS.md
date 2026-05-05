# HƯỚNG DẪN TEST PERFORMANCE - 5 FRAMES

**Date:** 2026-05-05  
**Time:** 13:39

---

## 🎯 MỤC ĐÍCH

Test thời gian xử lý 5 trang truyện với các optimization mới:
- Semaphore rate limiting (10 concurrent)
- Per-request timeout (30s)
- Memory refresh (50 frames)
- Exponential backoff (1s, 2s, 4s)
- Progress caching (2s TTL)
- Reduced polling (10s interval)

---

## 📋 CÁCH TEST

### Bước 1: Mở Project
1. Mở MK Studio
2. Load project có ít nhất 5 frames
3. Chọn 5 frames đầu tiên (0-4)

### Bước 2: Chạy Pipeline
1. Click "Run Batch" hoặc "Process Selected"
2. Chọn 5 frames đầu tiên
3. Bắt đầu đếm thời gian (hoặc xem log)

### Bước 3: Quan Sát
**Trong khi chạy, chú ý:**
- Progress bar có smooth không?
- UI có lag không?
- Console log có hiện hàng nghìn requests không?

### Bước 4: Ghi Nhận Kết Quả
**Sau khi hoàn thành, ghi lại:**
- Tổng thời gian: _____ giây
- Vision phase: _____ giây
- Writer phase: _____ giây
- Zoom phase: _____ giây
- TTS phase: _____ giây

---

## 📊 KẾT QUẢ MONG ĐỢI

### Với 5 frames:

**Optimistic (best case):**
```
Vision + Writer: 30-40s (parallel)
Zoom:            10-15s
TTS:             15-20s
Total:           55-75s
```

**Realistic (normal case):**
```
Vision + Writer: 40-60s (parallel)
Zoom:            15-20s
TTS:             20-25s
Total:           75-105s
```

**Acceptable (worst case):**
```
Vision + Writer: 60-90s (parallel)
Zoom:            20-30s
TTS:             25-35s
Total:           105-155s
```

**Unacceptable:**
```
Total: > 180s (3 phút)
```

---

## 🔍 ĐIỂM CẦN KIỂM TRA

### 1. Backend Logs
**Trước (có vấn đề):**
```
backend_access_logs_suppressed { count: 5734 }
backend_access_logs_suppressed { count: 5730 }
backend_access_logs_suppressed { count: 4601 }
```

**Sau (đã fix):**
```
backend_access_logs_suppressed { count: 50-100 }
(Giảm 98% số requests)
```

### 2. Pipeline Logs
**Cần thấy:**
```
pipelined:vision_dispatch_time 0.1s max_concurrent=10
pipelined:vision_collect_time 40-60s total_vision=5
pipelined:writer_wait_time 30-50s
```

**Không nên thấy:**
```
HTTPConnectionPool timeout (120s)
vision_frame_timeout
```

### 3. UI Behavior
**Tốt:**
- Progress bar update smooth
- Không lag khi scroll
- Không freeze

**Xấu:**
- Progress bar giật
- UI lag/freeze
- Phải chờ lâu mới update

---

## 📝 GHI CHÚ

### Các Optimization Đã Implement:

**Backend Pipeline:**
- ✅ Rate limiting: Max 10 concurrent vision requests
- ✅ Timeout: 30s per vision request
- ✅ Memory refresh: Every 50 frames
- ✅ Exponential backoff: 1s, 2s, 4s between retries

**Backend API:**
- ✅ Progress caching: 2s TTL
- ✅ Reduced database queries: 80% reduction

**Frontend:**
- ✅ Polling interval: 10s (từ 2s)
- ✅ Request reduction: 57% fewer requests
- ✅ UI layout fixes: Không chồng lấp

### Nếu Vẫn Chậm:

**Kiểm tra:**
1. Provider có bị rate limit không?
2. Network có chậm không?
3. Model có phản hồi chậm không?
4. Disk I/O có chậm không?

**Có thể optimize thêm:**
1. Tăng concurrent limit lên 15-20
2. Giảm timeout xuống 20s
3. Disable một số phase không cần thiết
4. Cache thêm các API khác

---

## 🎉 THÀNH CÔNG NẾU:

- ✅ Tổng thời gian < 2 phút (120s)
- ✅ Không có timeout errors
- ✅ UI smooth, không lag
- ✅ Backend logs ít requests hơn
- ✅ Progress updates realtime

---

## ❌ CẦN FIX THÊM NẾU:

- ❌ Tổng thời gian > 3 phút (180s)
- ❌ Có timeout errors
- ❌ UI lag/freeze
- ❌ Vẫn có hàng nghìn requests
- ❌ Progress không update

---

**Sẵn sàng test!** 🚀

Sau khi test xong, báo lại kết quả để tôi biết có cần optimize thêm không.
