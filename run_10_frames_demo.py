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
out_dir = r'C:\MK_Studio\Cropped\test_10_frames_review'
os.makedirs(out_dir, exist_ok=True)

# 10 frames to test: 37 to 46
frames = [f"frame_{i:04d}.jpg" for i in range(37, 47)]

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
        print(f"Lỗi gọi vision: {e}")
        return [], time.time() - t0

def delogo_and_compare(fn, boxes, labels):
    orig_path = os.path.join(input_dir, fn)
    orig = cv2.imread(orig_path)
    h, w = orig.shape[:2]
    
    annotated = orig.copy()
    cleaned = orig.copy()
    pad = 8
    mask = np.zeros((h, w), dtype=np.uint8)
    
    for b in boxes:
        ymin, xmin, ymax, xmax = b
        x0 = int(xmin * w / 1000)
        y0 = int(ymin * h / 1000)
        x1 = int(xmax * w / 1000)
        y1 = int(ymax * h / 1000)
        cv2.rectangle(annotated, (x0, y0), (x1, y1), (0, 0, 255), 2)
        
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
        
    # Tạo ảnh so sánh Side-by-Side: Trái (Gốc + Đánh dấu) | Phải (Đã xóa logo)
    # Thêm nhãn header
    header_h = 40
    combo = np.zeros((h + header_h, w * 2 + 10, 3), dtype=np.uint8)
    combo.fill(30)
    
    cv2.putText(combo, f"GOC (Phat hien: {len(boxes)} logo)", (20, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 165, 255), 2)
    cv2.putText(combo, "KET QUA DA XOA LOGO (CLEAN)", (w + 20, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    
    combo[header_h:, :w] = annotated
    combo[header_h:, w+10:] = cleaned
    
    side_by_side_path = os.path.join(out_dir, f"compare_{fn[:-4]}.jpg")
    cv2.imwrite(side_by_side_path, combo)
    cv2.imwrite(os.path.join(out_dir, f"clean_{fn[:-4]}.jpg"), cleaned)
    return side_by_side_path

print(f"Quét 10 frame: {frames[0]} -> {frames[-1]}")
batch_size = 4
total_wms = 0
results_summary = []

for i in range(0, len(frames), batch_size):
    chunk = frames[i:i+batch_size]
    print(f"Batch: {chunk}...")
    wms, el = detect_batch(chunk)
    print(f"  -> Xong trong {el:.2f}s ({len(wms)} logo)")
    for idx, fn in enumerate(chunk):
        f_idx = idx + 1
        b_boxes = [w["box_2d"] for w in wms if w.get("image_index") == f_idx]
        b_labels = [w.get("label", "watermark") for w in wms if w.get("image_index") == f_idx]
        total_wms += len(b_boxes)
        p = delogo_and_compare(fn, b_boxes, b_labels)
        results_summary.append({
            "frame": fn,
            "count": len(b_boxes),
            "labels": b_labels,
            "compare_img": p
        })
        print(f"    [{fn}] {len(b_boxes)} logo: {b_labels}")

with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
    json.dump(results_summary, f, indent=2, ensure_ascii=False)

print(f"\nHOAN TAT 10 FRAME! Tong logo da xoa: {total_wms}")
