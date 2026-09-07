import os
import json
import base64
import urllib.request
from PIL import Image
import io
import cv2
import numpy as np
import time

# 1. Load settings
with open(r'C:\Users\MaiThanhChu\AppData\Roaming\mk-studio-v2\settings.json', 'r', encoding='utf-8') as f:
    s = json.load(f)

p2 = [p for p in s['ai']['providers'] if p['id'] == '9router_mt7b0gqy'][0]
base_url = p2['base_url'].rstrip('/') + '/chat/completions'
api_key = p2['api_key']
model = 'AGY'

input_dir = r'C:\MK_Studio\Cropped\session_bc04eccb58cc45aab325a39b21f6c7f7'
out_dir = r'C:\MK_Studio\Cropped\debug_watermark_run20'
os.makedirs(out_dir, exist_ok=True)

frames = [f"frame_{i:04d}.jpg" for i in range(1, 21)]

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
    
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw_text = data["choices"][0]["message"]["content"].strip()
                
                clean = raw_text
                if "```json" in clean:
                    clean = clean.split("```json")[1].split("```")[0]
                elif "```" in clean:
                    clean = clean.split("```")[1].split("```")[0]
                parsed = json.loads(clean.strip())
                return parsed.get("watermarks", [])
        except Exception as e:
            print(f"Attempt {attempt+1} failed: {e}")
            time.sleep(1)
    return []

def apply_delogo(img, boxes):
    h, w = img.shape[:2]
    annotated = img.copy()
    cleaned = img.copy()
    
    # 1. Annotated image
    for b in boxes:
        ymin, xmin, ymax, xmax = b
        x0 = int(xmin * w / 1000)
        y0 = int(ymin * h / 1000)
        x1 = int(xmax * w / 1000)
        y1 = int(ymax * h / 1000)
        cv2.rectangle(annotated, (x0, y0), (x1, y1), (0, 0, 255), 2)
    
    # 2. Rust logic clone: border variance check -> flat fill or Telea inpaint
    pad = 8
    mask = np.zeros((h, w), dtype=np.uint8)
    
    for b in boxes:
        ymin, xmin, ymax, xmax = b
        x0 = max(0, int(xmin * w / 1000) - pad)
        y0 = max(0, int(ymin * h / 1000) - pad)
        x1 = min(w, int(xmax * w / 1000) + pad)
        y1 = min(h, int(ymax * h / 1000) + pad)
        if x1 <= x0 or y1 <= y0:
            continue
        
        # Sample border
        border = []
        if y0 > 0:
            border.extend(cleaned[y0-1, x0:x1].tolist())
        if y1 < h:
            border.extend(cleaned[y1, x0:x1].tolist())
        if x0 > 0:
            border.extend(cleaned[y0:y1, x0-1].tolist())
        if x1 < w:
            border.extend(cleaned[y0:y1, x1].tolist())
            
        if border:
            border_arr = np.array(border, dtype=np.float32)
            mean_col = border_arr.mean(axis=0)
            var_col = np.mean(np.sum((border_arr - mean_col)**2, axis=1))
            
            if var_col < 150.0:
                cleaned[y0:y1, x0:x1] = mean_col.astype(np.uint8)
            else:
                mask[y0:y1, x0:x1] = 255
        else:
            mask[y0:y1, x0:x1] = 255
            
    if np.any(mask > 0):
        cleaned = cv2.inpaint(cleaned, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
        
    return annotated, cleaned

print(f"Bắt đầu test 20 frame theo batch 2 ảnh...")
results = {}

# Batch size 2 like current backend
for i in range(0, len(frames), 2):
    batch = frames[i:i+2]
    print(f"\n--- Đang quét batch: {batch} ---")
    t0 = time.time()
    wms = detect_batch(batch)
    t1 = time.time()
    print(f"Quét xong trong {t1-t0:.2f}s, tìm thấy {len(wms)} watermark")
    
    for idx_in_batch, fn in enumerate(batch):
        f_idx = idx_in_batch + 1
        img_boxes = [w["box_2d"] for w in wms if w.get("image_index") == f_idx]
        img_labels = [w.get("label") for w in wms if w.get("image_index") == f_idx]
        results[fn] = {"boxes": img_boxes, "labels": img_labels}
        print(f"  [{fn}]: {len(img_boxes)} logo -> {img_labels}")
        
        orig_img = cv2.imread(os.path.join(input_dir, fn))
        ann, clean = apply_delogo(orig_img, img_boxes)
        
        cv2.imwrite(os.path.join(out_dir, f"{fn[:-4]}_ann.jpg"), ann)
        cv2.imwrite(os.path.join(out_dir, f"{fn[:-4]}_clean.jpg"), clean)

with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2, ensure_ascii=False)

print("\nHoàn tất 20 frame!")
