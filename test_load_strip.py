import os
from PIL import Image

dir_path = r"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\image\51-100"
for i in range(1, 15):
    fn = f"{i:04d}.webp"
    p = os.path.join(dir_path, fn)
    if os.path.exists(p):
        img = Image.open(p)
        print(f"{fn}: size={img.size}, mode={img.mode}")
