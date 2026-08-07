#!/usr/bin/env python3
"""Phân tích toàn diện project .mk — phát hiện lỗi narration gọi sai nhân vật/xưng hô."""
import json
import sqlite3
import re
import sys
import os
from collections import defaultdict

# Force UTF-8 output
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

PROJECT_PATH = "D:/OneDrive - MSFT/1. Manhwa/Luân Hồi Của Bất Tử Vương/project/Luân_hồi_1-50.mk"
DB_PATH = "D:/MK Studio v1 - Copy/data/story_context/story_context.db"

# Vietnamese pronouns for detection
VN_PRONOUNS = {"hắn", "hắn ta", "hấn", "y", "gã", "lão", "ả", "thị",
               "cô ta", "anh ta", "cậu ta", "cô ấy", "anh ấy",
               "nó", "chúng nó", "chúng", "tên", "kẻ", "thằng",
               "người", "người đàn ông", "người phụ nữ",
               "cô", "anh", "chú", "bác", "ông", "bà", "mụ"}

# ====== LOAD PROJECT ======
print("=== Loading project ===", flush=True)
with open(PROJECT_PATH, "r", encoding="utf-8") as f:
    proj = json.load(f)

rows = proj.get("data", [])
settings = proj.get("settings", {})
pipeline_cfg = settings.get("pipeline", {})
frames_state = pipeline_cfg.get("frames", {})
generator = pipeline_cfg.get("generator", {})
story_bible = generator.get("story_bible", {})
story_id = settings.get("story", {}).get("story_id", "")
story_name = settings.get("story", {}).get("story_name", "")
xung_ho = story_bible.get("xung_ho_policy", {})

print(f"Story: {story_name} (id={story_id})", flush=True)
print(f"Frames: {len(rows)}, Pipeline states: {len(frames_state)}", flush=True)

# ====== LOAD CHARACTER BIBLE ======
print("\n=== Character Bible ===", flush=True)
bible = {}
if os.path.exists(DB_PATH):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    cur = db.cursor()
    cur.execute("""
        SELECT character_id, canonical_name, role, aliases, confidence,
               appearance_summary, speech_style, relationship_notes
        FROM characters
        WHERE story_id = ?
        ORDER BY CAST(character_id AS INTEGER) ASC
    """, (story_id,))
    chars = cur.fetchall()
    for c in chars:
        cid = c["character_id"]
        raw_aliases = c["aliases"]
        if isinstance(raw_aliases, str):
            try:
                aliases = json.loads(raw_aliases)
            except (json.JSONDecodeError, ValueError):
                aliases = [raw_aliases] if raw_aliases.strip() else []
        else:
            aliases = list(raw_aliases) if raw_aliases else []
        bible[cid] = {
            "canonical_name": c["canonical_name"],
            "aliases": aliases,
            "role": c["role"] or "",
            "confidence": c["confidence"] or 1.0,
            "appearance": c["appearance_summary"] or "",
            "speech_style": c["speech_style"] or "",
            "relationship_notes": c["relationship_notes"] or "",
        }
    for cid, info in sorted(bible.items()):
        print(f"  [{cid[:8]}] {info['canonical_name']} ({info['role']}) aliases={info['aliases']}", flush=True)

    # Check stories table for profile info
    cur.execute("SELECT story_id, story_name FROM stories WHERE story_id=?", (story_id,))
    s = cur.fetchone()
    if s:
        print(f"  Story record: {s['story_name']}", flush=True)
    db.close()
else:
    print("  DB not found", flush=True)

# Build lookup: name -> character ID
all_char_names = set()  # all canonical + aliases
name_to_id = {}
for cid, info in bible.items():
    cn = info["canonical_name"].strip()
    if cn:
        cn_lower = cn.lower()
        all_char_names.add(cn_lower)
        if cn_lower not in name_to_id:
            name_to_id[cn_lower] = cid
    for a in info["aliases"]:
        a_clean = a.strip().lower()
        if a_clean and len(a_clean) > 1:
            all_char_names.add(a_clean)
            if a_clean not in name_to_id:
                name_to_id[a_clean] = cid

# ====== BUILD FRAME DATA ======
print("\n=== Building frame data ===", flush=True)
frame_data = []
total = len(rows)

for idx, row in enumerate(rows):
    if not isinstance(row, list) or len(row) < 3:
        continue
    img = row[0] or ""
    text = row[2] or ""
    text_export = row[3] or ""
    fs = frames_state.get(str(idx), {})

    narration = fs.get("narration_text") or text or ""
    visual_event = fs.get("visual_event", "")
    characters_visible = fs.get("characters_visible") or ""
    scene_id = fs.get("scene_id", "")
    scene_purpose = fs.get("scene_purpose", "")
    emotion = fs.get("emotion", "")
    ocr_raw = fs.get("ocr_raw_typed") or []

    ocr_texts = []
    if isinstance(ocr_raw, list):
        for o in ocr_raw:
            if isinstance(o, dict):
                ocr_texts.append(o.get("text", ""))
    if text_export:
        ocr_texts.append(text_export)

    frame_data.append({
        "idx": idx,
        "narration": narration,
        "visual_event": visual_event,
        "characters_visible": characters_visible,
        "scene_id": scene_id,
        "scene_purpose": scene_purpose,
        "emotion": emotion,
        "ocr_texts": ocr_texts,
    })

# ====== ANALYSIS ======
print("\n" + "=" * 80, flush=True)
print("PHÂN TÍCH TOÀN DIỆN - 3287 FRAMES", flush=True)
print("=" * 80, flush=True)

issues = []
by_type = defaultdict(list)

# --- A0: ID leak check ---
print("\n--- A0: ID Leak trong narration ---", flush=True)
for f in frame_data:
    if not f["narration"]:
        continue
    nl = f["narration"].lower()
    m = re.search(r'\b(character|legacy)[_\s]\d+\b', nl)
    if m:
        issues.append({
            "frame": f["idx"], "scene": f["scene_id"],
            "type": "ID_LEAK",
            "detail": f"Narration chứa raw ID: '{m.group()}' — leaked từ bible inject vào prompt",
            "narration": f["narration"][:200],
        })
        by_type["ID_LEAK"].append(f["idx"])

if by_type.get("ID_LEAK"):
    for i in issues:
        if i["type"] == "ID_LEAK":
            print(f"  F{i['frame']}: {i['detail']}", flush=True)
else:
    print("  Không phát hiện ID leak", flush=True)

# --- A1: Narrations với từ xưng hô generic không có characters_visible ---
print("\n--- A1: Characters_visible tracking ---", flush=True)
with_vis = sum(1 for f in frame_data if f["characters_visible"])
print(f"  Frames có characters_visible: {with_vis}/{total}", flush=True)

# --- A2: Pronoun repetition across consecutive frames within same scene ---
print("\n--- A2: Pronoun lặp đầu câu trong cùng scene ---", flush=True)
scenes = defaultdict(list)
for f in frame_data:
    scenes[f["scene_id"]].append(f)

pronoun_repeat_count = 0
for sid, frames_in_scene in sorted(scenes.items(), key=lambda x: x[0] if x[0] else ""):
    if len(frames_in_scene) < 3:
        continue
    prev_pronouns = set()
    for f in frames_in_scene:
        if not f["narration"]:
            prev_pronouns = set()
            continue
        first_words = " ".join(f["narration"].lower().split()[:4])
        cur = set()
        for p in VN_PRONOUNS:
            if p in first_words:
                cur.add(p)
        overlap = prev_pronouns & cur
        if overlap:
            idx_list = [x["idx"] for x in frames_in_scene]
            pronoun_repeat_count += 1
            if pronoun_repeat_count <= 20:
                issues.append({
                    "frame": f["idx"], "scene": sid,
                    "type": "PRONOUN_REPEAT",
                    "detail": f"Mở đầu '{f['narration'][:60]}...' — pronoun {overlap} lặp frame trước trong scene {sid}",
                    "narration": f["narration"][:200],
                })
                by_type["PRONOUN_REPEAT"].append(f["idx"])
        prev_pronouns = cur

print(f"  Pronoun lặp đầu câu: {pronoun_repeat_count} occurrences", flush=True)

# --- A3: Canonical name detection in narration ---
print("\n--- A3: Gọi canonical name trong narration ---", flush=True)
full_name_frames = []
for f in frame_data:
    if not f["narration"]:
        continue
    nl = f["narration"].lower()
    found_names = []
    for name, cid in name_to_id.items():
        if name in nl and len(name) > 2:
            found_names.append((name, bible[cid]["canonical_name"]))
    if found_names:
        full_name_frames.append((f["idx"], found_names, f["narration"][:100]))
        for name, cn in found_names:
            issues.append({
                "frame": f["idx"], "scene": f["scene_id"],
                "type": "NAME_USAGE",
                "detail": f"Narration gọi '{cn}' (alias '{name}')",
                "narration": f["narration"][:200],
            })
            by_type["NAME_USAGE"].append(f["idx"])

print(f"  Frames gọi canonical name: {len(full_name_frames)}/{total}", flush=True)

# --- A4: "Bất Tử Vương" usage ---
print("\n--- A4: Title 'Bất Tử Vương' usage ---", flush=True)
btv_count = sum(1 for f in frame_data if f["narration"] and "bất tử vương" in f["narration"].lower())
print(f"  Số frame dùng 'Bất Tử Vương': {btv_count}", flush=True)

# --- A5: OCR chứa name nhưng characters_visible không có ---
print("\n--- A5: OCR có canonical name nhưng characters_visible thiếu ---", flush=True)
ocr_mismatch_count = 0
for f in frame_data:
    if f["idx"] > 500:
        break
    ocr_joined = " ".join(f["ocr_texts"]).lower()
    vis = f.get("characters_visible", "") or ""
    for name, cid in name_to_id.items():
        if name in ocr_joined and cid not in vis and len(name) > 2:
            ocr_mismatch_count += 1
            if ocr_mismatch_count <= 10:
                issues.append({
                    "frame": f["idx"], "scene": f["scene_id"],
                    "type": "OCR_VIS_MISMATCH",
                    "detail": f"OCR chứa '{name}' (CID {cid[:8]}) nhưng characters_visible không có — có thể vision frame không detect nhân vật",
                    "narration": f["narration"][:150] if f["narration"] else "(no narration)",
                })
                by_type["OCR_VIS_MISMATCH"].append(f["idx"])
print(f"  OCR/vis mismatch trong 500 frame đầu: {ocr_mismatch_count}", flush=True)

# --- A6: "hắn" everywhere — protagonist reference consistency ---
print("\n--- A6: 'hắn' reference frequency (protagonist tracking) ---", flush=True)
han_count = 0
no_han_but_has_name = 0
for f in frame_data:
    if not f["narration"]:
        continue
    if "hắn" in f["narration"].lower():
        han_count += 1
    elif any(name in f["narration"].lower() for name in ["kang", "tae", "hyun", "dần", "thành", "griffin"]):
        no_han_but_has_name += 1

print(f"  Frames dùng 'hắn': {han_count}/{total}", flush=True)
print(f"  Frames gọi tên thật mà không dùng 'hắn': {no_han_but_has_name}", flush=True)

# --- A7: Scene-purpose analysis ---
print("\n--- A7: Phân phối scene_purpose ---", flush=True)
purpose_count = defaultdict(int)
for f in frame_data:
    p = f["scene_purpose"] or "(none)"
    purpose_count[p] += 1
for p, c in sorted(purpose_count.items(), key=lambda x: -x[1]):
    print(f"  {p}: {c}", flush=True)

# --- A8: Characters_visible phân bố ---
print("\n--- A8: Characters_visible phân bố (top values) ---", flush=True)
vis_count = defaultdict(int)
for f in frame_data:
    v = f["characters_visible"] or "(empty)"
    vis_key = str(v)
vis_count[vis_key] += 1
for v, c in sorted(vis_count.items(), key=lambda x: -x[1])[:20]:
    print(f"  '{v}': {c} frames", flush=True)

# ====== OUTPUT: Full narration dump per scene ======
print("\n\n" + "=" * 80, flush=True)
print("FULL NARRATION DUMP PER SCENE", flush=True)
print("=" * 80, flush=True)

for sid in sorted(scenes.keys(), key=lambda x: x or ""):
    if not sid:
        continue
    frames_in_scene = scenes[sid]
    if not any(f["narration"] for f in frames_in_scene):
        continue
    print(f"\n--- Scene: {sid} ({len(frames_in_scene)} frames) ---", flush=True)
    for f in frames_in_scene:
        vis = f["characters_visible"] or ""
        purpose = f["scene_purpose"] or ""
        if f["narration"]:
            print(f"  F{f['idx']:>4}|{purpose}|{vis}|{f['narration']}", flush=True)

# ====== ISSUES REPORT ======
print("\n\n" + "=" * 80, flush=True)
print("ISSUES DETECTED", flush=True)
print("=" * 80, flush=True)

for type_name in sorted(by_type.keys()):
    print(f"\n  [{type_name}] {len(by_type[type_name])} occurrences", flush=True)

print(f"\nTOTAL ISSUES: {len(issues)}", flush=True)

# ====== SUMMARY ======
print("\n\n" + "=" * 80, flush=True)
print("SUMMARY", flush=True)
print("=" * 80, flush=True)
print(f"  Total frames: {total}", flush=True)
print(f"  Frames with narration: {sum(1 for f in frame_data if f['narration'])}", flush=True)
print(f"  Characters in bible: {len(bible)}", flush=True)
for cid, info in sorted(bible.items()):
    print(f"    {info['canonical_name']} ({info['role']})", flush=True)
print(f"  Frames using canonical names: {len(full_name_frames)}", flush=True)
print(f"  Frames using 'hắn': {han_count}", flush=True)
print(f"  Frames with characters_visible: {with_vis}/{total} ({100*with_vis//total if total else 0}%)", flush=True)
print(f"  ID leak: {len(by_type.get('ID_LEAK', []))}", flush=True)
print(f"  Pronoun repeat: {pronoun_repeat_count}", flush=True)
