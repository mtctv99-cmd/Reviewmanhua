import os
import json
import cv2
import numpy as np

res_path = r"C:\MK_Studio\Cropped\test_onepass_pipeline\pipeline_raw_results.json"
with open(res_path, "r", encoding="utf-8") as f:
    chunks = json.load(f)

print("=== RAW CHUNKS OVERVIEW ===")
for c in chunks:
    name = c["name"]
    sy = c["global_start_y"]
    ey = c["global_end_y"]
    h = c["height"]
    ai = c["ai_result"]
    print(f"\n--- {name} (global {sy} -> {ey}, h={h}) ---")
    print("Candidate Cuts:")
    for cut in ai.get("candidate_cuts", []):
        pct = cut["pct"]
        gy = sy + int(h * pct / 100.0)
        print(f"  pct={pct:.1f}% -> global_y={gy}px | conf={cut.get('confidence', 0)} | reason={cut.get('reason', '')}")
    print("Excluded Regions:")
    for ex in ai.get("excluded_regions", []):
        spct, epct = ex["start_pct"], ex["end_pct"]
        gsy = sy + int(h * spct / 100.0)
        gey = sy + int(h * epct / 100.0)
        print(f"  [{spct:.1f}% - {epct:.1f}%] -> global [{gsy} - {gey}]px | reason={ex.get('reason', '')}")
    print("Watermarks:")
    for wm in ai.get("watermarks", []):
        b = wm["box_2d"]
        ymin = sy + int(h * b[0] / 1000.0)
        xmin = int(800 * b[1] / 1000.0)
        ymax = sy + int(h * b[2] / 1000.0)
        xmax = int(800 * b[3] / 1000.0)
        print(f"  box_2d={b} -> global box=({xmin},{ymin})-({xmax},{ymax}) | label={wm.get('label', '')}")
