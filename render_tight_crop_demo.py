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

out_dir = r"C:\MK_Studio\Cropped\test_onepass_pipeline"
tight_dir = os.path.join(out_dir, "tight_cropped_frames")

# Load tight frame 06 (bottom part) and tight frame 07 (top part)
f6 = load_cv2_image_unicode(os.path.join(tight_dir, "tight_frame_06_y6877_10123.jpg"))
f7 = load_cv2_image_unicode(os.path.join(tight_dir, "tight_frame_07_y10656_11738.jpg"))

# Crop bottom 600px of f6, and top 600px of f7
f6_crop = f6[-600:, :]
f7_crop = f7[:600, :]

# Stack them directly with a clean 10px separator
separator = np.zeros((15, 800, 3), dtype=np.uint8)
separator[:, :] = (0, 200, 0) # Green dividing bar

cleaned_preview = np.vstack([f6_crop, separator, f7_crop])

# Add headers
cv2.putText(cleaned_preview, "FRAME TREN (KET THUC SAT VIEN NOI DUNG)", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
cv2.putText(cleaned_preview, "FRAME DUOI (BAT DAU SAT VIEN NOI DUNG - DA BO 534px VUNG TRANG)", (20, 650), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 2)

save_cv2_image_unicode(os.path.join(out_dir, "tight_crop_demonstration.jpg"), cleaned_preview)
print("Saved tight_crop_demonstration.jpg")
