import os
import json
import base64
import urllib.request
import io
import cv2
import numpy as np
import time
from PIL import Image

with open(r'C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\settings.json', 'r', encoding='utf-8') as f:
    s = json.load(f)

p2 = [p for p in s['ai']['providers'] if p['id'] == '9router_mt7b0gqy'][0]
base_url = p2['base_url'].rstrip('/') + '/chat/completions'
api_key = p2['api_key']
model = 'AGY'

input_dir = r"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\image\51-100"
out_dir = r"C:\MK_Studio\Cropped\test_onepass_pipeline"
os.makedirs(out_dir, exist_ok=True)

# Let's test slices 0001 to 0020 (total ~20 slices = ~12,000px height)
# We will create overlapping chunks:
# Chunk A: slices 1..8 (slices 0001 to 0008)
# Chunk B: slices 7..14 (slices 0007 to 0014) -> overlapping slices 0007 and 0008 (~1250px overlap!)
# Chunk C: slices 13..20 (slices 0013 to 0020) -> overlapping slices 0013 and 0014 (~1250px overlap!)

slice_files = [f"{i:04d}.webp" for i in range(1, 21)]
slice_imgs = {fn: Image.open(os.path.join(input_dir, fn)).convert("RGB") for fn in slice_files}

# Compute global Y offsets for each slice
slice_offsets = {}
curr_y = 0
for fn in slice_files:
    slice_offsets[fn] = curr_y
    curr_y += slice_imgs[fn].size[1]
global_total_h = curr_y
print(f"Total global height for 20 slices: {global_total_h}px")

chunks_def = [
    {"name": "chunk_A", "slices": [f"{i:04d}.webp" for i in range(1, 9)]},
    {"name": "chunk_B", "slices": [f"{i:04d}.webp" for i in range(7, 15)]},
    {"name": "chunk_C", "slices": [f"{i:04d}.webp" for i in range(13, 21)]},
]

def run_vision_chunk(chunk_def):
    c_slices = chunk_def["slices"]
    c_imgs = [slice_imgs[fn] for fn in c_slices]
    c_w = 800
    c_h = sum(im.size[1] for im in c_imgs)
    global_start_y = slice_offsets[c_slices[0]]
    global_end_y = global_start_y + c_h
    
    # Stitch chunk
    c_stitched = Image.new("RGB", (c_w, c_h))
    y_ptr = 0
    for im in c_imgs:
        c_stitched.paste(im, (0, y_ptr))
        y_ptr += im.size[1]
        
    # Ruler
    ruler_w = 60
    chunk_img = Image.new("RGB", (c_w + ruler_w, c_h), (35, 35, 35))
    chunk_img.paste(c_stitched, (ruler_w, 0))
    chunk_cv = np.array(chunk_img)
    for pct in range(0, 101, 5):
        y_line = int(c_h * pct / 100.0)
        is_major = (pct % 10 == 0)
        line_len = 25 if is_major else 12
        color = (0, 215, 255) if is_major else (180, 180, 180)
        cv2.line(chunk_cv, (ruler_w - line_len, y_line), (ruler_w, y_line), color, 2 if is_major else 1)
        if is_major:
            cv2.putText(chunk_cv, f"{pct}%", (5, min(y_line + 5, c_h - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.35, color, 1)
            
    chunk_with_ruler = Image.fromarray(chunk_cv)
    
    # Scale for API
    api_img = chunk_with_ruler.copy()
    api_w, api_h = api_img.size
    if api_h > 2400:
        scale = 2400.0 / api_h
        api_img = api_img.resize((int(api_w * scale), 2400), Image.Resampling.BILINEAR)
        
    buf = io.BytesIO()
    api_img.save(buf, format="JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    
    system_prompt = """You are an elite comic & webtoon layout analyzer and cleaner.
Analyze the provided vertical comic image chunk with the visual % ruler on the left (0% = top, 100% = bottom).

Execute 3 vital tasks simultaneously:

1. DETECT COMIC PANELS & SCENE BOUNDARIES (candidate_cuts):
- Identify natural page / panel cut boundaries.
- Preferred cut locations: gutters (blank white/black spaces between panels), transitions between separate scenes.
- STRICTLY AVOID cutting through: speech bubbles, character bodies, faces, active dialogue, or dramatic art.
- Each cut must specify `pct` (0.0 to 100.0 along the left ruler).

2. DETECT EXCLUDED SECTIONS (excluded_regions):
- Identify non-story regions to THROW AWAY completely:
  a. Translator/Scanlation credit banners or credit pages (top or bottom).
  b. Gambling/Betting ads, sponsored game banners.
  c. Excessive blank dead spaces (gutters larger than 12% of the height that have no art).
- Each excluded region has `start_pct` and `end_pct`.

3. DETECT WATERMARKS & LOGOS TO INPAINT/REMOVE (watermarks):
- Identify scanlation logos, website URLs (e.g. mw777.me, baozimh), publisher stamps, Discord handles sitting on panels or margins.
- DO NOT touch speech bubbles, text dialogues, SFX onomatopoeia, or character drawings.
- For each watermark, provide:
  `label`: description
  `box_2d`: [ymin, xmin, ymax, xmax] normalized 0..1000 relative to the comic content (excluding ruler).

Return ONLY valid JSON matching this schema:
{
  "candidate_cuts": [
    {"pct": 14.5, "confidence": 0.95, "reason": "gutter between panel 1 and 2"}
  ],
  "excluded_regions": [
    {"start_pct": 0.0, "end_pct": 5.2, "reason": "scanlation credit banner at top"}
  ],
  "watermarks": [
    {"label": "site url", "box_2d": [ymin, xmin, ymax, xmax]}
  ]
}"""

    user_prompt = f"""Analyze this comic strip chunk.
- Dimensions: {c_w}px width x {c_h}px height.
- Global position in webtoon: {global_start_y}px to {global_end_y}px.
- Left ruler: 0% is top, 100% is bottom.
- Detect candidate cuts, excluded regions, and watermarks/logos.
Return JSON only."""

    payload = {
        "model": model,
        "temperature": 0.05,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": [
                {"type": "text", "text": user_prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            ]}
        ]
    }
    
    t0 = time.time()
    req = urllib.request.Request(
        base_url,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0"},
        data=json.dumps(payload).encode("utf-8")
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = time.time() - t0
    
    raw = data["choices"][0]["message"]["content"].strip()
    clean = raw
    if "```json" in clean:
        clean = clean.split("```json")[1].split("```")[0]
    elif "```" in clean:
        clean = clean.split("```")[1].split("```")[0]
    res = json.loads(clean.strip())
    
    return {
        "name": chunk_def["name"],
        "slices": c_slices,
        "global_start_y": global_start_y,
        "global_end_y": global_end_y,
        "height": c_h,
        "elapsed": elapsed,
        "ai_result": res
    }

print("Running pipeline on 3 overlapping chunks...")
results = []
for c_def in chunks_def:
    print(f"\nProcessing {c_def['name']} ({c_def['slices'][0]} -> {c_def['slices'][-1]})...")
    r = run_vision_chunk(c_def)
    print(f"Done {c_def['name']} in {r['elapsed']:.2f}s:")
    print(f"  Cuts found: {len(r['ai_result'].get('candidate_cuts', []))}")
    print(f"  Excluded found: {len(r['ai_result'].get('excluded_regions', []))}")
    print(f"  Watermarks found: {len(r['ai_result'].get('watermarks', []))}")
    results.append(r)

with open(os.path.join(out_dir, "pipeline_raw_results.json"), "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2, ensure_ascii=False)

print("\nRaw results saved successfully.")
