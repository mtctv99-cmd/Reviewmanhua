import os
import json
import cv2
import numpy as np
from PIL import Image

def load_cv2_image_unicode(path):
    # Safe reader for Windows unicode paths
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

# 1. Reconstruct full stitched webtoon (20 slices)
slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)
full_h, full_w = full_webtoon.shape[:2]
print(f"Full Webtoon Canvas: {full_w}x{full_h}px")

# 2. Extract and Convert all elements to Global Coordinates
raw_cuts = []
raw_excluded = []
raw_watermarks = []

for c in chunks:
    sy = c["global_start_y"]
    h = c["height"]
    ai = c["ai_result"]
    
    for cut in ai.get("candidate_cuts", []):
        gy = sy + int(h * cut["pct"] / 100.0)
        raw_cuts.append({
            "global_y": gy,
            "conf": cut.get("confidence", 0.9),
            "reason": cut.get("reason", ""),
            "source_chunk": c["name"]
        })
        
    for ex in ai.get("excluded_regions", []):
        gsy = sy + int(h * ex["start_pct"] / 100.0)
        gey = sy + int(h * ex["end_pct"] / 100.0)
        raw_excluded.append({
            "start_y": gsy,
            "end_y": gey,
            "reason": ex.get("reason", ""),
            "source_chunk": c["name"]
        })
        
    for wm in ai.get("watermarks", []):
        b = wm["box_2d"]
        ymin = sy + int(h * b[0] / 1000.0)
        xmin = int(full_w * b[1] / 1000.0)
        ymax = sy + int(h * b[2] / 1000.0)
        xmax = int(full_w * b[3] / 1000.0)
        raw_watermarks.append({
            "box": [ymin, xmin, ymax, xmax],
            "label": wm.get("label", "watermark"),
            "source_chunk": c["name"]
        })

print(f"\nRaw collected across 3 chunks:")
print(f"  Cuts: {len(raw_cuts)}")
print(f"  Excluded: {len(raw_excluded)}")
print(f"  Watermarks: {len(raw_watermarks)}")

# 3. Geometric Snapping for Cuts
def find_geometric_gutter(img, y_target, search_radius=60):
    y_min = max(0, y_target - search_radius)
    y_max = min(img.shape[0], y_target + search_radius)
    gray = cv2.cvtColor(img[y_min:y_max, :], cv2.COLOR_BGR2GRAY)
    
    # Calculate row variance (gutters have near-zero variance across row)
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
    snapped_y = find_geometric_gutter(full_webtoon, c["global_y"], search_radius=50)
    snapped_cuts.append({
        "original_y": c["global_y"],
        "snapped_y": snapped_y,
        "conf": c["conf"],
        "reason": c["reason"],
        "source": c["source_chunk"]
    })

# 4. Deduplicate Cuts (merge cuts within 80px)
snapped_cuts.sort(key=lambda x: x["snapped_y"])
final_cuts = []
for c in snapped_cuts:
    if not final_cuts:
        final_cuts.append(c)
    else:
        prev = final_cuts[-1]
        if abs(c["snapped_y"] - prev["snapped_y"]) < 80:
            if c["conf"] > prev["conf"]:
                final_cuts[-1] = c
        else:
            final_cuts.append(c)

print(f"\nFinal Deduplicated & Snapped Cuts ({len(final_cuts)}):")
for idx, c in enumerate(final_cuts):
    print(f"  Cut #{idx+1}: y={c['snapped_y']}px (was {c['original_y']}px, diff={c['snapped_y']-c['original_y']}px) | {c['reason']} [{c['source']}]")

# 5. Deduplicate Watermarks
def box_iou(b1, b2):
    y0 = max(b1[0], b2[0])
    x0 = max(b1[1], b2[1])
    y1 = min(b1[2], b2[2])
    x1 = min(b1[3], b2[3])
    if y1 <= y0 or x1 <= x0:
        return 0.0
    inter = (y1 - y0) * (x1 - x0)
    a1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
    a2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
    return inter / float(a1 + a2 - inter)

final_watermarks = []
for wm in raw_watermarks:
    b = wm["box"]
    merged = False
    for existing in final_watermarks:
        eb = existing["box"]
        c_y1 = (b[0] + b[2]) / 2.0
        c_y2 = (eb[0] + eb[2]) / 2.0
        c_x1 = (b[1] + b[3]) / 2.0
        c_x2 = (eb[1] + eb[3]) / 2.0
        
        if box_iou(b, eb) > 0.15 or (abs(c_y1 - c_y2) < 50 and abs(c_x1 - c_x2) < 60):
            eb[0] = min(b[0], eb[0])
            eb[1] = min(b[1], eb[1])
            eb[2] = max(b[2], eb[2])
            eb[3] = max(b[3], eb[3])
            merged = True
            break
    if not merged:
        final_watermarks.append(wm.copy())

print(f"\nFinal Deduplicated Watermarks ({len(final_watermarks)} out of {len(raw_watermarks)} raw):")
for idx, wm in enumerate(final_watermarks):
    b = wm["box"]
    print(f"  WM #{idx+1}: ({b[1]}, {b[0]}) -> ({b[3]}, {b[2]}) | {wm['label']}")

# 6. Slice Frames & Apply Inpainting
frames_dir = os.path.join(out_dir, "sliced_frames_cleaned")
os.makedirs(frames_dir, exist_ok=True)

cut_points = [0] + [c["snapped_y"] for c in final_cuts] + [full_h]
cut_points = sorted(list(set(cut_points)))

print(f"\nGenerating Sliced & Inpainted Frames...")
for f_idx in range(len(cut_points) - 1):
    y_start = cut_points[f_idx]
    y_end = cut_points[f_idx + 1]
    f_h = y_end - y_start
    if f_h < 50:
        continue
        
    frame = full_webtoon[y_start:y_end, :].copy()
    cleaned_frame = frame.copy()
    mask = np.zeros((f_h, full_w), dtype=np.uint8)
    pad = 8
    
    wms_in_frame = 0
    for wm in final_watermarks:
        b = wm["box"]
        ymin, xmin, ymax, xmax = b
        if ymax > y_start and ymin < y_end:
            wms_in_frame += 1
            ly0 = max(0, ymin - y_start)
            ly1 = min(f_h, ymax - y_start)
            lx0 = max(0, xmin)
            lx1 = min(full_w, xmax)
            
            ply0 = max(0, ly0 - pad)
            ply1 = min(f_h, ly1 + pad)
            plx0 = max(0, lx0 - pad)
            plx1 = min(full_w, lx1 + pad)
            
            border = []
            if ply0 > 0: border.extend(cleaned_frame[ply0-1, plx0:plx1].tolist())
            if ply1 < f_h: border.extend(cleaned_frame[ply1, plx0:plx1].tolist())
            if plx0 > 0: border.extend(cleaned_frame[ply0:ply1, plx0-1].tolist())
            if plx1 < full_w: border.extend(cleaned_frame[ply0:ply1, plx1].tolist())
            
            if border:
                barr = np.array(border, dtype=np.float32)
                m = barr.mean(axis=0)
                v = np.mean(np.sum((barr - m)**2, axis=1))
                if v < 150.0:
                    cleaned_frame[ply0:ply1, plx0:plx1] = m.astype(np.uint8)
                else:
                    mask[ply0:ply1, plx0:plx1] = 255
            else:
                mask[ply0:ply1, plx0:plx1] = 255
                
    if np.any(mask > 0):
        cleaned_frame = cv2.inpaint(cleaned_frame, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
        
    out_name = f"frame_{f_idx+1:03d}_y{y_start}_{y_end}.jpg"
    save_cv2_image_unicode(os.path.join(frames_dir, out_name), cleaned_frame)
    print(f"  Saved Frame {f_idx+1}: {out_name} (h={f_h}px, watermarks cleaned={wms_in_frame})")

print("\nPipeline execution complete!")
