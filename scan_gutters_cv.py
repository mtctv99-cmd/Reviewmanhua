import os
import cv2
import numpy as np

def load_cv2_image_unicode(path):
    with open(path, "rb") as f:
        bytes_data = bytearray(f.read())
    nparr = np.asarray(bytes_data, dtype=np.uint8)
    return cv2.imdecode(nparr, cv2.IMREAD_COLOR)

input_dir = r"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\image\51-100"
slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)
full_h, full_w = full_webtoon.shape[:2]

gray = cv2.cvtColor(full_webtoon, cv2.COLOR_BGR2GRAY)
row_means = np.mean(gray, axis=1)
row_vars = np.var(gray, axis=1)

# A row is "gutter/blank" if:
# - White gutter: mean > 240, var < 25
# - Black gutter: mean < 25, var < 25
# - Or solid color gutter: var < 8
is_gutter_row = ((row_means > 240) & (row_vars < 30)) | ((row_means < 25) & (row_vars < 30)) | (row_vars < 8)

gutter_indices = np.where(is_gutter_row)[0]
diffs = np.diff(gutter_indices)
split_pts = np.where(diffs > 1)[0]
gutter_blocks = np.split(gutter_indices, split_pts + 1)

print(f"Total Webtoon Height: {full_h}px")
print("\n=== DETECTED BLANK/GUTTER BANDS (> 30px height) ===")
for b in gutter_blocks:
    if len(b) >= 30:
        y0 = b[0]
        y1 = b[-1]
        m = np.mean(row_means[b])
        v = np.mean(row_vars[b])
        color_type = "WHITE" if m > 200 else ("BLACK" if m < 50 else "SOLID")
        print(f"  Gutter {color_type}: y={y0}px -> {y1}px (height = {len(b)}px, mean_brightness={m:.1f}, var={v:.2f})")
