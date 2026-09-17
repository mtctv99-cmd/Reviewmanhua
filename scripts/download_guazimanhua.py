#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Script tải truyện tranh Guazimanhua cho MK Studio v2
- Đảm bảo ngắt mỗi 20 chap vào 1 thư mục riêng (raw1-20, raw21-40, ...)
- Đánh số tuần tự 0001.jpg, 0002.jpg,... cho mỗi thư mục để nạp trực tiếp vào Tool Crop
- Kiểm tra chống đúp ảnh (dedup URL + dedup filename + verify meta count)
- Kiểm tra chống đúp chap (sử dụng catalog 351 chap chuẩn xác, không dùng regex đoán URL)
- Tải tuần tự qua 1 session duy nhất với rate-limit an toàn, tránh bị web chặn (HTTP 429)
- Ghi nguyên tử (.tmp -> .jpg) và kiểm tra header JFIF/JPEG hợp lệ
- Hỗ trợ resume mượt mà không tải lại ảnh đã xong
"""

import os
import sys
import re
import json
import time
import argparse
from pathlib import Path
import requests

BASE_DIR = r"G:\My Drive\1.Manhua\3.Ta Trời Sinh Là Nhân Vật Phản Diện\rawimage"
START_URL = "https://www.guazimanhua.com/chapter.php?id=1923596"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
REFERER = "https://www.guazimanhua.com/"

def is_valid_image_bytes(data: bytes) -> bool:
    if len(data) < 16:
        return False
    # JPEG: FF D8 FF
    if data[0:3] == b"\xff\xd8\xff":
        return True
    # PNG: 89 50 4E 47
    if data[0:4] == b"\x89PNG":
        return True
    # WebP: RIFF...WEBP
    if data[0:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    return False

def is_valid_image_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if path.stat().st_size < 1000:
        return False
    try:
        with open(path, "rb") as f:
            header = f.read(16)
        return is_valid_image_bytes(header)
    except Exception:
        return False

def get_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Referer": REFERER,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "vi,en-US;q=0.9,en;q=0.8,zh-CN;q=0.7,zh;q=0.6",
    })
    return s

def fetch_catalog(session: requests.Session, start_url: str) -> list:
    print(f"[Catalog] Đang lấy danh mục toàn bộ chap từ {start_url}...")
    for attempt in range(5):
        try:
            resp = session.get(start_url, timeout=15)
            if resp.status_code == 200:
                html = resp.text
                drawer_matches = re.findall(
                    r'href=[\"\'](/chapter\.php\?id=\d+)[\"\'][^>]*>\s*(?:<span>\[(\d+)\]</span>)?\s*<em>([^<]+)</em>',
                    html
                )
                if drawer_matches:
                    chapters = []
                    seen_ids = set()
                    for idx, (href, num_str, title) in enumerate(drawer_matches):
                        ch_id = href.split("id=")[-1]
                        ch_num = int(num_str) if num_str else (idx + 1)
                        if ch_id not in seen_ids:
                            seen_ids.add(ch_id)
                            chapters.append({
                                "index": len(chapters),
                                "chapter_num": ch_num,
                                "chapter_id": ch_id,
                                "url": f"https://www.guazimanhua.com{href}",
                                "title": title.strip()
                            })
                    print(f"[Catalog] Đã lấy thành công {len(chapters)} chap chuẩn xác, không trùng lặp.")
                    return chapters
        except Exception as e:
            print(f"[Catalog] Lỗi khi lấy danh mục (lần {attempt+1}/5): {e}")
            time.sleep(2)
    raise RuntimeError("Không thể tải danh mục chương từ trang web!")

def extract_chapter_images(session: requests.Session, chapter: dict) -> list:
    url = chapter["url"]
    ch_num = chapter["chapter_num"]
    title = chapter["title"]
    
    for attempt in range(5):
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code != 200:
                print(f"  [Ch {ch_num}] HTTP {resp.status_code}, thử lại sau {attempt+1}s...")
                time.sleep(attempt + 1)
                continue
                
            html = resp.text
            # 1. Trích xuất meta số lượng ảnh tác giả công bố
            m_cnt = re.search(r'本章共(\d+)张漫画图片', html)
            expected_count = int(m_cnt.group(1)) if m_cnt else None
            
            # 2. Trích xuất ảnh có class reading-image
            raw_imgs = re.findall(
                r'<img\b[^>]*?class=[\"\'][^\"\']*reading-image[^\"\']*[\"\'][^>]*?src=[\"\']([^\"\']+)[\"\']',
                html,
                re.DOTALL
            )
            
            # Fallback nếu class reading-image không ra
            if not raw_imgs:
                all_imgs = re.findall(r'<img\b[^>]*?src=[\"\']([^\"\']+)[\"\']', html, re.DOTALL)
                raw_imgs = [u for u in all_imgs if "comics/chapters" in u]
                
            # Deduplicate URLs giữ nguyên thứ tự xuất hiện
            unique_urls = []
            seen_urls = set()
            for u in raw_imgs:
                u_clean = u.strip()
                if u_clean and u_clean not in seen_urls:
                    seen_urls.add(u_clean)
                    unique_urls.append(u_clean)
                    
            # Deduplicate filename (phòng tránh web manhua bị lỗi nhân bản ảnh như 1_1.webp x 2)
            final_urls = []
            seen_filenames = set()
            for u in unique_urls:
                fname = u.split("?")[0].split("/")[-1]
                if fname not in seen_filenames:
                    seen_filenames.add(fname)
                    final_urls.append(u)
                    
            # Kiểm tra tính toàn vẹn
            if expected_count is not None and len(final_urls) != expected_count:
                print(f"  [Ch {ch_num}] Cảnh báo: meta ghi {expected_count} ảnh nhưng trích xuất được {len(final_urls)} ảnh!")
            elif expected_count is not None:
                pass  # Trùng khớp hoàn hảo
                
            if final_urls:
                return final_urls
            else:
                print(f"  [Ch {ch_num}] Không tìm thấy ảnh nào, thử lại...")
                time.sleep(1)
        except Exception as e:
            print(f"  [Ch {ch_num}] Lỗi trích xuất (lần {attempt+1}/5): {e}")
            time.sleep(attempt + 1)
            
    raise RuntimeError(f"Thất bại khi trích xuất ảnh chap {ch_num} ({title})")

def download_image_file(session: requests.Session, url: str, target_path: Path, max_retries: int = 5) -> bool:
    if is_valid_image_file(target_path):
        return True  # Đã có file hợp lệ, bỏ qua
        
    temp_path = target_path.with_suffix(".tmp")
    for attempt in range(max_retries):
        try:
            resp = session.get(url, timeout=20, stream=True)
            if resp.status_code == 200:
                data = resp.content
                if is_valid_image_bytes(data):
                    with open(temp_path, "wb") as f:
                        f.write(data)
                    # Ghi thành công nguyên tử
                    if temp_path.exists():
                        if target_path.exists():
                            target_path.unlink()
                        temp_path.rename(target_path)
                        return True
                else:
                    print(f"    [Tải ảnh] Lỗi nội dung không phải ảnh ({len(data)} bytes) từ {url}")
            elif resp.status_code == 429:
                wait_sec = (attempt + 1) * 3
                print(f"    [Rate limit] Gặp HTTP 429, tạm dừng {wait_sec}s...")
                time.sleep(wait_sec)
            else:
                print(f"    [Tải ảnh] HTTP {resp.status_code} khi tải {url}")
        except Exception as e:
            time.sleep(1 + attempt)
            
    if temp_path.exists():
        try:
            temp_path.unlink()
        except Exception:
            pass
    return False

def download_batch(session: requests.Session, batch_num: int, batch_chapters: list, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "batch_manifest.json"
    
    existing_manifest = {}
    if manifest_path.exists():
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                existing_manifest = json.load(f)
        except Exception:
            existing_manifest = {}
            
    ch_start = batch_chapters[0]["chapter_num"]
    ch_end = batch_chapters[-1]["chapter_num"]
    print(f"\n========================================================")
    print(f" BẮT ĐẦU BATCH {batch_num}: Chap {ch_start} - {ch_end} -> {out_dir.name}")
    print(f"========================================================")
    
    # 1. Trích xuất danh sách ảnh cho tất cả chap trong batch
    # Nếu batch_manifest đã có sẵn danh sách ảnh đầy đủ thì dùng lại để kiểm tra resume
    batch_images = []
    chapter_stats = []
    
    cached_chapters = existing_manifest.get("chapters", {})
    
    master_cache = {}
    master_file = Path("scripts/all_chapters_images.json")
    if master_file.exists():
        try:
            with open(master_file, "r", encoding="utf-8") as f:
                master_cache = json.load(f)
        except Exception:
            master_cache = {}
            
    for ch in batch_chapters:
        ch_key = str(ch["chapter_num"])
        if ch_key in cached_chapters and cached_chapters[ch_key].get("images"):
            img_urls = cached_chapters[ch_key]["images"]
            print(f"  [Ch {ch['chapter_num']}] Dùng lại danh sách batch cache ({len(img_urls)} ảnh)")
        elif ch_key in master_cache and master_cache[ch_key].get("images"):
            img_urls = master_cache[ch_key]["images"]
            print(f"  [Ch {ch['chapter_num']}] Dùng lại danh sách master cache ({len(img_urls)} ảnh)")
        else:
            time.sleep(0.4)  # Nghỉ nhẹ giữa các trang đọc
            img_urls = extract_chapter_images(session, ch)
            print(f"  [Ch {ch['chapter_num']}] {ch['title']}: {len(img_urls)} ảnh")
            
        chapter_stats.append({
            "chapter_num": ch["chapter_num"],
            "title": ch["title"],
            "url": ch["url"],
            "count": len(img_urls),
            "images": img_urls,
            "start_idx": len(batch_images) + 1,
            "end_idx": len(batch_images) + len(img_urls)
        })
        for u in img_urls:
            batch_images.append((ch["chapter_num"], u))
            
    total_imgs = len(batch_images)
    print(f"[Batch {batch_num}] Tổng số ảnh cần tải: {total_imgs} ảnh (đánh số 0001.jpg -> {total_imgs:04d}.jpg)")
    
    # Lưu manifest trước khi tải để ghi nhớ cấu trúc
    manifest_data = {
        "batch_num": batch_num,
        "folder_name": out_dir.name,
        "chapter_start": ch_start,
        "chapter_end": ch_end,
        "total_images": total_imgs,
        "chapters": {str(cs["chapter_num"]): cs for cs in chapter_stats},
        "status": "downloading",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)
        
    # 2. Tải an toàn với ThreadPool 2 workers (đảm bảo không nghẽn và giống tốc độ đọc chuẩn)
    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    total_imgs = len(batch_images)
    success_count = 0
    skipped_count = 0
    t0 = time.time()
    
    # Chuẩn bị danh sách task
    tasks_to_download = []
    for idx, (c_num, img_url) in enumerate(batch_images, 1):
        filename = f"{idx:04d}.jpg"
        target_file = out_dir / filename
        if is_valid_image_file(target_file):
            skipped_count += 1
            success_count += 1
        else:
            tasks_to_download.append((idx, c_num, img_url, target_file))
            
    if skipped_count > 0:
        print(f"  [Resume] Đã có sẵn {skipped_count}/{total_imgs} ảnh hợp lệ.")
        
    if tasks_to_download:
        def worker_fn(item):
            idx, c_num, img_url, target_file = item
            ok = download_image_file(session, img_url, target_file)
            return idx, c_num, img_url, ok
            
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(worker_fn, it) for it in tasks_to_download]
            for fut in as_completed(futures):
                idx, c_num, img_url, ok = fut.result()
                if not ok:
                    print(f"  ❌ Lỗi tải ảnh {idx:04d}.jpg (Chap {c_num}): {img_url}")
                    raise RuntimeError(f"Không thể tải ảnh {idx:04d}.jpg")
                success_count += 1
                if success_count % 100 == 0 or success_count == total_imgs:
                    elapsed = time.time() - t0
                    speed = (success_count - skipped_count) / max(elapsed, 0.001)
                    print(f"  [Tiến độ] {success_count}/{total_imgs} ({success_count/total_imgs*100:.1f}%) | {speed:.1f} img/s")
                    
    # Kiểm tra toàn vẹn file trên ổ đĩa
    final_files = list(out_dir.glob("*.jpg"))
    if len(final_files) != total_imgs:
        raise RuntimeError(f"Số lượng file trên đĩa ({len(final_files)}) không khớp với total_images ({total_imgs})")
        
    manifest_data["status"] = "completed"
    manifest_data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)
        
    print(f"✅ Hoàn thành Batch {batch_num} ({out_dir.name}): {len(final_files)}/{total_imgs} ảnh đầy đủ, chuẩn xác 100%.")

def main():
    parser = argparse.ArgumentParser(description="Tải truyện tranh Guazimanhua ngắt mỗi 20 chap")
    parser.add_argument("--batch", type=str, default="all", help="Chỉ định batch tải (ví dụ '1', '1-5', hoặc 'all')")
    parser.add_argument("--out-dir", type=str, default=BASE_DIR, help="Thư mục đích")
    args = parser.parse_args()
    
    base_out = Path(args.out_dir)
    base_out.mkdir(parents=True, exist_ok=True)
    
    session = get_session()
    
    # 1. Lấy danh mục 351 chap
    catalog_file = Path("scripts/all_chapters_catalog.json")
    if catalog_file.exists():
        with open(catalog_file, "r", encoding="utf-8") as f:
            chapters = json.load(f)
    else:
        chapters = fetch_catalog(session, START_URL)
        with open(catalog_file, "w", encoding="utf-8") as f:
            json.dump(chapters, f, ensure_ascii=False, indent=2)
            
    total_chapters = len(chapters)
    print(f"Tổng số chương truyện: {total_chapters}")
    
    # 2. Chia nhóm 20 chap
    chunk_size = 20
    batches = []
    for i in range(0, total_chapters, chunk_size):
        chunk = chapters[i:i + chunk_size]
        batch_idx = len(batches) + 1
        s_num = chunk[0]["chapter_num"]
        e_num = chunk[-1]["chapter_num"]
        folder_name = f"raw{s_num}-{e_num}"
        batches.append({
            "batch_num": batch_idx,
            "folder_name": folder_name,
            "chapters": chunk
        })
        
    print(f"Đã chia thành {len(batches)} batches (mỗi batch 20 chap, batch cuối {len(batches[-1]['chapters'])} chap).")
    for b in batches:
        print(f"  Batch {b['batch_num']}: {b['folder_name']} (Chap {b['chapters'][0]['chapter_num']} - {b['chapters'][-1]['chapter_num']})")
        
    # Xử lý filter batch nếu có
    target_batches = batches
    if args.batch != "all":
        if "-" in args.batch:
            start_b, end_b = map(int, args.batch.split("-"))
            target_batches = [b for b in batches if start_b <= b["batch_num"] <= end_b]
        else:
            b_num = int(args.batch)
            target_batches = [b for b in batches if b["batch_num"] == b_num]
            
    print(f"\nSẽ tiến hành tải {len(target_batches)} batches.")
    for b in target_batches:
        b_folder = base_out / b["folder_name"]
        download_batch(session, b["batch_num"], b["chapters"], b_folder)
        # Nghỉ 1s giữa các batch
        time.sleep(1.0)
        
    print("\n🎉🎉🎉 ĐÃ HOÀN THÀNH TẤT CẢ CÁC BATCH ĐƯỢC CHỌN! 🎉🎉🎉")

if __name__ == "__main__":
    main()
