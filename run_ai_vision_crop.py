import urllib.request
import json
import base64
import os
import re
from PIL import Image, ImageDraw, ImageFont

def analyze_chunk_with_ai(img_path, out_vis_path, out_frames_dir):
    print(f"=== Đang đọc ảnh: {img_path} ===")
    with open(img_path, 'rb') as f:
        b64 = base64.b64encode(f.read()).decode('utf-8')

    prompt = """Bạn là AI chuyên gia cắt ghép truyện tranh Webtoon / Manhua để làm video dọc (9:16 hoặc 1:1).
Ảnh gửi kèm là một dải truyện dài ghép dọc, mép trái (0 đến 60px) có THƯỚC ĐO TỶ LỆ PHẦN TRĂM 0% đến 100%.

Nhiệm vụ của bạn:
1. EXCLUDED_RANGES (Vùng LOẠI BỎ):
- Tìm các khoảng Y (%) chứa: Banner quảng cáo web truyện, logo website, credit nhóm dịch, thông tin donate, hoặc panel bìa giới thiệu không thuộc mạch truyện tranh chính.
- Mỗi vùng gồm: start_pct, end_pct, reason. Nếu không có vùng nào cần loại bỏ thì để mảng rỗng [].

2. CUTS (Vị trí DAO CẮT phân chia panel):
- Xác định các vị trí % Y để cắt phần truyện chính thành các khung tranh (panel) riêng lẻ hoàn chỉnh.
- QUY TẮC BẮT BUỘC:
  + Vị trí dao cắt PHẢI nằm tại KHE TRẮNG / KHE RỖNG giữa 2 khung tranh hoặc ranh giới phân cảnh.
  + TUYỆT ĐỐI KHÔNG cắt đè lên bong bóng thoại, câu thoại, mặt nhân vật hay chi tiết quan trọng.
  + Nhìn vào THƯỚC ĐO PHẦN TRĂM ở mép trái để đọc chính xác giá trị % (ví dụ: 18.5, 34.0, 52.3, 76.8).
  + Mỗi khung tranh sau khi cắt nên có chiều cao hợp lý để xem trên màn hình video.

YÊU CẦU ĐẦU RA:
Trả về kết quả DUY NHẤT bằng JSON hợp lệ theo đúng cấu trúc sau (không kèm text giải thích ngoài JSON):
{
  "excluded_ranges": [
    {"start_pct": 0.0, "end_pct": 5.0, "reason": "Banner quảng cáo"}
  ],
  "cuts": [
    {"pct": 25.0, "reason": "Khe trắng giữa 2 panel"},
    {"pct": 60.5, "reason": "Khe trắng phân cảnh"}
  ]
}"""

    req_body = {
        'model': 'gemini-1.5-flash',
        'messages': [
            {
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': prompt},
                    {
                        'type': 'image_url',
                        'image_url': {
                            'url': f'data:image/jpeg;base64,{b64}'
                        }
                    }
                ]
            }
        ],
        'temperature': 0.1
    }

    url = 'https://gemini.maika.sbs/v1/chat/completions'
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Authorization': 'Bearer dummy'
    }

    print("=== Đang gửi yêu cầu Vision tới Gemini 3.7 Flash... ===")
    req = urllib.request.Request(url, data=json.dumps(req_body).encode('utf-8'), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read().decode('utf-8'))
        content = res['choices'][0]['message']['content'].strip()
        print("Raw response từ AI:\n", content)
        
        # Parse JSON clean
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(0))
        else:
            data = json.loads(content)

    print("\n=== AI PARSED JSON THÀNH CÔNG ===")
    print(json.dumps(data, indent=2, ensure_ascii=False))

    # Render Visual Overlay
    orig = Image.open(img_path)
    W, H = orig.size
    overlay = orig.copy()
    draw = ImageDraw.Draw(overlay, 'RGBA')

    try:
        font = ImageFont.truetype('arial.ttf', 16)
        font_sm = ImageFont.truetype('arial.ttf', 13)
    except:
        font = ImageFont.load_default()
        font_sm = font

    # 1. Draw Excluded Ranges (Red overlay)
    for ex in data.get('excluded_ranges', []):
        y1 = int(H * ex['start_pct'] / 100.0)
        y2 = int(H * ex['end_pct'] / 100.0)
        draw.rectangle([60, y1, W, y2], fill=(255, 0, 0, 90), outline=(255, 0, 0, 240), width=2)
        reason_txt = f"LOẠI BỎ ({ex['start_pct']}% - {ex['end_pct']}%): {ex.get('reason','')}"
        draw.rectangle([65, y1 + 5, 65 + min(len(reason_txt)*8 + 20, 500), y1 + 28], fill=(200, 0, 0, 230))
        draw.text((70, y1 + 7), reason_txt, fill=(255, 255, 255), font=font_sm)

    # 2. Draw Cuts (Neon Orange Cutline + Badge)
    cuts = sorted([c['pct'] for c in data.get('cuts', [])])
    for cut_pct in cuts:
        y = int(H * cut_pct / 100.0)
        draw.line([0, y-1, W, y-1], fill=(0, 0, 0, 220), width=1)
        draw.line([0, y, W, y], fill=(249, 115, 22, 255), width=3) # neon orange
        draw.line([0, y+2, W, y+2], fill=(0, 0, 0, 220), width=1)
        
        badge_txt = f"DAO CẮT {cut_pct:.1f}%"
        draw.rectangle([W - 130, y - 11, W - 10, y + 11], fill=(249, 115, 22, 255), outline=(0, 0, 0, 255), width=1)
        draw.text((W - 120, y - 8), badge_txt, fill=(255, 255, 255), font=font)

    overlay.convert('RGB').save(out_vis_path, quality=95)
    print(f"\n[OK] Đã xuất ảnh trực quan AI Vision: {out_vis_path}")

    # 3. Slicing actual frame images
    os.makedirs(out_frames_dir, exist_ok=True)
    all_bounds = sorted(list(set([0.0] + cuts + [100.0])))
    frame_idx = 1
    raw_strip = orig.crop((60, 0, W, H)) # remove ruler
    strip_w, strip_h = raw_strip.size

    for i in range(len(all_bounds) - 1):
        s_pct = all_bounds[i]
        e_pct = all_bounds[i+1]
        
        mid_pct = (s_pct + e_pct) / 2.0
        is_excluded = any(ex['start_pct'] <= mid_pct <= ex['end_pct'] for ex in data.get('excluded_ranges', []))
        if is_excluded:
            print(f"Bỏ qua đoạn bị loại bỏ: {s_pct:.1f}% -> {e_pct:.1f}%")
            continue
            
        y_top = int(strip_h * s_pct / 100.0)
        y_bot = int(strip_h * e_pct / 100.0)
        if y_bot - y_top < 30:
            continue
            
        frame_img = raw_strip.crop((0, y_top, strip_w, y_bot))
        frame_path = os.path.join(out_frames_dir, f"frame_{frame_idx:02d}.jpg")
        frame_img.save(frame_path, quality=95)
        print(f"  -> Đã xuất panel frame_{frame_idx:02d}.jpg ({s_pct:.1f}% -> {e_pct:.1f}%), kích thước: {frame_img.size}")
        frame_idx += 1

if __name__ == '__main__':
    print("--- BẮT ĐẦU TEST CHUNK 2 (Panel truyện chính) ---")
    analyze_chunk_with_ai(
        r'C:\Users\MaiThanhChu\Desktop\chunk_chap51_p2.jpg',
        r'C:\Users\MaiThanhChu\Desktop\ai_vision_crop_visual_p2.jpg',
        r'C:\Users\MaiThanhChu\Desktop\ai_vision_frames_p2'
    )
