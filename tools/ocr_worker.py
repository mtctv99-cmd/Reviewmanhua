import json
import sys
from pathlib import Path

import rapidocr
from rapidocr import RapidOCR
from rapidocr.utils.typings import LangRec, ModelType, OCRVersion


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
            result = engine(path)
        except Exception as error:
            response.append({"path": path, "words": [], "error": str(error)})
            continue
        response.append(
            {
                "path": path,
                "words": [
                    {"polygon": polygon.tolist(), "text": text, "confidence": confidence}
                    for polygon, text, confidence in zip(
                        result.boxes if result.boxes is not None else [],
                        result.txts if result.txts is not None else [],
                        result.scores if result.scores is not None else [],
                    )
                ],
            }
        )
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

    # Nhóm các box kề nhau
    merged_boxes = []
    sorted_boxes = sorted(boxes, key=lambda b: (b[0], b[1]))
    for b in sorted_boxes:
        ymin, xmin, ymax, xmax = b
        x0 = max(0, int(xmin * w / 1000) - 6)
        y0 = max(0, int(ymin * h / 1000) - 6)
        x1 = min(w, int(np.ceil(xmax * w / 1000)) + 6)
        y1 = min(h, int(np.ceil(ymax * h / 1000)) + 6)
        if not merged_boxes:
            merged_boxes.append([y0, x0, y1, x1])
        else:
            prev = merged_boxes[-1]
            if y0 <= prev[2] + 20 and max(x0, prev[1]) < min(x1, prev[3]) + 40:
                prev[0] = min(prev[0], y0)
                prev[1] = min(prev[1], x0)
                prev[2] = max(prev[2], y1)
                prev[3] = max(prev[3], x1)
            else:
                merged_boxes.append([y0, x0, y1, x1])

    for y0, x0, y1, x1 in merged_boxes:
        box_h = y1 - y0
        box_w = x1 - x0
        if box_h < 4 or box_w < 4:
            continue

        center_y = (y0 + y1) // 2
        center_x = (x0 + x1) // 2

        # Cắt cửa sổ 512x512 bao quanh vùng cần xóa
        crop_y0 = max(0, min(h - 512, center_y - 256)) if h >= 512 else 0
        crop_y1 = min(h, crop_y0 + 512)
        crop_x0 = max(0, min(w - 512, center_x - 256)) if w >= 512 else 0
        crop_x1 = min(w, crop_x0 + 512)

        sub_img = work[crop_y0:crop_y1, crop_x0:crop_x1]
        sh, sw = sub_img.shape[:2]

        pad_top = (512 - sh) // 2 if sh < 512 else 0
        pad_bottom = 512 - sh - pad_top if sh < 512 else 0
        pad_left = (512 - sw) // 2 if sw < 512 else 0
        pad_right = 512 - sw - pad_left if sw < 512 else 0

        padded = cv2.copyMakeBorder(sub_img, pad_top, pad_bottom, pad_left, pad_right, cv2.BORDER_REFLECT)

        mask_512 = np.zeros((512, 512), dtype=np.float32)
        my0 = (y0 - crop_y0) + pad_top
        my1 = (y1 - crop_y0) + pad_top
        mx0 = (x0 - crop_x0) + pad_left
        mx1 = (x1 - crop_x0) + pad_left
        mask_512[my0:my1, mx0:mx1] = 1.0

        inp_img = padded[:, :, ::-1].astype(np.float32) / 255.0
        inp_img = np.transpose(inp_img, (2, 0, 1))[None, ...]
        inp_mask = mask_512[None, None, ...]

        out = session.run(["output"], {"image": inp_img, "mask": inp_mask})[0]
        out_img = np.clip(np.transpose(out[0], (1, 2, 0)) * 255.0, 0, 255).astype(np.uint8)[:, :, ::-1]

        cleaned_sub = out_img[pad_top:pad_top+sh, pad_left:pad_left+sw]
        work[crop_y0:crop_y1, crop_x0:crop_x1] = cleaned_sub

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
                    x0 = max(0, int(xmin * width / 1000))
                    y0 = max(0, int(ymin * height / 1000))
                    x1 = min(width, int(np.ceil(xmax * width / 1000)))
                    y1 = min(height, int(np.ceil(ymax * height / 1000)))
                    if x1 - x0 < 4 or y1 - y0 < 4:
                        continue
                    roi = work[y0:y1, x0:x1]
                    rgb = roi[:, :, ::-1].astype(np.int32)
                    bins = (rgb[:, :, 0] // 16) * 256 + (rgb[:, :, 1] // 16) * 16 + rgb[:, :, 2] // 16
                    values, counts = np.unique(bins, return_counts=True)
                    bg_bin = int(values[np.argmax(counts)])
                    bg = np.array([((bg_bin >> 8) & 15) * 16 + 8, ((bg_bin >> 4) & 15) * 16 + 8, (bg_bin & 15) * 16 + 8], dtype=np.int32)
                    luminance = (rgb[:, :, 0] * 77 + rgb[:, :, 1] * 150 + rgb[:, :, 2] * 29) >> 8
                    bg_luminance = int((bg[0] * 77 + bg[1] * 150 + bg[2] * 29) >> 8)
                    color_delta = np.max(np.abs(rgb - bg), axis=2)
                    mask = ((np.abs(luminance - bg_luminance) >= 28) | (color_delta >= 36)).astype(np.uint8) * 255
                    if cv2.countNonZero(mask) < 12 or cv2.countNonZero(mask) > mask.size * 0.95:
                        continue
                    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
                    work[y0:y1, x0:x1] = cv2.inpaint(roi, mask, 7, cv2.INPAINT_TELEA)

            if has_alpha:
                output = np.dstack((work, alpha))
            else:
                output = work if image.ndim == 3 else cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
            extension = path.suffix.lower() or ".png"
            encoded, buffer = cv2.imencode(extension, output)
            if not encoded:
                raise ValueError("image encode failed")
            buffer.tofile(str(path))
            results.append({"path": str(path), "ok": True})
        except Exception as error:
            results.append({"path": str(path), "ok": False, "error": str(error)})
    json.dump(results, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
