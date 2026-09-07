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

# Compute background color per row or global background
# For each row, compute percentage of pixels that are close to white (or black)
gray = cv2.cvtColor(full_webtoon, cv2.COLOR_BGR2GRAY)

# Content mask: pixel is content if it differs significantly from background
# Detect background: webtoon background is usually white (> 240) or dark (< 20)
is_white_bg = (full_webtoon[:, :, 0] > 240) & (full_webtoon[:, :, 1] > 240) & (full_webtoon[:, :, 2] > 240)
is_black_bg = (full_webtoon[:, :, 0] < 20) & (full_webtoon[:, :, 1] < 20) & (full_webtoon[:, :, 2] < 20)
is_bg_pixel = is_white_bg | is_black_bg

# Non-background ratio per row
content_ratio = 1.0 - np.mean(is_bg_pixel, axis=1)

print("=== CONTENT PROFILE ANALYSIS ===")
# Let's inspect rows with very low content (e.g. 0% to 5% non-background: "ria ria vai net ve")
low_content_rows = np.where((content_ratio > 0.0) & (content_ratio < 0.06))[0]
print(f"Total rows with sparse/whisker content (0% < content < 6%): {len(low_content_rows)} rows")

# Let's examine around our detected gutters
gutters = [
    (975, 1024),
    (1272, 1342),
    (1409, 1461),
    (1538, 1593),
    (2054, 2547),
    (5969, 6880),
    (10122, 10656)
]

for g_start, g_end in gutters:
    print(f"\nGutter zone around [{g_start} -> {g_end}]:")
    # check 50px above g_start
    above_start = max(0, g_start - 60)
    below_end = min(full_h, g_end + 60)
    for y in range(above_start, g_start + 10, 10):
        print(f"  Above: y={y} content_ratio={content_ratio[y]*100:.1f}%")
    for y in range(g_end - 10, below_end + 1, 10):
        print(f"  Below: y={y} content_ratio={content_ratio[y]*100:.1f}%")
