import os
import json
import cv2
import numpy as np

out_dir = r"C:\MK_Studio\Cropped\test_onepass_ai_crop"
stitched_path = os.path.join(out_dir, "ref_stitched.jpg")
result_json_path = os.path.join(out_dir, "ai_result.json")

stitched = cv2.imread(stitched_path)
h, w = stitched.shape[:2]

with open(result_json_path, "r", encoding="utf-8") as f:
    res = json.load(f)

annotated = stitched.copy()
cleaned = stitched.copy()

# 1. Vẽ excluded regions (vùng loại bỏ: màu đỏ trong suốt)
overlay = annotated.copy()
for ex in res.get("excluded_regions", []):
    s_pct = ex["start_pct"]
    e_pct = ex["end_pct"]
    y0 = int(s_pct * h / 100.0)
    y1 = int(e_pct * h / 100.0)
    cv2.rectangle(overlay, (0, y0), (w, y1), (0, 0, 255), -1)
    cv2.putText(annotated, f"EXCLUDED: {ex.get('reason', '')}", (20, y0 + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)

# Blend overlay with 30% alpha
cv2.addWeighted(overlay, 0.25, annotated, 0.75, 0, annotated)

# 2. Vẽ candidate cuts (đường cắt lấy: màu xanh lá cây nét đậm)
for cut in res.get("candidate_cuts", []):
    pct = cut["pct"]
    y = int(pct * h / 100.0)
    cv2.line(annotated, (0, y), (w, y), (0, 255, 0), 4)
    cv2.putText(annotated, f"CUT {pct}%: {cut.get('reason', '')}", (20, max(25, y - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

# 3. Vẽ Watermarks & thực hiện Inpainting trên ảnh cleaned
mask = np.zeros((h, w), dtype=np.uint8)
pad = 8

for wm in res.get("watermarks", []):
    box = wm["box_2d"]
    ymin, xmin, ymax, xmax = box
    y0 = int(ymin * h / 1000.0)
    x0 = int(xmin * w / 1000.0)
    y1 = int(ymax * h / 1000.0)
    x1 = int(xmax * w / 1000.0)
    
    # Vẽ box vàng trên ảnh annotated
    cv2.rectangle(annotated, (x0, y0), (x1, y1), (0, 215, 255), 2)
    cv2.putText(annotated, wm.get("label", "logo"), (x0, max(15, y0 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 215, 255), 1)
    
    # Inpaint trên cleaned
    px0 = max(0, x0 - pad)
    py0 = max(0, y0 - pad)
    px1 = min(w, x1 + pad)
    py1 = min(h, y1 + pad)
    
    border = []
    if py0 > 0: border.extend(cleaned[py0-1, px0:px1].tolist())
    if py1 < h: border.extend(cleaned[py1, px0:px1].tolist())
    if px0 > 0: border.extend(cleaned[py0:py1, px0-1].tolist())
    if px1 < w: border.extend(cleaned[py0:py1, px1].tolist())
    
    if border:
        barr = np.array(border, dtype=np.float32)
        m = barr.mean(axis=0)
        v = np.mean(np.sum((barr - m)**2, axis=1))
        if v < 150.0:
            cleaned[py0:py1, px0:px1] = m.astype(np.uint8)
        else:
            mask[py0:py1, px0:px1] = 255
    else:
        mask[py0:py1, px0:px1] = 255

if np.any(mask > 0):
    cleaned = cv2.inpaint(cleaned, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)

# Tạo side-by-side so sánh
header_h = 50
combo = np.zeros((h + header_h, w * 2 + 20, 3), dtype=np.uint8)
combo.fill(30)

cv2.putText(combo, f"PHAN TICH: CUTS (Xanh) + LOAI (Do) + WATERMARK (Vang)", (30, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 215, 255), 2)
cv2.putText(combo, f"KET QUA INPAINTED SAU KHI XOA TOAN BO LOGO", (w + 40, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

combo[header_h:, :w] = annotated
combo[header_h:, w+20:] = cleaned

# Lưu ảnh kết quả
cv2.imwrite(os.path.join(out_dir, "visualization_full.jpg"), combo)
cv2.imwrite(os.path.join(out_dir, "annotated_plan.jpg"), annotated)
cv2.imwrite(os.path.join(out_dir, "cleaned_strip.jpg"), cleaned)

print(f"Visualization saved to: {os.path.join(out_dir, 'visualization_full.jpg')}")
print(f"Annotated plan: {os.path.join(out_dir, 'annotated_plan.jpg')}")
print(f"Cleaned strip: {os.path.join(out_dir, 'cleaned_strip.jpg')}")
