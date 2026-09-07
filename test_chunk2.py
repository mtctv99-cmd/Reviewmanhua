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
out_dir = r"C:\MK_Studio\Cropped\test_onepass_ai_crop"
os.makedirs(out_dir, exist_ok=True)

# Slices 0009 to 0016 (second sequence of manhwa)
files_to_stitch = [f"{i:04d}.webp" for i in range(9, 17)]
images = [Image.open(os.path.join(input_dir, fn)).convert("RGB") for fn in files_to_stitch]

w = 800
total_h = sum(im.size[1] for im in images)
stitched = Image.new("RGB", (w, total_h))
curr_y = 0
for im in images:
    stitched.paste(im, (0, curr_y))
    curr_y += im.size[1]

print(f"Stitched Chunk 2: {w}x{total_h}px from {len(files_to_stitch)} slices ({files_to_stitch[0]} -> {files_to_stitch[-1]})")

stitched.save(os.path.join(out_dir, "ref_stitched_chunk2.jpg"), quality=90)

# Ruler
ruler_w = 60
chunk_w = w + ruler_w
chunk_h = total_h
chunk_img = Image.new("RGB", (chunk_w, chunk_h), (35, 35, 35))
chunk_img.paste(stitched, (ruler_w, 0))

chunk_cv = np.array(chunk_img)
for pct in range(0, 101, 5):
    y_line = int(chunk_h * pct / 100.0)
    is_major = (pct % 10 == 0)
    line_len = 25 if is_major else 12
    color = (0, 215, 255) if is_major else (180, 180, 180)
    cv2.line(chunk_cv, (ruler_w - line_len, y_line), (ruler_w, y_line), color, 2 if is_major else 1)
    if is_major:
        cv2.putText(chunk_cv, f"{pct}%", (5, min(y_line + 5, chunk_h - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.35, color, 1)

chunk_with_ruler = Image.fromarray(chunk_cv)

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
  c. Excessive blank dead spaces (gutters larger than 15% of the height that have no art).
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
- Dimensions: {w}px width x {chunk_h}px height.
- Left ruler: 0% is top, 100% is bottom.
- Detect all candidate cuts, excluded regions, and watermarks/logos.
Return JSON only."""

api_img = chunk_with_ruler.copy()
api_w, api_h = api_img.size
if api_h > 2400:
    scale = 2400.0 / api_h
    api_img = api_img.resize((int(api_w * scale), 2400), Image.Resampling.BILINEAR)

buf = io.BytesIO()
api_img.save(buf, format="JPEG", quality=85)
b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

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

print(f"Calling Vision Model {model} for Chunk 2...")
t0 = time.time()
req = urllib.request.Request(
    base_url,
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0"},
    data=json.dumps(payload).encode("utf-8")
)

with urllib.request.urlopen(req, timeout=90) as resp:
    data = json.loads(resp.read().decode("utf-8"))

elapsed = time.time() - t0
print(f"Call completed in {elapsed:.2f}s")
raw_content = data["choices"][0]["message"]["content"].strip()
clean_json = raw_content
if "```json" in clean_json:
    clean_json = clean_json.split("```json")[1].split("```")[0]
elif "```" in clean_json:
    clean_json = clean_json.split("```")[1].split("```")[0]

result = json.loads(clean_json.strip())
print("\n=== AI VISION ONE-PASS RESULT (CHUNK 2) ===")
print(json.dumps(result, indent=2, ensure_ascii=False))

with open(os.path.join(out_dir, "ai_result_chunk2.json"), "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)

# Visualization
annotated = cv2.imread(os.path.join(out_dir, "ref_stitched_chunk2.jpg"))
cleaned = annotated.copy()
h, w = annotated.shape[:2]

# Excluded
overlay = annotated.copy()
for ex in result.get("excluded_regions", []):
    s_pct = ex["start_pct"]
    e_pct = ex["end_pct"]
    y0 = int(s_pct * h / 100.0)
    y1 = int(e_pct * h / 100.0)
    cv2.rectangle(overlay, (0, y0), (w, y1), (0, 0, 255), -1)
    cv2.putText(annotated, f"EXCLUDED: {ex.get('reason', '')}", (20, y0 + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
cv2.addWeighted(overlay, 0.25, annotated, 0.75, 0, annotated)

# Candidate cuts
for cut in result.get("candidate_cuts", []):
    pct = cut["pct"]
    y = int(pct * h / 100.0)
    cv2.line(annotated, (0, y), (w, y), (0, 255, 0), 4)
    cv2.putText(annotated, f"CUT {pct}%: {cut.get('reason', '')}", (20, max(25, y - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

# Watermarks & inpaint
mask = np.zeros((h, w), dtype=np.uint8)
pad = 8
for wm in result.get("watermarks", []):
    box = wm["box_2d"]
    ymin, xmin, ymax, xmax = box
    y0 = int(ymin * h / 1000.0)
    x0 = int(xmin * w / 1000.0)
    y1 = int(ymax * h / 1000.0)
    x1 = int(xmax * w / 1000.0)
    cv2.rectangle(annotated, (x0, y0), (x1, y1), (0, 215, 255), 2)
    cv2.putText(annotated, wm.get("label", "logo"), (x0, max(15, y0 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 215, 255), 1)
    
    px0 = max(0, x0 - pad)
    py0 = max(0, y0 - pad)
    px1 = min(w, x1 + pad)
    py1 = min(h, y1 + pad)
    
    border = []
    if py0 > 0: border.extend(cleaned[py0-1, px0:px1].tolist())
    if py1 < h: border.extend(cleaned[py1, px0:px1].tolist())
    if px0 > 0: border.extend(cleaned[py0:py1, px0-1].tolist())
    if px1 < w: border.extend(cleaned[py0:py1, px1].tolist())
    
    if border:
        barr = np.array(border, dtype=np.float32)
        m = barr.mean(axis=0)
        v = np.mean(np.sum((barr - m)**2, axis=1))
        if v < 150.0:
            cleaned[py0:py1, px0:px1] = m.astype(np.uint8)
        else:
            mask[py0:py1, px0:px1] = 255
    else:
        mask[py0:py1, px0:px1] = 255

if np.any(mask > 0):
    cleaned = cv2.inpaint(cleaned, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)

header_h = 50
combo = np.zeros((h + header_h, w * 2 + 20, 3), dtype=np.uint8)
combo.fill(30)
cv2.putText(combo, "CHUNK 2: CUTS (Xanh) + WATERMARK (Vang)", (30, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 215, 255), 2)
cv2.putText(combo, "KET QUA INPAINTED SAU KHI XOA LOGO", (w + 40, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
combo[header_h:, :w] = annotated
combo[header_h:, w+20:] = cleaned

cv2.imwrite(os.path.join(out_dir, "visualization_chunk2.jpg"), combo)
print(f"Visualization Chunk 2 saved to: {os.path.join(out_dir, 'visualization_chunk2.jpg')}")
