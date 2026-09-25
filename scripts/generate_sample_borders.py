import os
import math
from PIL import Image, ImageDraw, ImageFilter

os.makedirs("test_output/borders", exist_ok=True)
W, H = 1280, 720

def create_tu_tien_border():
    """Phong cách 1: Tu tiên / Cổ trang / Tiên hiệp (Viền vàng kim cổ phong, hoa văn 4 góc)"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Outer border (dark gold)
    pad1 = 12
    draw.rectangle([pad1, pad1, W - pad1, H - pad1], outline=(180, 135, 40, 220), width=3)
    
    # Inner border (light gold)
    pad2 = 18
    draw.rectangle([pad2, pad2, W - pad2, H - pad2], outline=(235, 190, 80, 180), width=1)
    
    # Very thin inner accent
    pad3 = 24
    draw.rectangle([pad3, pad3, W - pad3, H - pad3], outline=(255, 215, 100, 100), width=1)
    
    # 4 Corner ornaments (Traditional cloud/scroll brackets)
    corner_size = 55
    corners = [
        (pad1, pad1, 1, 1),           # Top-Left
        (W - pad1, pad1, -1, 1),       # Top-Right
        (pad1, H - pad1, 1, -1),       # Bottom-Left
        (W - pad1, H - pad1, -1, -1),  # Bottom-Right
    ]
    
    for cx, cy, dx, dy in corners:
        # Corner solid backing
        pts = [(cx, cy), (cx + dx * corner_size, cy), (cx + dx * (corner_size - 15), cy + dy * 6),
               (cx + dx * 6, cy + dy * (corner_size - 15)), (cx, cy + dy * corner_size)]
        draw.polygon(pts, fill=(212, 160, 48, 230))
        
        # Corner inner detail lines
        draw.line([(cx + dx * 8, cy + dy * 8), (cx + dx * (corner_size - 10), cy + dy * 8)], fill=(255, 240, 150, 240), width=2)
        draw.line([(cx + dx * 8, cy + dy * 8), (cx + dx * 8, cy + dy * (corner_size - 10))], fill=(255, 240, 150, 240), width=2)
        
        # Diamond gem at corner
        gx, gy = cx + dx * 18, cy + dy * 18
        gem_r = 5
        draw.polygon([(gx, gy - gem_r), (gx + gem_r, gy), (gx, gy + gem_r), (gx - gem_r, gy)], fill=(180, 40, 30, 240))
        
    # Top and Bottom center ornaments
    for y_pos, dy in [(pad1, 1), (H - pad1, -1)]:
        mx = W // 2
        draw.polygon([(mx - 30, y_pos), (mx + 30, y_pos), (mx, y_pos + dy * 12)], fill=(212, 160, 48, 230))
        draw.ellipse([mx - 4, y_pos + dy * 2 - 4, mx + 4, y_pos + dy * 2 + 4], fill=(180, 40, 30, 240))

    img.save("test_output/borders/border_1_tutien_gold.png")
    print("Created border_1_tutien_gold.png")

def create_cyberpunk_hud_border():
    """Phong cách 2: Sci-Fi / Cyberpunk / Thợ săn / Hệ thống (Tech HUD corner brackets)"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cyan = (0, 230, 255, 220)
    cyan_dim = (0, 200, 230, 120)
    amber = (255, 175, 0, 230)
    
    # Subtle outer grid frame
    m = 16
    draw.rectangle([m, m, W - m, H - m], outline=(20, 40, 60, 140), width=1)
    
    # 4 Corner heavy tech brackets
    blen = 70
    bw = 4
    corners = [
        (m, m, 1, 1),
        (W - m, m, -1, 1),
        (m, H - m, 1, -1),
        (W - m, H - m, -1, -1),
    ]
    for cx, cy, dx, dy in corners:
        # L-brackets
        draw.line([(cx, cy), (cx + dx * blen, cy)], fill=cyan, width=bw)
        draw.line([(cx, cy), (cx, cy + dy * blen)], fill=cyan, width=bw)
        # Inner corner notch
        draw.line([(cx + dx * 10, cy + dy * 10), (cx + dx * 30, cy + dy * 10)], fill=amber, width=2)
        draw.line([(cx + dx * 10, cy + dy * 10), (cx + dx * 10, cy + dy * 30)], fill=amber, width=2)
        # Corner tiny crosshair
        draw.ellipse([cx + dx * 20 - 2, cy + dy * 20 - 2, cx + dx * 20 + 2, cy + dy * 20 + 2], fill=cyan)
        
    # Ruler tick marks along top & bottom
    for i in range(15):
        tx = W // 2 - 140 + i * 20
        draw.line([(tx, m), (tx, m + (6 if i % 5 == 0 else 3))], fill=cyan_dim, width=1)
        draw.line([(tx, H - m), (tx, H - m - (6 if i % 5 == 0 else 3))], fill=cyan_dim, width=1)
        
    # Center tech labels simulation (tiny blocks)
    draw.rectangle([W//2 - 40, m - 2, W//2 + 40, m + 3], fill=amber)
    draw.rectangle([W//2 - 40, H - m - 3, W//2 + 40, H - m + 2], fill=amber)

    img.save("test_output/borders/border_2_cyber_hud.png")
    print("Created border_2_cyber_hud.png")

def create_manga_comic_border():
    """Phong cách 3: Manga / Comic Panel (Khung truyện tranh cách điệu, vệt mực nghệ thuật)"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Deep comic border with solid matte black edge and crisp inner white line
    # Top and bottom bars (24px)
    draw.rectangle([0, 0, W, 22], fill=(12, 12, 16, 245))
    draw.rectangle([0, H - 22, W, H], fill=(12, 12, 16, 245))
    # Left and right bars (22px)
    draw.rectangle([0, 0, 22, H], fill=(12, 12, 16, 245))
    draw.rectangle([W - 22, 0, W, H], fill=(12, 12, 16, 245))
    
    # White inner comic line
    draw.rectangle([21, 21, W - 21, H - 21], outline=(255, 255, 255, 220), width=2)
    # Secondary faint hairline
    draw.rectangle([26, 26, W - 26, H - 26], outline=(200, 200, 200, 80), width=1)
    
    # Manga diagonal slash accents at 4 corners
    for cx, cy, dx, dy in [(22, 22, 1, 1), (W - 22, 22, -1, 1), (22, H - 22, 1, -1), (W - 22, H - 22, -1, -1)]:
        draw.polygon([(cx, cy), (cx + dx * 24, cy), (cx, cy + dy * 24)], fill=(255, 255, 255, 230))
        draw.line([(cx + dx * 30, cy), (cx, cy + dy * 30)], fill=(12, 12, 16, 255), width=2)

    img.save("test_output/borders/border_3_manga_panel.png")
    print("Created border_3_manga_panel.png")

def create_neon_gamer_border():
    """Phong cách 4: Minimalist Neon Gradient (Khung đôi tối giản bo góc, sang trọng)"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Subtle dark cinematic frame
    f = 14
    # Rounded rectangle border with nice purple-pink neon feel
    draw.rounded_rectangle([f, f, W - f, H - f], radius=16, outline=(190, 40, 220, 200), width=3)
    draw.rounded_rectangle([f + 6, f + 6, W - f - 6, H - f - 6], radius=12, outline=(60, 160, 255, 140), width=1)
    
    # 4 Corner glow dots
    for cx, cy in [(f + 20, f + 20), (W - f - 20, f + 20), (f + 20, H - f - 20), (W - f - 20, H - f - 20)]:
        draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=(255, 100, 200, 240))

    img.save("test_output/borders/border_4_neon_minimal.png")
    print("Created border_4_neon_minimal.png")

create_tu_tien_border()
create_cyberpunk_hud_border()
create_manga_comic_border()
create_neon_gamer_border()
