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
slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = [load_cv2_image_unicode(os.path.join(input_dir, fn)) for fn in slice_files]
full_webtoon = np.vstack(slice_imgs)

# Extract 10000 to 10800
zone = full_webtoon[10000:10800, :].copy()
h, w = zone.shape[:2]

# Measure row content density (how much non-white pixels are on each row)
# Non-white: pixel distance from pure white (255, 255, 255)
diff_from_white = np.linalg.norm(zone.astype(np.float32) - np.array([255, 255, 255]), axis=2)
# Fraction of non-white pixels per row (threshold distance > 15)
non_white_ratio = np.mean(diff_from_white > 15.0, axis=1)

print("Row analysis around 10000 -> 10800 (y_rel from 0 to 800):")
for r in range(0, 800, 20):
    gy = 10000 + r
    print(f"  y={gy}px (rel {r:3d}): non_white_ratio={non_white_ratio[r]*100:5.1f}%")
