#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Populates all chapter images for chapters 181 to 351 in scripts/all_chapters_images.json
using binary search on img.guazicdn.com.
"""

import json
import time
import requests
from pathlib import Path

# Chapter dates mapping
chapter_dates = {
    232: "260714",
    328: "260427",
    329: "260504",
    330: "260505",
    331: "260518",
    332: "260518",
    333: "260519",
    334: "260525",
    335: "260601",
    336: "260603",
    337: "260608",
    338: "260620",
    339: "260620",
    340: "260622",
    341: "260629",
    342: "260630",
    343: "260706",
    344: "260713",
    345: "260714",
    346: "260720",
    347: "260728",
    348: "260810",
    349: "260810",
    350: "260811",
    351: "260817"
}

def get_chapter_date(c_num: int) -> str:
    return chapter_dates.get(c_num, "260426")

def find_chapter_page_count(session, c_num, date):
    u1 = f"https://img.guazicdn.com/th/comics/chapters/383/{date}/{c_num}_1.webp"
    if session.head(u1).status_code != 200:
        return 0
    low = 1
    high = 400
    last_valid = 1
    while low <= high:
        mid = (low + high) // 2
        u = f"https://img.guazicdn.com/th/comics/chapters/383/{date}/{c_num}_{mid}.webp"
        if session.head(u).status_code == 200:
            last_valid = mid
            low = mid + 1
        else:
            high = mid - 1
    return last_valid

def main():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.guazimanhua.com/"
    })

    with open("scripts/all_chapters_catalog.json", "r", encoding="utf-8") as f:
        catalog = json.load(f)

    catalog_map = {ch["chapter_num"]: ch for ch in catalog}

    master_path = Path("scripts/all_chapters_images.json")
    with open(master_path, "r", encoding="utf-8") as f:
        master = json.load(f)

    print(f"Master currently has {len(master)} chapters.")

    missing_chapters = [c for c in range(1, 352) if str(c) not in master or not master[str(c)].get("images")]
    print(f"Need to populate {len(missing_chapters)} chapters (from {missing_chapters[0]} to {missing_chapters[-1]}).")

    t0 = time.time()
    for idx, c in enumerate(missing_chapters, 1):
        d = get_chapter_date(c)
        count = find_chapter_page_count(s, c, d)
        if count == 0:
            print(f"❌ ERROR: Chapter {c} (date {d}) has 0 pages!")
            continue

        urls = [f"https://img.guazicdn.com/th/comics/chapters/383/{d}/{c}_{i}.webp" for i in range(1, count + 1)]
        title = catalog_map.get(c, {}).get("title", f"第{c}话")
        ch_url = catalog_map.get(c, {}).get("url", "")

        master[str(c)] = {
            "chapter_num": c,
            "title": title,
            "url": ch_url,
            "expected_count": count,
            "extracted_count": count,
            "images": urls
        }

        if idx % 20 == 0 or idx == len(missing_chapters):
            elapsed = time.time() - t0
            print(f"  [Tiến độ] {idx}/{len(missing_chapters)} chap ({c}: {count} ảnh) | {elapsed:.1f}s")
            with open(master_path, "w", encoding="utf-8") as f:
                json.dump(master, f, ensure_ascii=False, indent=2)

    with open(master_path, "w", encoding="utf-8") as f:
        json.dump(master, f, ensure_ascii=False, indent=2)

    print(f"✅ Hoàn tất! Master cache hiện có đủ {len(master)}/351 chapters!")

if __name__ == "__main__":
    main()
