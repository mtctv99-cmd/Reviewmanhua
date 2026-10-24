import os
import sys
import re
import json
import time
import hashlib
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# Mặc định: bộ "Ta Trời Sinh Đã Là Nhân Vật Phản Diện" chap 340-486
# Dùng: python download_truyenggvn.py <slug> <series_id> <start> <end> <output_dir>
DEFAULT_SLUG = "ta-troi-sinh-da-la-nhan-vat-phan-dien"
DEFAULT_SERIES = "11951"
DEFAULT_START = 340
DEFAULT_END = 486
DEFAULT_OUT = r"G:\My Drive\1.Manhua\3.Ta Trời Sinh Là Nhân Vật Phản Diện\rawimage\340-486"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}
BASE_URL = "https://truyenggvn.com"

SLUG = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SLUG
SERIES_ID = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_SERIES
START_CHAP = int(sys.argv[3]) if len(sys.argv) > 3 else DEFAULT_START
END_CHAP = int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_END
OUTPUT_DIR = sys.argv[5] if len(sys.argv) > 5 else DEFAULT_OUT


def chapter_url(ch):
    return f"{BASE_URL}/truyen-tranh/{SLUG}-{SERIES_ID}-chap-{ch}.html"


def fetch_html(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception:
            if attempt == retries - 1:
                return None
            time.sleep(1.0 * (attempt + 1))
    return None


def extract_chapter_images(html):
    tag_re = re.compile(r'<(?:amp-)?img\b([^>]*)>', re.I)
    attr_priority = ['data-original', 'data-src', 'data-url', 'data-lazy-src', 'data-echo', 'src']
    ext_ok = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif')
    ext_q = ('.jpg?', '.jpeg?', '.png?', '.webp?', '.avif?')

    raw_urls = []
    seen = set()
    for cap in tag_re.finditer(html):
        body = cap.group(1)
        chosen = None
        for attr in attr_priority:
            m = re.search(attr + r'\s*=\s*["\']([^"\']+)["\']', body, re.I)
            if m:
                chosen = m.group(1).strip()
                break
        if not chosen or chosen.startswith('data:') or chosen.startswith('blob:'):
            continue
        low = chosen.lower()
        if any(x in low for x in ('icon', 'logo', 'avatar', '/cover/', '/ebook/', 'recommend', 'qr', '/assets/', 'bp.blogspot.com', 'comment')):
            continue
        if not (low.endswith(ext_ok) or any(q in low for q in ext_q)):
            continue
        clean = chosen.split('?')[0]
        fname = os.path.basename(clean)
        if fname in seen:
            continue
        seen.add(fname)
        raw_urls.append(chosen)
    return raw_urls


def keep_chapter_image(url, chapter):
    clean = url.split('?')[0]
    path = '/' + '/'.join(clean.split('//')[-1].split('/')[1:])
    low = path.lower()
    if any(k in low for k in ('/ebook/', '/avatar/', '/cover/', '/thumb/')):
        return False
    fname = os.path.basename(clean).lower()
    # 1) Tên file mang id truyện + chap (kể cả CDN thư mục ngày img.truyenvua.com/{date}/chap_SERIES-time_...)
    if fname.startswith(f'chap_{SERIES_ID}-') or fname.startswith(f'chap_{SERIES_ID}_'):
        return True
    # 2) Đường dẫn có segment series -> khớp thư mục chương
    segs = path.strip('/').split('/')
    if SERIES_ID in segs:
        pos = segs.index(SERIES_ID)
        folder = segs[pos + 1] if pos + 1 < len(segs) else ''
        if folder == str(chapter) or folder.endswith(f'-{chapter}'):
            return True
        if folder.split('.')[0] == str(chapter) or folder.split('.')[0].endswith(f'-{chapter}'):
            return True
    return False


def download_image_bytes(url, referer, retries=3):
    headers = dict(HEADERS)
    headers["Referer"] = referer
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                if len(data) > 100:
                    return data
        except Exception:
            if attempt == retries - 1:
                return None
            time.sleep(0.5 * (attempt + 1))
    return None


def is_valid_image(data):
    if len(data) < 12:
        return False, None
    if data[0] == 0xFF and data[1] == 0xD8:
        return True, "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True, "png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return True, "webp"
    return False, None


# Banner quảng cáo của mạng truyenggvn/truyenvua (đã xác nhận bằng mắt)
AD_DIMS = {
    (900, 432), (900, 926), (900, 997),
    (1000, 480), (1000, 1029), (1000, 1108), (1000, 1665),
}


def is_ad_banner(data):
    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.size in AD_DIMS
    except Exception:
        return False


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    total_chapters = END_CHAP - START_CHAP + 1
    print(f"=== TẢI {SLUG} (series {SERIES_ID}): CHAP {START_CHAP} -> {END_CHAP} ===")
    print(f"Thư mục lưu: {OUTPUT_DIR}")

    catalog = []
    file_counter = 0
    start_time = time.time()

    for idx, ch in enumerate(range(START_CHAP, END_CHAP + 1), 1):
        url = chapter_url(ch)
        html = fetch_html(url)
        if not html:
            print(f"[{idx}/{total_chapters}] Chap {ch}: LỖI TẢI TRANG HTML")
            continue

        urls = [u for u in extract_chapter_images(html) if keep_chapter_image(u, ch)]
        if not urls:
            print(f"[{idx}/{total_chapters}] Chap {ch}: CẢNH BÁO không tìm thấy ảnh")
            continue

        downloaded = []
        for u in urls:
            data = download_image_bytes(u, url)
            if data:
                ok, ext = is_valid_image(data)
                if ok and not is_ad_banner(data):
                    downloaded.append((data, ext, hashlib.sha256(data).hexdigest()))
            time.sleep(0.06)

        # Lọc trùng nội dung trong chap (banner quảng cáo lặp, ảnh bìa lặp cuối chap)
        seen_hashes = set()
        unique = []
        for data, ext, h in downloaded:
            if h not in seen_hashes:
                seen_hashes.add(h)
                unique.append((data, ext))

        saved = []
        for data, ext in unique:
            file_counter += 1
            name = f"{file_counter:04d}.{ext}"
            with open(os.path.join(OUTPUT_DIR, name), "wb") as f:
                f.write(data)
            saved.append(name)

        catalog.append({"chapter": ch, "url": url, "found": len(urls), "saved": len(saved), "files": saved})
        if idx % 5 == 0 or idx == total_chapters:
            print(f"[{idx}/{total_chapters}] Chap {ch}: {len(saved)} ảnh (tổng {file_counter}). {time.time()-start_time:.0f}s")

    summary = os.path.join(OUTPUT_DIR, "catalog_summary.json")
    with open(summary, "w", encoding="utf-8") as f:
        json.dump({
            "series": SLUG,
            "series_id": SERIES_ID,
            "start_chap": START_CHAP,
            "end_chap": END_CHAP,
            "total_chapters": total_chapters,
            "total_files_saved": file_counter,
            "chapters": catalog,
        }, f, indent=2, ensure_ascii=False)

    print(f"\n=== HOÀN TẤT: {len(catalog)}/{total_chapters} chapters, {file_counter} ảnh ===")
    print(f"Catalog: {summary}")


if __name__ == "__main__":
    main()
