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

# 1. Load full 20 slices
slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)
full_h, full_w = full_webtoon.shape[:2]

# 2. Extract Watermarks & Cuts
raw_watermarks = []
for c in chunks:
    sy = c["global_start_y"]
    h = c["height"]
    for wm in c["ai_result"].get("watermarks", []):
        b = wm["box_2d"]
        ymin = sy + int(h * b[0] / 1000.0)
        xmin = int(full_w * b[1] / 1000.0)
        ymax = sy + int(h * b[2] / 1000.0)
        xmax = int(full_w * b[3] / 1000.0)
        raw_watermarks.append({"box": [ymin, xmin, ymax, xmax], "label": wm.get("label", "watermark")})

# Deduplicate watermarks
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

# 3. Automatic Dead Space & Whisker Content Analysis
is_white = (full_webtoon[:, :, 0] > 235) & (full_webtoon[:, :, 1] > 235) & (full_webtoon[:, :, 2] > 235)
is_black = (full_webtoon[:, :, 0] < 25) & (full_webtoon[:, :, 1] < 25) & (full_webtoon[:, :, 2] < 25)
is_bg = is_white | is_black

# Content ratio per row
content_ratio = 1.0 - np.mean(is_bg, axis=1)

# Any row with < 5% non-background is considered dead/whisker margin
is_dead_row = content_ratio < 0.05
dead_indices = np.where(is_dead_row)[0]
diffs = np.diff(dead_indices)
split_pts = np.where(diffs > 1)[0]
dead_blocks = np.split(dead_indices, split_pts + 1)

# Keep dead blocks with height >= 45px
MIN_EXCLUDE_HEIGHT = 45
excluded_intervals = []
for b in dead_blocks:
    if len(b) >= MIN_EXCLUDE_HEIGHT:
        excluded_intervals.append((b[0], b[-1]))

print(f"Total Excluded Dead Space Intervals: {len(excluded_intervals)}")
for idx, (y0, y1) in enumerate(excluded_intervals):
    print(f"  [{idx+1}] y={y0}px -> {y1}px (Excluded {y1 - y0 + 1}px)")

# 4. Generate Story Frames (Keep intervals)
# The comic is: [0, y0_1] (Story), [y0_1, y1_1] (Excluded), [y1_1, y0_2] (Story), etc.
story_intervals = []
curr_y = 0
for (ey0, ey1) in excluded_intervals:
    if ey0 > curr_y:
        # Check if story interval is long enough
        if (ey0 - curr_y) >= 100:
            story_intervals.append((curr_y, ey0))
    curr_y = ey1

if curr_y < full_h:
    if (full_h - curr_y) >= 100:
        story_intervals.append((curr_y, full_h))

print(f"\nTotal Story Panels (Tight Crops): {len(story_intervals)}")
for idx, (sy0, sy1) in enumerate(story_intervals):
    print(f"  Panel #{idx+1}: y={sy0}px -> {sy1}px (Height = {sy1 - sy0}px)")

# 5. Export Cleaned & Inpainted Frames
out_tight_dir = os.path.join(out_dir, "tight_cropped_frames")
os.makedirs(out_tight_dir, exist_ok=True)

for idx, (sy0, sy1) in enumerate(story_intervals):
    frame = full_webtoon[sy0:sy1, :].copy()
    cleaned_frame = frame.copy()
    f_h, f_w = frame.shape[:2]
    mask = np.zeros((f_h, f_w), dtype=np.uint8)
    pad = 8
    
    # Inpaint any watermarks
    wms_count = 0
    for wm in final_watermarks:
        b = wm["box"]
        ymin, xmin, ymax, xmax = b
        if ymax > sy0 and ymin < sy1:
            wms_count += 1
            ly0 = max(0, ymin - sy0)
            ly1 = min(f_h, ymax - sy0)
            lx0 = max(0, xmin)
            lx1 = min(f_w, xmax)
            
            ply0 = max(0, ly0 - pad)
            ply1 = min(f_h, ly1 + pad)
            plx0 = max(0, lx0 - pad)
            plx1 = min(f_w, lx1 + pad)
            
            border = []
            if ply0 > 0: border.extend(cleaned_frame[ply0-1, plx0:plx1].tolist())
            if ply1 < f_h: border.extend(cleaned_frame[ply1, plx0:plx1].tolist())
            if plx0 > 0: border.extend(cleaned_frame[ply0:ply1, plx0-1].tolist())
            if plx1 < f_w: border.extend(cleaned_frame[ply0:ply1, plx1].tolist())
            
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
        
    fn = f"tight_frame_{idx+1:02d}_y{sy0}_{sy1}.jpg"
    save_cv2_image_unicode(os.path.join(out_tight_dir, fn), cleaned_frame)
    print(f"  Saved: {fn} (h={f_h}px, wms={wms_count})")

print("All tight frames processed and saved.")
