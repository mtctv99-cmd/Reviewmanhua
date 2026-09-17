#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pre-extracts and verifies all chapter images from chapter 1 to 351.
Saves results into scripts/all_chapters_images.json.
Deduplicates URLs and filenames, and verifies against meta description count.
"""

import re
import json
import time
from pathlib import Path
import requests

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
REFERER = "https://www.guazimanhua.com/"

def main():
    catalog_path = Path("scripts/all_chapters_catalog.json")
    with open(catalog_path, "r", encoding="utf-8") as f:
        chapters = json.load(f)

    out_path = Path("scripts/all_chapters_images.json")
    results = {}
    if out_path.exists():
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                results = json.load(f)
        except Exception:
            results = {}

    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Referer": REFERER,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })

    print(f"Tổng số chap: {len(chapters)}. Đã có sẵn: {len(results)}.")
    
    total = len(chapters)
    for idx, ch in enumerate(chapters):
        c_key = str(ch["chapter_num"])
        if c_key in results and results[c_key].get("images") and len(results[c_key]["images"]) > 0:
            continue

        url = ch["url"]
        c_num = ch["chapter_num"]
        title = ch["title"]

        for attempt in range(5):
            try:
                resp = s.get(url, timeout=15)
                if resp.status_code != 200:
                    time.sleep(1 + attempt)
                    continue

                html = resp.text
                m_cnt = re.search(r'本章共(\d+)张漫画图片', html)
                expected_count = int(m_cnt.group(1)) if m_cnt else None

                raw_imgs = re.findall(
                    r'<img\b[^>]*?class=[\"\'][^\"\']*reading-image[^\"\']*[\"\'][^>]*?src=[\"\']([^\"\']+)[\"\']',
                    html,
                    re.DOTALL
                )
                if not raw_imgs:
                    all_imgs = re.findall(r'<img\b[^>]*?src=[\"\']([^\"\']+)[\"\']', html, re.DOTALL)
                    raw_imgs = [u for u in all_imgs if "comics/chapters" in u]

                # Dedup URLs
                unique_urls = []
                seen_urls = set()
                for u in raw_imgs:
                    u_clean = u.strip()
                    if u_clean and u_clean not in seen_urls:
                        seen_urls.add(u_clean)
                        unique_urls.append(u_clean)

                # Dedup filenames
                final_urls = []
                seen_filenames = set()
                for u in unique_urls:
                    fname = u.split("?")[0].split("/")[-1]
                    if fname not in seen_filenames:
                        seen_filenames.add(fname)
                        final_urls.append(u)

                if expected_count is not None and len(final_urls) != expected_count:
                    print(f"  [Ch {c_num}] Cảnh báo: meta {expected_count} != trích xuất {len(final_urls)}")

                results[c_key] = {
                    "chapter_num": c_num,
                    "title": title,
                    "url": url,
                    "expected_count": expected_count,
                    "extracted_count": len(final_urls),
                    "images": final_urls
                }

                if (idx + 1) % 20 == 0 or idx + 1 == total:
                    print(f"  [Trích xuất] {idx+1}/{total} chap ({len(final_urls)} ảnh ở Ch {c_num})")
                    with open(out_path, "w", encoding="utf-8") as f:
                        json.dump(results, f, ensure_ascii=False, indent=2)

                time.sleep(0.25)
                break
            except Exception as e:
                time.sleep(1 + attempt)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"✅ Hoàn tất trích xuất toàn bộ {len(results)}/{total} chap vào {out_path}")

if __name__ == "__main__":
    main()
