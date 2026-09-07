import os
import json
import base64
import urllib.request
from PIL import Image
import io
import cv2
import numpy as np
import time

with open(r'C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\settings.json', 'r', encoding='utf-8') as f:
    s = json.load(f)

p2 = [p for p in s['ai']['providers'] if p['id'] == '9router_mt7b0gqy'][0]
base_url = p2['base_url'].rstrip('/') + '/chat/completions'
api_key = p2['api_key']
model = 'AGY'

input_dir = r'C:\MK_Studio\Cropped\session_bc04eccb58cc45aab325a39b21f6c7f7'
out_dir = r'C:\MK_Studio\Cropped\debug_watermark_run40'
os.makedirs(out_dir, exist_ok=True)

frames_test = [f"frame_{i:04d}.jpg" for i in range(21, 37)]  # 16 frames: allows 8x2 vs 4x4

prompt_template = """Analyze these comic/manhwa pages (Images 1 to {num_images} in order).
Strictly detect ONLY:
1. Scanlation team logos, badges, or mascot icons.
2. Website URLs, domain names (e.g., .com, .net, .org, .to), or discord/social links.
3. Translator/Editor credit stamps.

CRITICAL RULES:
- DO NOT touch speech bubbles, character dialogs, narration boxes, or story text.
- DO NOT touch comic sound effects (SFX, onomatopoeia, fight sounds).
- DO NOT touch background artwork or character drawings.
- Focus heavily on borders, top/bottom margins, and corners where logos typically sit.
- Coordinates must cover the ENTIRE logo/badge including any outer drop-shadow or border.

For each detected item, return:
- image_index: 1-based index (1 to {num_images} matching the provided image order)
- file_name: name of the image
- label: description of watermark/logo
- box_2d: [ymin, xmin, ymax, xmax] normalized coordinates in range 0..1000 (0 is top/left, 1000 is bottom/right).

If no watermarks exist, return empty array [].
Return ONLY valid JSON format:
{
  "watermarks": [
    {"image_index": 1, "file_name": "...", "label": "...", "box_2d": [ymin, xmin, ymax, xmax]}
  ]
}"""

def detect_batch(batch_files):
    content = [{"type": "text", "text": prompt_template.replace("{num_images}", str(len(batch_files)))}]
    
    for fn in batch_files:
        p = os.path.join(input_dir, fn)
        img = Image.open(p)
        w, h = img.size
        if w > 1280 or h > 1280:
            img.thumbnail((1280, 1280), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
        })
    
    payload = {
        "model": model,
        "stream": False,
        "messages": [{"role": "user", "content": content}]
    }
    
    req = urllib.request.Request(
        base_url,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0"},
        data=json.dumps(payload).encode("utf-8")
    )
    
    t0 = time.time()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                elapsed = time.time() - t0
                raw_text = data["choices"][0]["message"]["content"].strip()
                clean = raw_text
                if "```json" in clean:
                    clean = clean.split("```json")[1].split("```")[0]
                elif "```" in clean:
                    clean = clean.split("```")[1].split("```")[0]
                parsed = json.loads(clean.strip())
                return parsed.get("watermarks", []), elapsed
        except Exception as e:
            print(f"Attempt {attempt+1} failed: {e}")
            time.sleep(1)
    return [], time.time() - t0

def render_results(prefix, frames, wms_map):
    for fn in frames:
        orig = cv2.imread(os.path.join(input_dir, fn))
        h, w = orig.shape[:2]
        boxes = wms_map.get(fn, [])
        ann = orig.copy()
        clean = orig.copy()
        pad = 8
        mask = np.zeros((h, w), dtype=np.uint8)
        for b in boxes:
            ymin, xmin, ymax, xmax = b
            x0 = int(xmin * w / 1000)
            y0 = int(ymin * h / 1000)
            x1 = int(xmax * w / 1000)
            y1 = int(ymax * h / 1000)
            cv2.rectangle(ann, (x0, y0), (x1, y1), (0, 0, 255), 2)
            
            # Padded
            px0 = max(0, x0 - pad)
            py0 = max(0, y0 - pad)
            px1 = min(w, x1 + pad)
            py1 = min(h, y1 + pad)
            
            border = []
            if py0 > 0: border.extend(clean[py0-1, px0:px1].tolist())
            if py1 < h: border.extend(clean[py1, px0:px1].tolist())
            if px0 > 0: border.extend(clean[py0:py1, px0-1].tolist())
            if px1 < w: border.extend(clean[py0:py1, px1].tolist())
            if border:
                barr = np.array(border, dtype=np.float32)
                m = barr.mean(axis=0)
                v = np.mean(np.sum((barr - m)**2, axis=1))
                if v < 150.0:
                    clean[py0:py1, px0:px1] = m.astype(np.uint8)
                else:
                    mask[py0:py1, px0:px1] = 255
            else:
                mask[py0:py1, px0:px1] = 255
                
        if np.any(mask > 0):
            clean = cv2.inpaint(clean, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
            
        cv2.imwrite(os.path.join(out_dir, f"{prefix}_{fn[:-4]}_ann.jpg"), ann)
        cv2.imwrite(os.path.join(out_dir, f"{prefix}_{fn[:-4]}_clean.jpg"), clean)

# --- TEST BATCH SIZE 2 ---
print("=== BENCHMARK BATCH SIZE = 2 ===")
wms_b2 = {}
times_b2 = []
for i in range(0, len(frames_test), 2):
    b = frames_test[i:i+2]
    wms, el = detect_batch(b)
    times_b2.append(el)
    print(f"Batch 2: {b} -> {len(wms)} wms in {el:.2f}s ({el/2:.2f}s/frame)")
    for idx, fn in enumerate(b):
        boxes = [w["box_2d"] for w in wms if w.get("image_index") == idx+1]
        wms_b2[fn] = boxes

total_t2 = sum(times_b2)
print(f"Total time batch 2 for {len(frames_test)} frames: {total_t2:.2f}s ({total_t2/len(frames_test):.2f}s/frame)")

# --- TEST BATCH SIZE 4 ---
print("\n=== BENCHMARK BATCH SIZE = 4 ===")
wms_b4 = {}
times_b4 = []
for i in range(0, len(frames_test), 4):
    b = frames_test[i:i+4]
    wms, el = detect_batch(b)
    times_b4.append(el)
    print(f"Batch 4: {b} -> {len(wms)} wms in {el:.2f}s ({el/4:.2f}s/frame)")
    for idx, fn in enumerate(b):
        boxes = [w["box_2d"] for w in wms if w.get("image_index") == idx+1]
        wms_b4[fn] = boxes

total_t4 = sum(times_b4)
print(f"Total time batch 4 for {len(frames_test)} frames: {total_t4:.2f}s ({total_t4/len(frames_test):.2f}s/frame)")

# Compare detections
print("\n=== SO SÁNH PHÁT HIỆN GIỮA BATCH 2 VÀ BATCH 4 ===")
for fn in frames_test:
    b2_cnt = len(wms_b2.get(fn, []))
    b4_cnt = len(wms_b4.get(fn, []))
    diff = "DIFF" if b2_cnt != b4_cnt else "OK"
    print(f"[{diff}] {fn}: batch2={b2_cnt} boxes, batch4={b4_cnt} boxes")
    if b2_cnt != b4_cnt:
        print(f"   b2 boxes: {wms_b2.get(fn, [])}")
        print(f"   b4 boxes: {wms_b4.get(fn, [])}")

# Save renders for batch 4
render_results("b4", frames_test, wms_b4)
