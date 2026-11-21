import json
import os
import shutil
import subprocess
import sys

BASE = r"G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\image"
TARGET = os.path.join(BASE, "565-569")
TMP = os.path.join(BASE, "_tmp_570")
REPO = r"C:\Users\MaiThanhChu\Desktop\MK_Studio_v2"

r = subprocess.run(
    [sys.executable, "-u", "scripts/download_truyenggvn.py", "van-co-toi-cuong-tong", "11262", "570", "570", TMP],
    cwd=REPO,
)
if r.returncode != 0:
    raise SystemExit("download failed")

src_cat = json.load(open(os.path.join(TMP, "catalog_summary.json"), encoding="utf-8"))
dst_cat_path = os.path.join(TARGET, "catalog_summary.json")
dst_cat = json.load(open(dst_cat_path, encoding="utf-8"))

start = dst_cat["total_files_saved"]
names = []
for i, name in enumerate(sorted(os.listdir(TMP))):
    if not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        continue
    ext = os.path.splitext(name)[1]
    new = f"{start + i + 1:04d}{ext}"
    shutil.move(os.path.join(TMP, name), os.path.join(TARGET, new))
    names.append(new)

for c in src_cat["chapters"]:
    c["files"] = names
    dst_cat["chapters"].append(c)
dst_cat["end_chap"] = 570
dst_cat["total_chapters"] = len(dst_cat["chapters"])
dst_cat["total_files_saved"] = start + len(names)
with open(dst_cat_path, "w", encoding="utf-8") as f:
    json.dump(dst_cat, f, indent=2, ensure_ascii=False)

shutil.rmtree(TMP)
print(f"appended chap 570: {len(names)} files, {start} -> {dst_cat['total_files_saved']}")
