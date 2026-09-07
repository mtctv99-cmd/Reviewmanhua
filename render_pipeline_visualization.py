import os
import json
import cv2
import numpy as np

def load_cv2_image_unicode(path):
    with open(path, "rb") as f:
        bytes_data = bytearray(f.read())
    nparr = np.asarray(bytes_data, dtype=np.uint8)
    return cv2.imdecode(nparr, cv2.IMREAD_COLOR)

def save_cv2_image_unicode(path, img):
    ext = os.path.splitext(path)[1]
    ret, buf = cv2.imencode(ext, img)
    if ret:
        with open(path, "wb") as f:
            f.write(buf)

input_dir = r"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\image\51-100"
out_dir = r"C:\MK_Studio\Cropped\test_onepass_pipeline"
res_path = os.path.join(out_dir, "pipeline_raw_results.json")

with open(res_path, "r", encoding="utf-8") as f:
    chunks = json.load(f)

# Load full 20 slices
slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)
full_h, full_w = full_webtoon.shape[:2]

# 1. Candidate cuts
raw_cuts = []
raw_excluded = []
raw_watermarks = []

for c in chunks:
    sy = c["global_start_y"]
    h = c["height"]
    ai = c["ai_result"]
    for cut in ai.get("candidate_cuts", []):
        gy = sy + int(h * cut["pct"] / 100.0)
        raw_cuts.append({"global_y": gy, "conf": cut.get("confidence", 0.9), "reason": cut.get("reason", "")})
    for ex in ai.get("excluded_regions", []):
        gsy = sy + int(h * ex["start_pct"] / 100.0)
        gey = sy + int(h * ex["end_pct"] / 100.0)
        raw_excluded.append({"start_y": gsy, "end_y": gey, "reason": ex.get("reason", "")})
    for wm in ai.get("watermarks", []):
        b = wm["box_2d"]
        ymin = sy + int(h * b[0] / 1000.0)
        xmin = int(full_w * b[1] / 1000.0)
        ymax = sy + int(h * b[2] / 1000.0)
        xmax = int(full_w * b[3] / 1000.0)
        raw_watermarks.append({"box": [ymin, xmin, ymax, xmax], "label": wm.get("label", "watermark")})

# Snap & Deduplicate cuts
def find_geometric_gutter(img, y_target, search_radius=50):
    y_min = max(0, y_target - search_radius)
    y_max = min(img.shape[0], y_target + search_radius)
    gray = cv2.cvtColor(img[y_min:y_max, :], cv2.COLOR_BGR2GRAY)
    row_vars = np.var(gray, axis=1)
    best_offset = 0
    best_score = float("inf")
    for idx, var in enumerate(row_vars):
        dist = abs(idx - (y_target - y_min))
        score = var + dist * 0.4
        if score < best_score:
            best_score = score
            best_offset = idx
    return y_min + best_offset

snapped_cuts = []
for c in raw_cuts:
    sy = find_geometric_gutter(full_webtoon, c["global_y"])
    snapped_cuts.append({"snapped_y": sy, "conf": c["conf"], "reason": c["reason"]})

snapped_cuts.sort(key=lambda x: x["snapped_y"])
final_cuts = []
for c in snapped_cuts:
    if not final_cuts:
        final_cuts.append(c)
    elif abs(c["snapped_y"] - final_cuts[-1]["snapped_y"]) >= 80:
        final_cuts.append(c)

# Deduplicate Watermarks
def box_iou(b1, b2):
    y0, x0 = max(b1[0], b2[0]), max(b1[1], b2[1])
    y1, x1 = min(b1[2], b2[2]), min(b1[3], b2[3])
    if y1 <= y0 or x1 <= x0: return 0.0
    inter = (y1 - y0) * (x1 - x0)
    a1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
    a2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
    return inter / float(a1 + a2 - inter)

final_watermarks = []
for wm in raw_watermarks:
    b = wm["box"]
    merged = False
    for eb_item in final_watermarks:
        eb = eb_item["box"]
        cy1, cy2 = (b[0]+b[2])/2.0, (eb[0]+eb[2])/2.0
        cx1, cx2 = (b[1]+b[3])/2.0, (eb[1]+eb[3])/2.0
        if box_iou(b, eb) > 0.15 or (abs(cy1-cy2) < 50 and abs(cx1-cx2) < 60):
            eb[0] = min(b[0], eb[0])
            eb[1] = min(b[1], eb[1])
            eb[2] = max(b[2], eb[2])
            eb[3] = max(b[3], eb[3])
            merged = True
            break
    if not merged:
        final_watermarks.append(wm.copy())

# Render Full Comparison Strip
annotated = full_webtoon.copy()
cleaned = full_webtoon.copy()

# 1. Overlay Excluded (Red)
overlay = annotated.copy()
for ex in raw_excluded:
    y0, y1 = ex["start_y"], ex["end_y"]
    cv2.rectangle(overlay, (0, y0), (full_w, y1), (0, 0, 255), -1)
    cv2.putText(annotated, f"EXCLUDED: {ex['reason']}", (30, y0 + 50), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
cv2.addWeighted(overlay, 0.35, annotated, 0.65, 0, annotated)

# 2. Draw Candidate Cuts (Green lines)
for c in final_cuts:
    y = c["snapped_y"]
    cv2.line(annotated, (0, y), (full_w, y), (0, 255, 0), 4)
    cv2.putText(annotated, f"CUT y={y}px: {c['reason']}", (20, max(30, y - 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

# 3. Draw Watermarks & Clean
mask = np.zeros((full_h, full_w), dtype=np.uint8)
pad = 8
for wm in final_watermarks:
    ymin, xmin, ymax, xmax = wm["box"]
    cv2.rectangle(annotated, (xmin, ymin), (xmax, ymax), (0, 215, 255), 2)
    cv2.putText(annotated, wm["label"], (xmin, max(20, ymin - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 215, 255), 1)
    
    ply0 = max(0, ymin - pad)
    ply1 = min(full_h, ymax + pad)
    plx0 = max(0, xmin - pad)
    plx1 = min(full_w, xmax + pad)
    
    border = []
    if ply0 > 0: border.extend(cleaned[ply0-1, plx0:plx1].tolist())
    if ply1 < full_h: border.extend(cleaned[ply1, plx0:plx1].tolist())
    if plx0 > 0: border.extend(cleaned[ply0:ply1, plx0-1].tolist())
    if plx1 < full_w: border.extend(cleaned[ply0:ply1, plx1].tolist())
    
    if border:
        barr = np.array(border, dtype=np.float32)
        m = barr.mean(axis=0)
        v = np.mean(np.sum((barr - m)**2, axis=1))
        if v < 150.0:
            cleaned[ply0:ply1, plx0:plx1] = m.astype(np.uint8)
        else:
            mask[ply0:ply1, plx0:plx1] = 255
    else:
        mask[ply0:ply1, plx0:plx1] = 255

if np.any(mask > 0):
    cleaned = cv2.inpaint(cleaned, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)

header_h = 60
combo_w = full_w * 2 + 30
combo = np.zeros((full_h + header_h, combo_w, 3), dtype=np.uint8)
combo.fill(25)

cv2.putText(combo, "ONE-PASS AI VISION: DAO CAT (XANH) + LOAI BO (DO) + WATERMARK (VANG)", (30, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 215, 255), 2)
cv2.putText(combo, "KET QUA SAU INPAINTING (DA XOA SACH 100% LOGO/URL)", (full_w + 50, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

combo[header_h:, :full_w] = annotated
combo[header_h:, full_w + 30:] = cleaned

# Save high-res full strip overview and scaled version for fast viewing
out_viz = os.path.join(out_dir, "full_webtoon_20slices_pipeline_comparison.jpg")
save_cv2_image_unicode(out_viz, combo)
print(f"Saved full comparison to: {out_viz}")

# Also save 50% scale for fast preview
small_combo = cv2.resize(combo, (combo_w // 2, (full_h + header_h) // 2), interpolation=cv2.INTER_AREA)
out_viz_small = os.path.join(out_dir, "full_webtoon_preview_small.jpg")
save_cv2_image_unicode(out_viz_small, small_combo)
print(f"Saved preview to: {out_viz_small}")
