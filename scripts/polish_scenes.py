import json
import re
import os

def polish_text(text):
    if not text:
        return text

    # 1. Names & specific manhwa terms (Hán-Việt)
    name_map = [
        (r'\bChu\s+[Ll]ão\s+[Mm]a\b', 'Sở Lão Ma'),
        (r'\bChu\s+[Ll]ão\s+[Ll]ục\b', 'Sở Lão Lục'),
        (r'\bChu\s+[Ll]ão\b', 'Sở Lão'),
        (r'\bChu\s+[Hh]ưu\b', 'Sở Hưu'),
        (r'\bChu\s+[Tt]u\b', 'Sở Hưu'),
        (r'\bChu\s+[Kk]hinh\b', 'Sở Hưu'),
        (r'\bChu\s+[Kk]hưu\b', 'Sở Hưu'),
        (r'\bChu\s+[Kk]hâu\b', 'Sở Hưu'),
        (r'\bChu\s+[Hh]iu\b', 'Sở Hưu'),
        (r'\bChu\s+[Hh]oot\b', 'Sở Hưu'),
        (r'\bChu\s+[Dd]ịch\b', 'Sở Dịch'),
        (r'\bChu\s+[Dd]ật\b', 'Sở Dật'),
        (r'\bChu\s+[Ll]ong\b', 'Sở Long'),
        (r'\bChu\s+[Nn]gọc\b', 'Sở Ngọc'),
        (r'\bChu\s+[Cc]uồng\b', 'Sở Cuồng'),
        (r'\bChu\s+[Vv]ân\s+Phi\b', 'Sở Vân Phi'),
        (r'\bChu\s+[Bb]ăng\b', 'Sở Băng'),
        (r'\bChu\s+[Kk]hôi\b', 'Sở Khôi'),
        (r'\bChu\s+[Bb]ích\b', 'Sở Bích'),
        (r'\bChu\s+[Tt]ố\b', 'Sở Tố'),
        (r'\bXuyên\s+Mộng\s+Điệp\b', 'Tề Mộng Điệp'),
        (r'\bVân\s+Vân\s+Phong\b', 'Vân Hà Phong'),
        (r'\bVân\s+Lộ\s+Phong\b', 'Vân Hà Phong'),
        (r'\bhệ thống Tu Ngụy\b', 'hệ thống Ngụy Quân Tử'),
        (r'\bdễ dàng go die\b', 'dễ dàng ngã xuống'),
        (r'\bgo die\b', 'bỏ mạng'),
        (r'\bcông cụ nhân\b', 'kẻ chịu tội thay'),
    ]
    for p, r in name_map:
        text = re.sub(p, r, text)

    # Specific fixes for Sở Hưu and Tề Mộng Điệp pairs
    text = re.sub(r'nữ tử tóc trắng quát lớn:\s*\"([^\"]*nghịch đồ[^\"]*)\"', r'Tề Mộng Điệp quát lớn: "\1"', text)
    text = re.sub(r'nữ tử tóc trắng y phục trễ nải', 'Tề Mộng Điệp y phục trễ nải', text)
    text = re.sub(r'gã nam tử tóc đen chỉ mỉm', 'Sở Hưu chỉ mỉm', text)
    text = re.sub(r'nam tử tóc đen chỉ mỉm', 'Sở Hưu chỉ mỉm', text)

    # 2. Visual clothing & cheap body tags -> natural context roles
    visual_map = [
        # Enemies / mob / attackers
        (r'\bGã hói gầm vang:', 'Đám tu sĩ chính đạo phẫn nộ gầm vang:'),
        (r'\bGã hói\b', 'Gã tu sĩ'),
        (r'\bgã hói\b', 'gã tu sĩ'),
        (r'\bvị lão giả hói đầu\b', 'vị lão giả'),
        (r'\bNữ tử áo hồng mắt ngấn lệ phẫn uất thét lớn:', 'Phía sau, một nữ đệ tử căm phẫn thét lên:'),
        (r'\bnàng tiểu thư áo hồng\b', 'nàng thiếu nữ'),
        (r'\bNữ tử áo hồng\b', 'Nữ tử'),
        (r'\bnữ tử áo hồng\b', 'nữ tử'),
        (r'\bthiếu nữ váy hồng\b', 'thiếu nữ'),
        (r'\bthiếu nữ áo hồng\b', 'thiếu nữ'),
        (r'\bthiếu nữ áo đen\b', 'thiếu nữ'),
        (r'\bthiếu nữ áo xanh\b', 'thiếu nữ'),
        (r'\bGã cơ bắp cười gằn chốt hạ:', 'Tên đầu sỏ vây hãm cười gằn:'),
        (r'\bGã cơ bắp\b', 'Gã tráng hán'),
        (r'\bgã cơ bắp\b', 'gã tráng hán'),
        (r'\btên đệ tử áo xanh\b', 'tên đệ tử'),
        (r'\bnam tử áo xanh\b', 'thanh niên'),
        (r'\bnam tử y phục xanh\b', 'thanh niên'),
        (r'\bnam tử áo lam\b', 'thanh niên'),
        (r'\bthanh niên áo lam\b', 'gã tu sĩ'),
        (r'\bnam tử áo vàng\b', 'nam tử'),
        (r'\bgã áo vàng\b', 'gã'),
        (r'\bnam tử áo nâu\b', 'nam tử'),
        (r'\bnam tử y phục nâu\b', 'nam tử'),
        (r'\bgã áo nâu\b', 'gã'),
        (r'\bnam tử áo xám\b', 'nam tử'),
        (r'\bgã áo xám\b', 'gã'),
        (r'\blão giả áo lục\b', 'lão giả'),
        (r'\bả râu dài\b', 'lão nhân râu dài'),
        (r'\blão râu dài\b', 'lão nhân râu dài'),
        (r'\bgã áo đen cười\b', 'gã cười khẩy'),
        (r'\bgã áo đen\b', 'hắn'),
        (r'\bngười áo đen\b', 'hắn'),
        (r'\bngười áo choàng đen\b', 'kẻ bí ẩn'),
        (r'\bngười mặc áo choàng\b', 'kẻ bí ẩn'),
        (r'\bngười mặc áo trắng\b', 'nam tử áo trắng'),
        (r'\btu sĩ mặc y phục\b', 'tu sĩ'),
        (r'\bnam tử y phục đen tím\b', 'nam tử'),
        (r'\bnam tử y phục đen\b', 'hắn'),
        (r'\bgã hắc y\b', 'hắn'),
        (r'\bgã tóc nâu\b', 'hắn'),
        (r'\bnam tử tóc nâu\b', 'nam tử'),
        (r'\bgã áo đỏ đen\b', 'hắn'),
        (r'\bgã áo đỏ\b', 'đối phương'),
        (r'\bgã áo xanh\b', 'đối phương'),
        (r'\btên công cụ kia\b', 'tên ngốc kia'),
    ]
    for p, r in visual_map:
        text = re.sub(p, r, text)

    # 3. Fragmented dialogue bridge
    def merge_quotes_match(m):
        q1 = m.group(1).strip()
        q2 = m.group(2).strip()
        sep = ', '
        if q1.endswith(('...', '…')):
            q1 = q1.rstrip('.… ')
            sep = '... '
        elif q1.endswith(('!', '?')):
            if q1.startswith(('Nếu ', 'Nghĩ ta ')):
                q1 = q1.rstrip('!? ')
                sep = ', '
            else:
                sep = ' '
        else:
            q1 = q1.rstrip('. ')

        # Lowercase q2 first letter unless proper noun
        if q2 and q2[0].isupper() and sep != ' ':
            proper_prefixes = ('Sở', 'Tề', 'Thái', 'Đại', 'Chư', 'Hệ', 'Vân', 'Trấn', 'Thiên', 'Hoang', 'Tiểu', 'Bản')
            if not any(q2.startswith(pref) for pref in proper_prefixes):
                q2 = q2[0].lower() + q2[1:]
        return f'"{q1}{sep}{q2}"'

    text = re.sub(r'\"([^\"]+)\"\s+(?:Gã|Hắn|Nàng)\s+gằn giọng:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+(?:Nàng|Hắn)\s+nghiến răng:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+rồi\s+(?:đắc ý\s+)?tiếp lời:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+rồi\s+gằn giọng khẳng định:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+rồi\s+ngỡ ngàng nhận ra:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+Hắn\s+quét\s+mắt[^\"]+:\s+\"([^\"]+)\"', merge_quotes_match, text)
    text = re.sub(r'\"([^\"]+)\"\s+Hắn\s+ngửa\s+đầu[^\"]+:\s+\"([^\"]+)\"', merge_quotes_match, text)

    # Clean double spaces or broken formatting
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def process_chunk(start_idx, end_idx):
    proj_path = r'G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\project\full Nghịch Đồ Này Mới Không Phải Là Thánh Tử! 1-200.mk'
    with open(proj_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    all_scenes = data['chapters'][0]['scenes']
    actual_end = min(end_idx, len(all_scenes))
    chunk_scenes = all_scenes[start_idx:actual_end]

    modified = 0
    samples = []
    for i, sc in enumerate(chunk_scenes):
        global_idx = start_idx + i
        orig = sc.get('narration_text', '')
        new_text = polish_text(orig)
        if new_text != orig:
            modified += 1
            if len(samples) < 5 or global_idx in [1, 8, 9, 11, 33, 40, 42, 202, 1000, 1500, 2000, 2500]:
                samples.append((global_idx, orig, new_text))
            sc['narration_text'] = new_text

    print(f'Chunk [{start_idx}..{actual_end}]: {modified}/{len(chunk_scenes)} modified ({modified*100/len(chunk_scenes):.1f}%)')
    for g_idx, o, n in samples[:6]:
        print(f'--- Scene {g_idx} ---')
        print('  TRƯỚC:', o[:140] + ('...' if len(o)>140 else ''))
        print('  SAU:  ', n[:140] + ('...' if len(n)>140 else ''))

if __name__ == '__main__':
    import sys
    if len(sys.argv) >= 3:
        s = int(sys.argv[1])
        e = int(sys.argv[2])
        process_chunk(s, e)
    else:
        process_chunk(0, 2500)
