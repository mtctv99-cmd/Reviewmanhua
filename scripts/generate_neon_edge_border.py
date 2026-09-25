import os
from PIL import Image, ImageDraw, ImageFilter

os.makedirs("test_output/borders", exist_ok=True)
W, H = 1280, 720

def create_neon_flush_edge():
    """Viền Neon tối giản sát mép màn hình (2-4px từ mép)"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # 1. Viền ngoài sát mép (margin = 3px)
    m1 = 3
    # Đường chính tím/hồng neon
    draw.rounded_rectangle([m1, m1, W - m1, H - m1], radius=8, outline=(220, 50, 240, 230), width=3)
    
    # 2. Viền phụ xanh neon bên trong (margin = 7px)
    m2 = 7
    draw.rounded_rectangle([m2, m2, W - m2, H - m2], radius=6, outline=(0, 220, 255, 180), width=1)
    
    # 3. 4 góc công nghệ / neon accent sát góc
    corner_len = 36
    # Top-Left
    draw.line([(m1, m1), (m1 + corner_len, m1)], fill=(255, 100, 255, 255), width=4)
    draw.line([(m1, m1), (m1, m1 + corner_len)], fill=(255, 100, 255, 255), width=4)
    draw.ellipse([m1 + 8, m1 + 8, m1 + 14, m1 + 14], fill=(0, 240, 255, 255))
    
    # Top-Right
    draw.line([(W - m1, m1), (W - m1 - corner_len, m1)], fill=(255, 100, 255, 255), width=4)
    draw.line([(W - m1, m1), (W - m1, m1 + corner_len)], fill=(255, 100, 255, 255), width=4)
    draw.ellipse([W - m1 - 14, m1 + 8, W - m1 - 8, m1 + 14], fill=(0, 240, 255, 255))
    
    # Bottom-Left
    draw.line([(m1, H - m1), (m1 + corner_len, H - m1)], fill=(255, 100, 255, 255), width=4)
    draw.line([(m1, H - m1), (m1, H - m1 - corner_len)], fill=(255, 100, 255, 255), width=4)
    draw.ellipse([m1 + 8, H - m1 - 14, m1 + 14, H - m1 - 8], fill=(0, 240, 255, 255))
    
    # Bottom-Right
    draw.line([(W - m1, H - m1), (W - m1 - corner_len, H - m1)], fill=(255, 100, 255, 255), width=4)
    draw.line([(W - m1, H - m1), (W - m1, H - m1 - corner_len)], fill=(255, 100, 255, 255), width=4)
    draw.ellipse([W - m1 - 14, H - m1 - 14, W - m1 - 8, H - m1 - 8], fill=(0, 240, 255, 255))
    
    # 4. Điểm nhấn trung tâm cạnh trên & cạnh dưới sát mép
    mid_x = W // 2
    draw.line([(mid_x - 30, m1), (mid_x + 30, m1)], fill=(0, 240, 255, 255), width=3)
    draw.line([(mid_x - 30, H - m1), (mid_x + 30, H - m1)], fill=(0, 240, 255, 255), width=3)

    out_path = "test_output/borders/border_neon_flush_edge.png"
    img.save(out_path)
    print("Generated:", out_path)

create_neon_flush_edge()
