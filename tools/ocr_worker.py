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


def run_inpaint(request):
    import cv2
    import numpy as np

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

            for ymin, xmin, ymax, xmax in item.get("boxes", []):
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
                if cv2.countNonZero(mask) < 12 or cv2.countNonZero(mask) > mask.size * 0.70:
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
