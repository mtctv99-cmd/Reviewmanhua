import os
import sys
import re
import urllib.request
import hashlib
import time
import json
from concurrent.futures import ThreadPoolExecutor

START_CHAP = 340
END_CHAP = 486
SERIES_ID = "11951"
BASE_URL = "https://truyenggvn.com"
OUTPUT_DIR = r"G:\My Drive\1.Manhua\3.Ta Trời Sinh Là Nhân Vật Phản Diện\rawimage\340-486"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def fetch_html(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            if attempt == retries - 1:
                return None
            time.sleep(1.0 * (attempt + 1))
    return None

def extract_chapter_images(html, ch_num):
    tag_re = re.compile(r'<(?:amp-)?img\b([^>]*)>', re.I)
    attr_priority = ['data-original', 'data-src', 'data-url', 'data-lazy-src', 'data-echo', 'src']
    ext_ok = ('.jpg', '.png', '.webp', '.jpeg', '.gif', '.avif')
    ext_q = ('.jpg?', '.webp?', '.png?', '.jpeg?', '.avif?')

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

    passed = []
    for u in raw_urls:
        clean = u.split('?')[0].split('//')[-1]
        url_path = '/' + '/'.join(clean.split('/')[1:])
        segments = url_path.strip('/').split('/')
        if SERIES_ID in segments and not any(k in url_path for k in ['/ebook/', '/avatar/', '/cover/']):
            fname = os.path.basename(clean)
            if fname.startswith('chap_') or (SERIES_ID in fname):
                passed.append(u)
    return passed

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

def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print(f"=== BẮT ĐẦU TẢI TRUYỆN: CHAP {START_CHAP} -> {END_CHAP} ===")
    print(f"Thư mục lưu: {OUTPUT_DIR}")

    total_chapters = END_CHAP - START_CHAP + 1
    chapter_catalog = []
    global_file_counter = 0

    start_time = time.time()

    for idx, ch_num in enumerate(range(START_CHAP, END_CHAP + 1), 1):
        ch_url = f"{BASE_URL}/truyen-tranh/ta-troi-sinh-da-la-nhan-vat-phan-dien-{SERIES_ID}-chap-{ch_num}.html"
        html = fetch_html(ch_url)
        if not html:
            print(f"[{idx}/{total_chapters}] Chap {ch_num}: LỖI TẢI TRANG HTML ({ch_url})")
            continue

        image_urls = extract_chapter_images(html, ch_num)
        if not image_urls:
            print(f"[{idx}/{total_chapters}] Chap {ch_num}: CẢNH BÁO: Không tìm thấy ảnh nào!")
            continue

        # Tải các ảnh của chap này
        downloaded_in_chap = []
        for img_url in image_urls:
            data = download_image_bytes(img_url, ch_url)
            if data:
                ok, ext = is_valid_image(data)
                if ok:
                    h = hashlib.sha256(data).hexdigest()
                    downloaded_in_chap.append((data, ext, h, img_url))
            time.sleep(0.06)

        # Lọc trùng SHA-256 trong nội bộ chap (loại bỏ ảnh bìa/banner lặp lại)
        seen_hashes = set()
        unique_images = []
        for data, ext, h, img_url in downloaded_in_chap:
            if h not in seen_hashes:
                seen_hashes.add(h)
                unique_images.append((data, ext, img_url))

        # Lưu ảnh với số thứ tự liên tục
        saved_files = []
        for data, ext, img_url in unique_images:
            global_file_counter += 1
            filename = f"{global_file_counter:04d}.{ext}"
            filepath = os.path.join(OUTPUT_DIR, filename)
            with open(filepath, "wb") as f:
                f.write(data)
            saved_files.append(filename)

        chapter_catalog.append({
            "chapter": ch_num,
            "url": ch_url,
            "images_found": len(image_urls),
            "images_saved": len(saved_files),
            "files": saved_files,
        })

        if idx % 10 == 0 or idx == total_chapters:
            elapsed = time.time() - start_time
            print(f"[{idx}/{total_chapters}] Đã tải xong Chap {ch_num} ({len(saved_files)} ảnh). Tổng file đã lưu: {global_file_counter}. Thời gian: {elapsed:.1f}s")

    # Lưu summary json
    summary_path = os.path.join(OUTPUT_DIR, "catalog_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump({
            "series": "Ta Trời Sinh Đã Là Nhân Vật Phản Diện",
            "start_chap": START_CHAP,
            "end_chap": END_CHAP,
            "total_chapters": total_chapters,
            "total_files_saved": global_file_counter,
            "chapters": chapter_catalog
        }, f, indent=2, ensure_ascii=False)

    print(f"\n=== HOÀN TẤT TẢI XONG {total_chapters} CHAPTERS! ===")
    print(f"Tổng số ảnh sạch đã lưu: {global_file_counter} file tại {OUTPUT_DIR}")
    print(f"File tổng kết lưu tại: {summary_path}")

if __name__ == "__main__":
    main()
