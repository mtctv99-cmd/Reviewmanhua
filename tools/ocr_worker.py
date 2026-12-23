import json
import os
import sys
import tempfile
from pathlib import Path

import rapidocr
from rapidocr import RapidOCR
from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

# Ảnh truyện dài (20k-90k px) bị det thu nhỏ còn vài trăm px nên chữ banner
# nhỏ hơn 1px, OCR không đọc được. Cắt thành lát để giữ độ phân giải.
TILE_HEIGHT = 2400
TILE_STEP = 2000
TILE_TRIGGER = 2200


def _collect_words(result, offset_y, skip_before):
    words = []
    if result.txts is None or result.boxes is None:
        return words
    for polygon, text, confidence in zip(result.boxes, result.txts, result.scores):
        points = [[float(p[0]), float(p[1]) + offset_y] for p in polygon]
        center_y = sum(p[1] for p in points) / len(points)
        if center_y < skip_before:
            continue
        words.append({"polygon": points, "text": text, "confidence": float(confidence)})
    return words


def read_words(engine, path):
    """None khi không giải mã được ảnh, để caller fallback sang engine(path)."""
    import cv2
    import numpy as np

    raw = np.fromfile(path, dtype=np.uint8)
    if raw.size == 0:
        return None
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        return None
    height, width = image.shape[:2]
    if max(height, width) <= TILE_TRIGGER:
        return _collect_words(engine(image), 0, 0.0)
    words = []
    y = 0
    while y < height:
        tile = image[y : min(y + TILE_HEIGHT, height)]
        # Bỏ dòng nằm trong phần chồng lấn với lát trước để không nhân đôi.
        words.extend(_collect_words(engine(tile), y, y + 120.0 if y else 0.0))
        y += TILE_STEP
    return words


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    request = json.load(sys.stdin)
    if request.get("operation") == "inpaint":
        run_inpaint(request)
        return
    package_dir = Path(rapidocr.__file__).parent
    model_dir = package_dir / "models"
    latin_dictionary = package_dir / "latin_dict.txt"
    det_model = model_dir / "ch_PP-OCRv5_det_mobile.onnx"
    rec_model = model_dir / "latin_PP-OCRv5_rec_mobile.onnx"
    params = {
        "Global.model_root_dir": str(model_dir),
        "Global.use_cls": False,
        "Det.ocr_version": OCRVersion.PPOCRV5,
        "Det.model_type": ModelType.MOBILE,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Rec.model_type": ModelType.MOBILE,
        "Rec.lang_type": LangRec.LATIN,
        "Rec.rec_keys_path": str(latin_dictionary),
    }
    if det_model.is_file():
        params["Det.det_model_path"] = str(det_model)
    if rec_model.is_file():
        params["Rec.rec_model_path"] = str(rec_model)
    engine = RapidOCR(params=params)
    response = []
    for path in request.get("images", []):
        try:
            words = read_words(engine, path)
            if words is None:
                result = engine(path)
                words = _collect_words(result, 0, 0.0)
        except Exception as error:
            response.append({"path": path, "words": [], "error": str(error)})
            continue
        response.append({"path": path, "words": words})
    json.dump(response, sys.stdout, ensure_ascii=False)


def find_lama_model():
    candidates = [
        Path(rapidocr.__file__).parent / "models" / "lama-manga.onnx",
        Path(__file__).parent / "models" / "lama-manga.onnx",
        Path("target/models/lama-manga.onnx"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def inpaint_with_lama(session, image_bgr, boxes):
    import cv2
    import numpy as np

    h, w = image_bgr.shape[:2]
    work = image_bgr.copy()

    pixel_boxes = []
    for b in boxes:
        ymin, xmin, ymax, xmax = b
        x0 = max(0, int(xmin * w / 1000) - 3)
        y0 = max(0, int(ymin * h / 1000) - 3)
        x1 = min(w, int(np.ceil(xmax * w / 1000)) + 3)
        y1 = min(h, int(np.ceil(ymax * h / 1000)) + 3)
        if x1 - x0 >= 4 and y1 - y0 >= 4:
            pixel_boxes.append([x0, y0, x1, y1])

    if not pixel_boxes:
        return work

    sorted_boxes = sorted(pixel_boxes, key=lambda b: (b[1], b[0]))
    clusters = []
    for b in sorted_boxes:
        if not clusters:
            clusters.append([b])
        else:
            prev_cluster = clusters[-1]
            touches = any(
                (b[1] <= cb[3] + 60 and b[3] >= cb[1] - 60 and
                 max(b[0], cb[0]) < min(b[2], cb[2]) + 80)
                for cb in prev_cluster
            )
            if touches:
                prev_cluster.append(b)
            else:
                clusters.append([b])

    for cluster in clusters:
        cx0 = min(b[0] for b in cluster)
        cy0 = min(b[1] for b in cluster)
        cx1 = max(b[2] for b in cluster)
        cy1 = max(b[3] for b in cluster)
        bw = cx1 - cx0
        bh = cy1 - cy0

        # Crop sát cluster (không mở full bề ngang) để inpaint không đụng tranh
        # ngoài vùng chữ; context hai bên lấy từ vùng vuông quanh box.
        side = max(bw + 40, bh + 40, 192)
        center_x = (cx0 + cx1) // 2
        center_y = (cy0 + cy1) // 2
        sq_x0 = max(0, min(w - side, center_x - side // 2)) if w >= side else 0
        sq_y0 = max(0, min(h - side, center_y - side // 2)) if h >= side else 0
        sq_x1 = min(w, sq_x0 + side)
        sq_y1 = min(h, sq_y0 + side)

        sub = work[sq_y0:sq_y1, sq_x0:sq_x1]
        sh, sw = sub.shape[:2]
        if sh < 8 or sw < 8:
            continue

        sub_mask = np.zeros((sh, sw), dtype=np.uint8)
        for b in cluster:
            mx0 = max(0, b[0] - sq_x0)
            my0 = max(0, b[1] - sq_y0)
            mx1 = min(sw, b[2] - sq_x0)
            my1 = min(sh, b[3] - sq_y0)
            sub_mask[my0:my1, mx0:mx1] = 255

        inp_img = cv2.resize(sub, (512, 512), interpolation=cv2.INTER_AREA)
        inp_mask = cv2.resize(sub_mask, (512, 512), interpolation=cv2.INTER_NEAREST)

        inp_img_f = inp_img[:, :, ::-1].astype(np.float32) / 255.0
        inp_img_f = np.transpose(inp_img_f, (2, 0, 1))[None, ...]
        inp_mask_f = (inp_mask > 128).astype(np.float32)[None, None, ...]

        out = session.run(["output"], {"image": inp_img_f, "mask": inp_mask_f})[0]
        out_img = np.clip(np.transpose(out[0], (1, 2, 0)) * 255.0, 0, 255).astype(np.uint8)[:, :, ::-1]

        restored = cv2.resize(out_img, (sw, sh), interpolation=cv2.INTER_CUBIC)

        mask_3d = (sub_mask[:, :, None] > 0)
        work[sq_y0:sq_y1, sq_x0:sq_x1] = np.where(mask_3d, restored, sub)

    return work


def run_inpaint(request):
    import cv2
    import numpy as np

    lama_path = find_lama_model()
    lama_session = None
    if lama_path:
        try:
            import onnxruntime as ort
            lama_session = ort.InferenceSession(lama_path, providers=["CPUExecutionProvider"])
        except Exception as e:
            sys.stderr.write(f"LaMa model load failed: {e}\n")

    results = []
    for item in request.get("images", []):
        path = Path(item["path"])
        try:
            raw = np.fromfile(str(path), dtype=np.uint8)
            image = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
            if image is None:
                raise ValueError("image decode failed")
            height, width = image.shape[:2]
            if image.ndim == 2:
                work = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
                has_alpha = False
            elif image.shape[2] == 4:
                work = image[:, :, :3].copy()
                alpha = image[:, :, 3].copy()
                has_alpha = True
            else:
                work = image[:, :, :3].copy()
                has_alpha = False

            boxes = item.get("boxes", [])
            if lama_session and boxes:
                work = inpaint_with_lama(lama_session, work, boxes)
            else:
                for ymin, xmin, ymax, xmax in boxes:
                    x0 = max(0, int(xmin * width / 1000) - 8)
                    y0 = max(0, int(ymin * height / 1000) - 8)
                    x1 = min(width, int(np.ceil(xmax * width / 1000)) + 8)
                    y1 = min(height, int(np.ceil(ymax * height / 1000)) + 8)
                    if x1 - x0 < 4 or y1 - y0 < 4:
                        continue
                    pad = 16
                    px0 = max(0, x0 - pad)
                    py0 = max(0, y0 - pad)
                    px1 = min(width, x1 + pad)
                    py1 = min(height, y1 + pad)
                    roi = work[py0:py1, px0:px1]
                    roi_h, roi_w = roi.shape[:2]
                    rgb = roi[:, :, ::-1].astype(np.int32)
                    bins = (rgb[:, :, 0] // 16) * 256 + (rgb[:, :, 1] // 16) * 16 + rgb[:, :, 2] // 16
                    values, counts = np.unique(bins, return_counts=True)
                    bg_bin = int(values[np.argmax(counts)])
                    bg = np.array([((bg_bin >> 8) & 15) * 16 + 8, ((bg_bin >> 4) & 15) * 16 + 8, (bg_bin & 15) * 16 + 8], dtype=np.int32)
                    luminance = (rgb[:, :, 0] * 77 + rgb[:, :, 1] * 150 + rgb[:, :, 2] * 29) >> 8
                    bg_luminance = int((bg[0] * 77 + bg[1] * 150 + bg[2] * 29) >> 8)
                    color_delta = np.max(np.abs(rgb - bg), axis=2)
                    mask = np.zeros((roi_h, roi_w), dtype=np.uint8)
                    bx0 = x0 - px0
                    by0 = y0 - py0
                    bx1 = x1 - px0
                    by1 = y1 - py0
                    sub_mask = ((np.abs(luminance[by0:by1, bx0:bx1] - bg_luminance) >= 28) | (color_delta[by0:by1, bx0:bx1] >= 36)).astype(np.uint8) * 255
                    if cv2.countNonZero(sub_mask) < 12 or cv2.countNonZero(sub_mask) > sub_mask.size * 0.95:
                        continue
                    mask[by0:by1, bx0:bx1] = cv2.dilate(sub_mask, np.ones((3, 3), np.uint8), iterations=1)
                    work[py0:py1, px0:px1] = cv2.inpaint(roi, mask, 7, cv2.INPAINT_TELEA)

            if has_alpha:
                output = np.dstack((work, alpha))
            else:
                output = work if image.ndim == 3 else cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
            extension = path.suffix.lower() or ".png"
            encoded, buffer = cv2.imencode(extension, output)
            if not encoded:
                raise ValueError("image encode failed")
            # Ghi file tạm cùng thư mục rồi replace để không làm hỏng ảnh gốc
            # nếu tiến trình bị dừng giữa chừng khi đang ghi.
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
            os.close(fd)
            temp_path = Path(temp_name)
            try:
                buffer.tofile(str(temp_path))
                os.replace(str(temp_path), str(path))
            except Exception:
                try:
                    temp_path.unlink()
                except OSError:
                    pass
                raise
            results.append({"path": str(path), "ok": True})
        except Exception as error:
            results.append({"path": str(path), "ok": False, "error": str(error)})
    json.dump(results, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
