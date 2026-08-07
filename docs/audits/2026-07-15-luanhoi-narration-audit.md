# Audit Narration: Luân Hồi Của Bất Tử Vương (frames 1-3287)

**Ngày:** 2026-07-15
**Project:** `D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\Luân_hồi_1-50.mk`
**Pipeline version:** story_agent_unified
**Generator style:** youtube_recap_unified
**Generator agent_role:** story_review_narrator

---

## Tổng quan

| Field | Value |
|---|---|
| Tổng frames | 3287 |
| Frames có narration | 3286 |
| Frames có characters_visible | 2972 (90%) |
| Characters trong bible | 3 |
| Pipeline | story_agent_unified |
| Nữa truyện | chương 1-50 |

## Character Bible (từ story_context.db)

| ID | Name | Role | Aliases |
|---|---|---|---|
| 79a634e7 | **Kang Tae-hyun** | Protagonist | Bất Tử Vương, Unknown Man |
| ad093511 | **Griffin Members** | Supporting | — |
| d5d78a49 | **Lưu Dần Thành** | Antagonist | — |

---

## Kết quả phân tích

### ✅ OK — Không có lỗi

| Hạng mục | Trạng thái |
|---|---|
| ID leak (`character_N`/`legacy_N` trong narration) | 0 frames — sạch |
| Pronoun lặp đầu câu trong cùng scene | 0 occurrences |
| "Bất Tử Vương" dùng đúng | 2 frames, đúng context chính |
| Gọi sai canonical name rõ ràng | Không phát hiện |

### ✅ Gọi nhân vật chính — khá nhất quán

- **Kang Tae-hyun** xuất hiện 305 lần trong narration — thường ở đầu scene mới hoặc khi cần giới thiệu lại
- **"hắn"** dùng 644 frames — đại từ generic cho nam protagonist, nhất quán
- Lưu Dần Thành xuất hiện 69 lần — đúng vai trò antagonist
- Griffin Members chỉ xuất hiện khi gọi group

### ⚠️ Vấn đề tiềm ẩn

#### 1. "hắn" ambiguous — 644 frames dùng nhưng characters_visible đa dạng

Nhiều frame characters_visible ghi nhiều nhân vật khác nhau (Lưu Hạo Nhiên, Quách Vân Sơn, Giang Tiêu Đầu...) nhưng narration chỉ dùng "hắn". Người đọc khó phân biệt ai đang hành động nếu chỉ dựa vào narration.

**Mẫu:**
```
F991|Lưu Hạo Nhiên, Quách Vân Sơn, Giang Tiêu Đầu| gã càng điên tiết...
F997|Quách Vân Sơn| Hắn nở nụ cười nham hiểm...
F998|Lưu Hạo Nhiên| hắn đờ đẫn gật đầu...
```

Trong cùng scene, "hắn" trỏ Lưu Hạo Nhiên ở F998, nhưng trỏ Quách Vân Sơn ở F997 — đúng ngữ cảnh nhưng script không có instruction rõ ràng.

#### 2. Character "Hồng Viễn" không trong bible

Frame 977-985: characters_visible = `['Hồng Viễn']` hoặc `['Hồng Viễn', 'Unknown Female Assassin']`. Trong bible chỉ có 3 characters: Kang Tae-hyun, Griffin Members, Lưu Dần Thành — "Hồng Viễn" (còn gọi là Lưu Hồng Viễn) không hề được đăng ký. Vision tự detect ra nhưng prompt Writer không biết đây là alias của ai.

**Mẫu:**
```
F977|Hồng Viễn| Đường kiếm xé gió, Hồng Viễn dứt khoát dùng tay đâm thẳng...
F978|Hồng Viễn| hắn khẽ mỉm cười đầy đắc ý...
F979|Hồng Viễn, Unknown Female Assassin| hắn gí ngón tay...
```

#### 3. characters_visible chỉ có alias thô ("Unknown Man", "Unknown Man 1")

Nhiều frame có characters_visible dạng `['Unknown Man']`, `['Unknown Man 1', 'Unknown Man 2']`, `['Unknown Character']`, `['Unknown Masked Man']` — vision detect được có nhân vật nhưng không mapping được vào bible. Dẫn đến narration chỉ dùng đại từ generic hoặc mô tả chung.

```
F935|Unknown Masked Man| Chát! Hắn vung tay gạt phăng...
F937|Unknown Masked Man| tên sát thủ trợn tròn mắt kinh hoàng...
```

=> **315 frames** characters_visible chỉ chứa "Unknown*" — vision không match được nhân vật.

#### 4. Thiếu đồng bộ giữa OCR name và characters_visible

Trong 500 frame đầu, 3 occurrences OCR chứa tên nhân vật nhưng characters_visible không có — vision không detect được character dù OCR đọc được tên.

### 🟢 Tổng kết chất lượng

**Không có lỗi sai tên rõ ràng.** Pipeline story_agent_unified với youtube_recap_unified style hoạt động ổn — narration gọi tên nhân vật chính chính xác, không có trường hợp sai người như "gọi Lưu Dần Thành thành Kang Tae-hyun" v.v.

**Các hạn chế:**
1. **Characters_visible không mapping hết** — 90% frames có characters_visible nhưng 315/2972 chỉ chứa "Unknown*"
2. **Character bible thiếu nhiều nhân vật phụ** — chỉ có 3 entries, trong khi truyện có hơn 20 nhân vật phụ quan trọng (Lưu Hạo Nhiên, Giang Tiêu Đầu, Lỗ Đại Hùng, Quách Vân Sơn, Hồng Viễn, Khâu Nam Sinh, v.v.)
3. **"hắn" generic** — 644 frames dùng "hắn" là phù hợp cho narration kiểu recap, nhưng khi trong cùng 1 frame có nhiều nhân vật nam, việc dùng "hắn" có thể gây mơ hồ

### Khuyến nghị

1. **Bổ sung character bible** — add các nhân vật phụ thường xuyên xuất hiện (đặc biệt Hồng Viễn/Lưu Hồng Viễn)
2. **Không cần chạy lại pipeline** — không có lỗi sai tên critical

---
*Audit tool: scripts/analyze_project.py + analyze_part2.py*
