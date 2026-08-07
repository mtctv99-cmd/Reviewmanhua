#!/usr/bin/env python3
"""Phân tích sâu — tìm lỗi gọi sai tên/xưng hô cụ thể."""
import json
import re
import sys
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')

PROJECT_PATH = "D:/OneDrive - MSFT/1. Manhwa/Luân Hồi Của Bất Tử Vương/project/Luân_hồi_1-50.mk"

with open(PROJECT_PATH, "r", encoding="utf-8") as f:
    proj = json.load(f)

rows = proj.get("data", [])
frames_state = proj.get("settings", {}).get("pipeline", {}).get("frames", {})

# ===== Xây frame data =====
frames = []
for idx, row in enumerate(rows):
    if not isinstance(row, list) or len(row) < 3:
        continue
    fs = frames_state.get(str(idx), {})
    frames.append({
        "idx": idx,
        "narration": fs.get("narration_text") or row[2] or "",
        "visual": fs.get("visual_event", ""),
        "chars_vis": fs.get("characters_visible") or "",
        "scene": fs.get("scene_id", ""),
        "purpose": fs.get("scene_purpose", ""),
        "emotion": fs.get("emotion", ""),
    })

print(f"Phân tích {len(frames)} frames\n", flush=True)

# ===== 1. CHARACTER NAME INCONSISTENCY CHECK =====
# Xem tất cả canonical name xuất hiện trong narration
print("=" * 80, flush=True)
print("1. CÁC BIỂU HIỆN NHÂN VẬT TRONG NARRATION", flush=True)
print("=" * 80, flush=True)

# Check frame-by-frame for name usage
name_coverage = defaultdict(lambda: {"frames": [], "count": 0})

for f in frames:
    if not f["narration"]:
        continue
    n = f["narration"].lower()
    # Check for name-like patterns (capitalized or proper names)
    # Use regex to find words with first capital letter in the middle of sentence
    words = f["narration"].split()
    for w in words:
        w_clean = w.strip('",.!?;:()-[]{}""''')
        if not w_clean:
            continue
        # Detect proper names (Asian/English style)
        if (w_clean[0].isupper() and len(w_clean) > 2
            and not w_clean.startswith(("F", "S", "Scene", "Tôi", "Ta", "Ngài", "Người", "Chúng"))
            and not any(w_clean.lower() == p for p in ["hắn", "gã", "y", "lão", "nó", "thị", "ả"])):
            name_coverage[w_clean]["count"] += 1
            if len(name_coverage[w_clean]["frames"]) < 5:
                name_coverage[w_clean]["frames"].append(f["idx"])

print(f"Các proper name xuất hiện trong narration:\n", flush=True)
for name in sorted(name_coverage.keys(), key=lambda n: -name_coverage[n]["count"]):
    info = name_coverage[name]
    if info["count"] >= 2:
        print(f"  {name}: {info['count']} lần — frames: {info['frames'][:5]}", flush=True)

# ===== 2. CHARACTER VISIBLE ĐÃ GHI ĐÚNG BIBLE? =====
print("\n" + "=" * 80, flush=True)
print("2. CHARACTER VISIBLE KHỚP VỚI BIBLE?", flush=True)
print("=" * 80, flush=True)
vis_values = set()
vis_count = defaultdict(int)
for f in frames:
    v = f["chars_vis"]
    if v:
        for c in v.split(","):
            c = c.strip()
            if c:
                vis_values.add(c)
                vis_count[c] += 1
print(f"\nTất cả character IDs trong characters_visible:", flush=True)
for v in sorted(vis_values, key=lambda x: -vis_count[x]):
    print(f"  '{v}': {vis_count[v]} frames", flush=True)

# ===== 3. CÁC VẤN ĐỀ XƯNG HÔ =====
print("\n" + "=" * 80, flush=True)
print("3. NGHI VẤN GỌI SAI TÊN", flush=True)
print("=" * 80, flush=True)

# Collect all proper name mentions vs characters_visible
# If narration mentions name X but characters_visible doesn't have a matching character ID
# Key suspicion: narrator uses "hắn" quá generic — xem phân bố
suspect_frames = []
for f in frames:
    if not f["narration"]:
        continue
    n = f["narration"].lower()
    vis = f["chars_vis"].lower()

    suspects = []

    # Check xưng hô đầu câu lặp
    first_4 = " ".join(n.split()[:4])
    second_4 = " ".join(n.split()[2:6])

    # Check "hắn" ở đầu câu nhưng không có context
    if n.startswith("hắn ") or n.startswith("hắn,") or n.startswith("hắn."):
        suspects.append("mở đầu bằng 'hắn' thiếu context")

    # Check đại từ không rõ ràng
    for pronoun in ["gã", "y", "lão", "thị", "ả", "nó"]:
        if n.startswith(pronoun + " ") or n.startswith(pronoun + ","):
            suspects.append(f"mở đầu bằng '{pronoun}' generic")
            break

    if suspects:
        suspect_frames.append({
            "idx": f["idx"],
            "issues": suspects,
            "narration": f["narration"][:150],
            "chars_vis": f["chars_vis"] or "(empty)",
            "scene": f["scene"],
        })

print(f"\nFrames nghi vấn xưng hô: {len(suspect_frames)}\n", flush=True)
for sf in suspect_frames[:50]:
    print(f"  F{sf['idx']:>4}|vis={sf['chars_vis']}|{' | '.join(sf['issues'])}|{sf['narration']}", flush=True)

if len(suspect_frames) > 50:
    print(f"  ... và {len(suspect_frames)-50} frame khác", flush=True)

# ===== 4. NAME SWAPPING OR WRONG CONTEXT =====
print("\n" + "=" * 80, flush=True)
print("4. KIỂM TRA GỌI TÊN KHÔNG KHỚP CHARACTER VISIBLE", flush=True)
print("=" * 80, flush=True)

# Map: proper names in narration that don't appear in characters_visible for that frame
name_not_in_vis = defaultdict(int)
for f in frames:
    if not f["narration"]:
        continue
    vis_lower = f["chars_vis"].lower()
    words = f["narration"].split()
    for w in words:
        w_clean = w.strip('",.!?;:()-[]{}')
        if not w_clean or len(w_clean) <= 2:
            continue
        if w_clean[0].isupper() and w_clean.lower() not in vis_lower:
            name_not_in_vis[w_clean] += 1

print("Proper names xuất hiện trong narration KHÔNG khớp characters_visible:", flush=True)
for n in sorted(name_not_in_vis.keys(), key=lambda x: -name_not_in_vis[x]):
    if name_not_in_vis[n] >= 3 and n[0].isupper() and n.lower() not in {"tôi", "ta", "ngài", "người", "chúng", "bọn", "các", "họ", "ông", "bà", "cô", "anh", "chị", "chú", "bác", "vì", "từ", "qua", "với", "như", "khi", "sau", "trước", "trên", "dưới", "trong", "ngoài", "giữa", "cả", "rồi", "vẫn", "đã", "sẽ", "đang", "không", "có", "là", "phải", "chính", "ngay", "một", "những", "đến", "vào"}:
        print(f"  {n}: {name_not_in_vis[n]} frames", flush=True)

# ===== 5. SAMPLE FIRST 200 FRAMES NARRATIONS =====
print("\n" + "=" * 80, flush=True)
print("5. 100 FRAME ĐẦU — KIỂM TRA THỦ CÔNG", flush=True)
print("=" * 80, flush=True)
for f in frames[:100]:
    if f["narration"]:
        print(f"F{f['idx']:>4}|{f['chars_vis'] or '-':30s}|{f['narration'][:120]}", flush=True)

# ===== 6. NARRATION CHỈ CÓ "HẮN" =====
print("\n" + "=" * 80, flush=True)
print("6. FRAME CHỈ DÙNG 'HẮN' — THIẾU TÊN NHÂN VẬT CỤ THỂ", flush=True)
print("=" * 80, flush=True)
han_only = [f for f in frames if f["narration"] and re.search(r'\bhắn\b', f["narration"].lower()) and not any(name.lower() in f["narration"].lower() for name in ["kang tae", "dần thành", "griffin", "lưu", "hạo nhiên", "hồng viễn", "bất tử"])]
print(f"Frames chỉ dùng 'hắn' (không tên riêng): {len(han_only)}/{len(frames)}", flush=True)
for f in han_only[:30]:
    print(f"  F{f['idx']:>4}|{f['chars_vis'] or '-':30s}|{f['narration'][:120]}", flush=True)
if len(han_only) > 30:
    print(f"  ... và {len(han_only)-30} frame khác", flush=True)

print("\nHOÀN THÀNH", flush=True)
