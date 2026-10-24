import os
import json
import hashlib
from collections import defaultdict
from PIL import Image

BASE = r'G:\My Drive\1.Manhua\14.Vạn Cổ Tối Cường Tông\image'
FOLDERS = ['350-400', '400-450', '450-500']

# Kích thước banner/quảng cáo đã xác nhận bằng mắt trên truyenggvn/truyenvua:
# 900x432 truyenqqgo, 900x926 + 900x997 fanpage, 1000x480, 1000x1029 fanpage,
# 1000x1108 donate (QR), 1000x1665 youtube promo
AD_DIMS = {
    (900, 432), (900, 926), (900, 997),
    (1000, 480), (1000, 1029), (1000, 1108), (1000, 1665),
}

IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp')


def is_ad(path):
    try:
        im = Image.open(path)
        w, h = im.size
    except Exception:
        return False
    return (w, h) in AD_DIMS


def cleanup(folder):
    d = os.path.join(BASE, folder)
    files = sorted([f for f in os.listdir(d) if f.lower().endswith(IMG_EXT)])
    if not files:
        print(f'{folder}: trống')
        return

    # 1. Xác định ảnh quảng cáo: kích thước đã biết, hoặc ảnh nhỏ lặp hash giữa nhiều chap
    hashes = {}
    for f in files:
        p = os.path.join(d, f)
        with open(p, 'rb') as fh:
            hashes[f] = hashlib.sha256(fh.read()).hexdigest()
    by_hash = defaultdict(list)
    for f, h in hashes.items():
        by_hash[h].append(f)
    repeated_small = set()
    for h, group in by_hash.items():
        if len(group) > 1:
            for f in group:
                try:
                    w, hh = Image.open(os.path.join(d, f)).size
                except Exception:
                    continue
                # Chỉ coi là banner khi ảnh nhỏ-lùn và lặp y hệt (trang truyện thật không lặp giữa các chap)
                if hh <= 1200 and w >= 800 and (w, hh) not in {(900, 655)}:
                    repeated_small.add(f)

    ads = []
    for f in files:
        if f in repeated_small or is_ad(os.path.join(d, f)):
            ads.append(f)

    # 2. Xóa ảnh quảng cáo
    for f in ads:
        os.remove(os.path.join(d, f))
    remaining = [f for f in files if f not in set(ads)]

    # 3. Giữ nguyên tên file. Đánh số lại sẽ làm mọi crop-session/project đang trỏ
    # tới path cũ trỏ sai ảnh hoặc 404; app sắp xếp theo số nên khoảng trống không sao.
    rename_map = {f: f for f in remaining}

    # 4. Cập nhật catalog_summary.json
    cat_path = os.path.join(d, 'catalog_summary.json')
    if os.path.exists(cat_path):
        with open(cat_path, encoding='utf-8') as fh:
            cat = json.load(fh)
        kept = set(rename_map)
        total = 0
        for ch in cat.get('chapters', []):
            old_files = ch.get('files', [])
            new_files = [rename_map[f] for f in old_files if f in kept]
            ch['files'] = new_files
            ch['saved'] = len(new_files)
            total += len(new_files)
        cat['total_files_saved'] = total
        with open(cat_path, 'w', encoding='utf-8') as fh:
            json.dump(cat, fh, indent=2, ensure_ascii=False)

    print(f'{folder}: {len(files)} -> {len(remaining)} ảnh (xóa {len(ads)} banner quảng cáo)')


for folder in FOLDERS:
    cleanup(folder)
