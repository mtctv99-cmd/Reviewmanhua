import os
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

slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)

# Crop region around 9800 to 11000
sub = full_webtoon[9800:11000, :].copy()
h, w = sub.shape[:2]

# Calculate row-by-row brightness and variance to analyze the white gap
gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
row_means = np.mean(gray, axis=1)
row_vars = np.var(gray, axis=1)

print(f"Sub-region 9800 -> 11000:")
# Find contiguous white rows (mean > 250, var < 5)
white_rows = np.where((row_means > 250) & (row_vars < 5))[0]
if len(white_rows) > 0:
    diffs = np.diff(white_rows)
    split_indices = np.where(diffs > 1)[0]
    blocks = np.split(white_rows, split_indices + 1)
    for b in blocks:
        if len(b) >= 20:
            y_start_global = 9800 + b[0]
            y_end_global = 9800 + b[-1]
            print(f"  Solid white dead space found: {y_start_global}px -> {y_end_global}px (Height = {len(b)}px)")

save_cv2_image_unicode(os.path.join(out_dir, "problematic_zone_raw.jpg"), sub)
