import os
import json
import base64
import urllib.request
import io
import cv2
import numpy as np
import time
from PIL import Image

# 1. Config AI Provider
with open(r'C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\settings.json', 'r', encoding='utf-8') as f:
    s = json.load(f)

p2 = [p for p in s['ai']['providers'] if p['id'] == '9router_mt7b0gqy'][0]
base_url = p2['base_url'].rstrip('/') + '/chat/completions'
api_key = p2['api_key']
model = 'AGY'

input_dir = r"G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\image\51-100"
out_dir = r"C:\MK_Studio\Cropped\test_onepass_ai_crop"
os.makedirs(out_dir, exist_ok=True)

# Build a test strip from raw webp slices
# Slice 0001 to 0008 (total height ~ 4300px)
files_to_stitch = [f"{i:04d}.webp" for i in range(1, 9)]
images = [Image.open(os.path.join(input_dir, fn)).convert("RGB") for fn in files_to_stitch]

w = 800
total_h = sum(im.size[1] for im in images)
stitched = Image.new("RGB", (w, total_h))
y_offsets = []
curr_y = 0
for im in images:
    y_offsets.append(curr_y)
    stitched.paste(im, (0, curr_y))
    curr_y += im.size[1]

print(f"Stitched test strip: {w}x{total_h}px from {len(files_to_stitch)} slices")

# Save stitched reference
stitched.save(os.path.join(out_dir, "ref_stitched.jpg"), quality=90)

# Create chunk with visual ruler on left (60px ruler)
ruler_w = 60
chunk_w = w + ruler_w
chunk_h = total_h
chunk_img = Image.new("RGB", (chunk_w, chunk_h), (35, 35, 35))
chunk_img.paste(stitched, (ruler_w, 0))

# Draw percentage ticks on the ruler
chunk_cv = np.array(chunk_img)
for pct in range(0, 101, 5):
    y_line = int(chunk_h * pct / 100.0)
    is_major = (pct % 10 == 0)
    line_len = 25 if is_major else 12
    color = (0, 215, 255) if is_major else (180, 180, 180) # BGR
    cv2.line(chunk_cv, (ruler_w - line_len, y_line), (ruler_w, y_line), color, 2 if is_major else 1)
    if is_major:
        cv2.putText(chunk_cv, f"{pct}%", (5, min(y_line + 5, chunk_h - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.35, color, 1)

chunk_with_ruler = Image.fromarray(chunk_cv)
chunk_with_ruler.save(os.path.join(out_dir, "chunk_with_ruler.jpg"), quality=85)

# Prompt ONE-PASS: Cuts + Excluded Regions + Watermarks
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

# Downscale for API if chunk_h > 2400 to keep high clarity while fitting multimodal limits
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

print(f"Calling Vision Model {model} via {base_url}...")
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
print("\n=== AI VISION ONE-PASS RESULT ===")
print(json.dumps(result, indent=2, ensure_ascii=False))

with open(os.path.join(out_dir, "ai_result.json"), "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
