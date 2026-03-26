from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from pathlib import Path
import sys
import os

def get_base_path() -> Path:
    """
    Get the base path of the application.
    Handles both development (script) and frozen (PyInstaller) modes.
    """
    if getattr(sys, 'frozen', False):
        # Running in a bundle
        return Path(sys._MEIPASS)
    else:
        # Running in a normal Python environment
        # Assuming this file is in story_editor/core/utils.py
        # We want the root directory containing story_editor package
        return Path(__file__).parent.parent.parent

def get_resource_path(relative_path: str) -> str:
    """
    Get absolute path to a resource.
    
    Args:
        relative_path: Path relative to the base path (e.g., 'story_editor/resources/icon.png')
    """
    base_path = get_base_path()
    return str(base_path / relative_path)

def load_pixmap_scaled(path: str | Path, max_width: int = 260, max_height: int = None, cache=None, scale_percent: int = None) -> QPixmap:
    """Tải ảnh với cache support và nhiều tùy chọn scaling."""
    if cache is not None and str(path) in cache:
        return cache[str(path)]
    
    pix = QPixmap(str(path))
    if pix.isNull():
        return pix
    
    # Nếu có scale_percent, tính toán kích thước mới
    if scale_percent is not None:
        original_width = pix.width()
        original_height = pix.height()
        new_width = int(original_width * scale_percent / 100)
        new_height = int(original_height * scale_percent / 100)
        pix = pix.scaled(new_width, new_height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    # Nếu có max_height, scale để vừa khung và hiển thị đầy đủ
    elif max_height is not None:
        original_width = pix.width()
        original_height = pix.height()
        
        # Tính tỷ lệ scale cho cả width và height
        scale_width = max_width / original_width if original_width > 0 else 1
        scale_height = max_height / original_height if original_height > 0 else 1
        
        # Lấy tỷ lệ scale nhỏ hơn để đảm bảo ảnh vừa khung và không bị cắt
        scale = min(scale_width, scale_height)
        
        # Luôn scale để đảm bảo ảnh vừa khung
        new_width = int(original_width * scale)
        new_height = int(original_height * scale)
        pix = pix.scaled(new_width, new_height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    # Chỉ scale theo width nếu ảnh quá rộng
    elif pix.width() > max_width:
        pix = pix.scaledToWidth(max_width, Qt.SmoothTransformation)
    
    # Lưu vào cache nếu có
    if cache is not None:
        cache[str(path)] = pix
    
    return pix

def parse_srt_to_text_blocks(srt_content: str) -> list[str]:
    blocks = []
    current_block = []
    for line in srt_content.splitlines():
        line = line.strip()
        if not line:
            if current_block:
                blocks.append(" ".join(current_block))
                current_block = []
            continue
        if line.isdigit() or "-->" in line:
            continue
        current_block.append(line)
    if current_block:
        blocks.append(" ".join(current_block))
    return blocks

def split_txt_to_paragraphs(txt_content: str) -> list[str]:
    paragraphs = []
    current_paragraph = []
    for line in txt_content.splitlines():
        line = line.strip()
        if not line:
            if current_paragraph:
                paragraphs.append(" ".join(current_paragraph))
                current_paragraph = []
            continue
        current_paragraph.append(line)
    if current_paragraph:
        paragraphs.append(" ".join(current_paragraph))
    return paragraphs

def clear_pixmap_cache(cache):
    """Xóa cache ảnh để giải phóng bộ nhớ."""
    if cache:
        cache.clear()

def get_cache_size(cache):
    """Lấy kích thước cache."""
    return len(cache) if cache else 0

def validate_and_fix_punctuation(text: str) -> str:
    """
    Kim tra v t ng thm du chm vo cui cu nu cha c du.
    
    Args:
        text: Văn bản cần kiểm tra
        
    Returns:
        Vn bn  c sa du cu
    """
    if not text or not text.strip():
        return ""
    
    # Loại bỏ khoảng trắng thừa ở đầu và cuối
    text = text.strip()
    
    # Danh sch cc du cu kt thc cu
    ending_punctuation = ['.', '!', '?', ':', ';']
    
    # Kim tra xem cu cui cng  c du cu kt thc cha
    last_char = text[-1] if text else ''
    
    # Nếu ký tự cuối không phải dấu kết thúc câu, cân nhắc thêm dấu chấm.
    if last_char not in ending_punctuation:
        non_ending_chars = [',', '-', '_', '(', '[', '{', '"', "'", '`']
        # Giữ nguyên nếu kết thúc bằng các ký tự không kết thúc câu (phẩy, gạch...)
        if last_char not in non_ending_chars:
            text += '.'
    
    return text

def validate_text_content(text: str) -> dict:
    """
    Kiểm tra toàn diện nội dung văn bản và trả về báo cáo.
    
    Args:
        text: Văn bản cần kiểm tra
        
    Returns:
        Dict chứa thông tin kiểm tra:
        - is_valid: bool - Văn bản có hợp lệ không
        - issues: list - Danh sách các vấn đề tìm thấy
        - suggestions: list - Danh sách gợi ý cải thiện
        - fixed_text: str - Văn bản đã được sửa
    """
    result = {
        'is_valid': True,
        'issues': [],
        'suggestions': [],
        'fixed_text': text
    }
    
    if not text or not text.strip():
        result['is_valid'] = False
        result['issues'].append("Văn bản trống")
        return result
    
    original_text = text
    fixed_text = text
    
    # Kiểm tra và sửa dấu câu
    fixed_text = validate_and_fix_punctuation(fixed_text)
    
    # Kiểm tra độ dài
    if len(fixed_text) < 10:
        result['suggestions'].append("Văn bản khá ngắn, có thể cần bổ sung thêm nội dung")
    
    if len(fixed_text) > 1000:
        result['suggestions'].append("Văn bản khá dài, có thể cần chia nhỏ thành nhiều đoạn")
    
    # Kiểm tra khoảng trắng thừa
    if '  ' in fixed_text:
        result['issues'].append("Có khoảng trắng thừa")
        fixed_text = ' '.join(fixed_text.split())
    
    # Kiểm tra xuống dòng thừa
    if '\n\n\n' in fixed_text:
        result['issues'].append("Có xuống dòng thừa")
        fixed_text = '\n\n'.join(line.strip() for line in fixed_text.split('\n') if line.strip())
    
    # Kiểm tra dấu câu liên tiếp
    import re
    if re.search(r'[.!?]{2,}', fixed_text):
        result['issues'].append("Có dấu câu liên tiếp")
        fixed_text = re.sub(r'[.!?]{2,}', '.', fixed_text)
    
    # Kiểm tra chữ hoa đầu câu
    sentences = re.split(r'[.!?]+', fixed_text)
    for i, sentence in enumerate(sentences):
        sentence = sentence.strip()
        if sentence and not sentence[0].isupper() and sentence[0].isalpha():
            result['suggestions'].append(f"Cu th {i+1} nn vit hoa ch ci u")
    
    # Cập nhật kết quả
    result['fixed_text'] = fixed_text
    if result['issues']:
        result['is_valid'] = False
    
    return result