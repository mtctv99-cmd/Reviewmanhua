#!/usr/bin/env python3
"""Audit output threecall_bench V2: đối chiếu quote với OCR gốc, kiểm plan V2.

Dùng:
    python -I tools/audit_threecall.py <project.mk> [test_output/threecall_v2.json]

Dòng đầu giữ đúng định dạng cũ để tooling parse:
    frames N | quotes Q | missing M | dup D | order_bad [...]
Dòng thứ hai:
    frames_named K/N
Các dòng chẩn đoán thêm (v2): ocr_missing/ocr_dup/ocr_order_bad, role_mix,
narr_repeat, name_alias_leaks, pose_captions, handle_missing, silent_with_ocr.
Script vẫn đọc được artifact baseline (chỉ có text/speakers/plan) nhờ fallback.
"""
import json
import re
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

SPEECH_KINDS = {"dialogue", "inner_thought"}
MEANING_MARKERS = {
    "để", "nhằm", "vì", "nên", "khiến", "bỗng", "liền", "nhưng", "phát", "hiện",
    "quyết", "hòng", "dọa", "ép", "chặn", "buộc",
}
POSE_PHRASES = [
    "bước chân", "chân trái", "chân phải", "tư thế", "nghiêng người",
    "quay lưng", "giơ tay", "vung tay",
]
POSE_WORDS = {"lùi", "tiến", "cúi", "ngẩng", "nghiêng"}
STOPWORDS = {
    "và", "của", "là", "có", "một", "những", "các", "cho", "với", "thì", "mà",
    "đã", "đang", "sẽ", "trong", "nhưng", "nên", "vì", "khi", "rồi", "này",
    "đó", "kia", "ấy",
}


def pref(o):
    t = (o.get("translated_vi") or "").strip()
    if not t:
        t = (o.get("text") or "").strip()
    return t


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def norm_key(s):
    return "".join(ch.lower() for ch in s if ch.isalnum())


def quotes(text):
    return [norm(m) for m in re.findall(r'"([^"]+)"', text or "")]


def prose_only(text):
    """Bỏ phần trong ngoặc kép để chỉ kiểm lời kể."""
    return norm(re.sub(r'"[^"]*"', " ", text or ""))


def frame_prose(frame):
    """Prose gốc nếu report V2 có; baseline fallback bóc quote khỏi text."""
    prose = frame.get("prose")
    if isinstance(prose, str):
        return norm(prose)
    return prose_only(frame.get("text"))


def content_tokens(text):
    words = [w for w in re.split(r"[^0-9A-Za-zÀ-ỹĐđ]+", (text or "").lower()) if w]
    return [w for w in words if len(w) >= 2 and w not in STOPWORDS]


def overlap(a, b):
    ta, tb = Counter(content_tokens(a)), Counter(content_tokens(b))
    if not ta or not tb:
        return 0.0
    common = sum(min(v, tb.get(k, 0)) for k, v in ta.items())
    return common / min(sum(ta.values()), sum(tb.values()))


def kind_of(o):
    return (o.get("type") or o.get("kind") or "").strip()


def evidence_of(doc, idx):
    try:
        scene = doc["chapters"][0]["scenes"][idx]
    except (KeyError, IndexError):
        return {}
    if not isinstance(scene, dict):
        return {}
    ps = scene.get("pipeline_state") or {}
    narr = (ps.get("narration") or {}) if isinstance(ps, dict) else {}
    ev = narr.get("evidence") or {}
    return ev if isinstance(ev, dict) else {}


def must_ocr(ev):
    """[(index, kind, text)] của thoại/suy nghĩ có nội dung chữ."""
    out = []
    for i, o in enumerate(ev.get("ocr_typed") or []):
        if kind_of(o) in SPEECH_KINDS:
            text = norm(pref(o))
            if text and any(ch.isalnum() for ch in text):
                out.append((i, kind_of(o), text))
    return out


def names_from_plan(frame):
    plan = frame.get("plan") or {}
    names = []
    for arr in ("present", "speakers"):
        for e in plan.get(arr) or []:
            n = (e.get("name") or "").strip()
            c = e.get("confidence") or 0
            if n and c >= 0.8 and n not in names:
                names.append(n)
    return names


def is_pose_caption(text):
    if len(text.split()) > 14:
        return False
    low = text.lower()
    words = [w for w in re.split(r"[^0-9A-Za-zÀ-ỹĐđ]+", low) if w]
    pose = any(p in low for p in POSE_PHRASES) or any(w in POSE_WORDS for w in words)
    if not pose:
        return False
    return not any(w in MEANING_MARKERS for w in words)


def main():
    if len(sys.argv) < 2:
        print("dùng: python audit_threecall.py <project.mk> [report.json]")
        raise SystemExit(2)
    mk = sys.argv[1]
    rep = sys.argv[2] if len(sys.argv) > 2 else "test_output/threecall_v2.json"
    doc = json.load(open(mk, encoding="utf-8"))
    report = json.load(open(rep, encoding="utf-8"))
    out = report.get("frames") or []
    entities = report.get("entities") or []

    total_q = miss = dup = 0
    order_bad = []
    named_frames = 0
    rows = []
    ocr_missing = ocr_dup = 0
    ocr_order_bad = []
    role_mix = {}
    handle_missing = []
    silent_with_ocr = []
    pose_captions = []
    frame_missing = []

    entity_by_id = {
        e.get("entity_id"): e for e in entities if isinstance(e, dict) and e.get("entity_id")
    }

    for f in out:
        idx = f.get("frame_index")
        text = f.get("text") or ""
        ev = evidence_of(doc, idx)
        ocr = must_ocr(ev)
        ocr_counter = Counter(t for _, _, t in ocr)
        qs = quotes(text)
        text_counter = Counter(norm(q) for q in qs)

        # ── Quote bất biến: nguyên văn, đúng số lần, đúng thứ tự ──
        total_q += len(qs)
        positions = []
        used = [False] * len(ocr)
        for q in qs:
            q = norm(q)
            match = next(
                (k for k, (_, _, t) in enumerate(ocr) if not used[k] and t == q),
                None,
            )
            if match is None:
                # Quote không có trong OCR (bịa/sai nguyên văn) hoặc vượt số lần.
                if ocr_counter.get(q, 0) > 0:
                    dup += 1
                else:
                    miss += 1
                    frame_missing.append((idx, q))
                continue
            used[match] = True
            positions.append(ocr[match][0])
        # OCR thoại có mà lời kể không dùng → thiếu nội dung nguồn.
        for k, (_, _, t) in enumerate(ocr):
            if not used[k]:
                miss += 1
        if positions != sorted(positions):
            order_bad.append(idx)

        names = []
        dialogues = f.get("dialogues") or []
        if dialogues:
            confirmed = [
                d for d in dialogues
                if (d.get("speaker_status") or "") == "confirmed"
                and (d.get("speaker_name") or "").strip()
            ]
            if confirmed:
                named_frames += 1
            # ── Kiểm dialogue theo OCR ID ──
            speech = [d for d in dialogues if (d.get("type") or "") in SPEECH_KINDS]
            got = [d.get("ocr_index") for d in speech if isinstance(d.get("ocr_index"), int)]
            expected = {i for i, _, _ in ocr}
            got_set = set(got)
            ocr_missing += len(expected - got_set)
            ocr_dup += len(got) - len(got_set)
            if got != sorted(got):
                ocr_order_bad.append(idx)
            # handle cho câu chưa xác nhận người nói
            for d in speech:
                if (d.get("speaker_status") or "") == "confirmed":
                    continue
                if not (d.get("speaker_handle") or "").strip() and not (
                    d.get("speaker_id") or ""
                ).strip():
                    if idx not in handle_missing:
                        handle_missing.append(idx)
                    break
            names = [
                (d.get("speaker_name") or "").strip()
                for d in confirmed
                if (d.get("speaker_name") or "").strip()
            ]
        else:
            names = names_from_plan(f)
            if names:
                named_frames += 1

        role = (f.get("frame_role") or "?").strip() or "?"
        role_mix[role] = role_mix.get(role, 0) + 1

        if not text.strip() and ocr:
            silent_with_ocr.append(idx)

        prose = frame_prose(f)
        if is_pose_caption(prose):
            pose_captions.append(f"F{idx}:{role}")

        rows.append((idx, text, names))

    # ── Lặp lời kể xuyên frame trong cùng cảnh (chỉ prose) ──
    narr_repeat = []
    seen = []
    for f in out:
        idx = f.get("frame_index")
        scene = (f.get("scene_id") or "").strip()
        prose = frame_prose(f)
        if not prose or len(content_tokens(prose)) < 5:
            continue
        for prev_idx, prev_scene, prev_text in seen:
            if prev_scene == scene and overlap(prev_text, prose) >= 0.8:
                if idx not in narr_repeat:
                    narr_repeat.append(idx)
                break
        seen.append((idx, scene, prose))

    # ── Lộ alias ngắn thay vì display_name ──
    alias_leaks = []
    for f in out:
        idx = f.get("frame_index")
        prose = frame_prose(f)
        leak = False
        for d in f.get("dialogues") or []:
            eid = d.get("speaker_id") or ""
            name = (d.get("speaker_name") or "").strip()
            ent = entity_by_id.get(eid)
            if ent and name and name != (ent.get("display_name") or "").strip():
                leak = True
        for ent in entities:
            if not isinstance(ent, dict):
                continue
            display = (ent.get("display_name") or "").strip()
            if not display or display in prose:
                continue
            for alias in ent.get("aliases") or []:
                alias = (alias or "").strip()
                if len(alias.split()) >= 2 and alias != display and alias in prose:
                    leak = True
                    break
        if leak and idx not in alias_leaks:
            alias_leaks.append(idx)

    print(
        f"frames {len(out)} | quotes {total_q} | missing {miss} | dup {dup} | order_bad {order_bad}"
    )
    print(f"frames_named {named_frames}/{len(out)}")
    print(f"ocr_missing {ocr_missing} | ocr_dup {ocr_dup} | ocr_order_bad {ocr_order_bad}")
    print("role_mix " + json.dumps(role_mix, ensure_ascii=False, sort_keys=True))
    print(f"narr_repeat {narr_repeat}")
    print(f"name_alias_leaks {alias_leaks}")
    print(f"pose_captions {pose_captions}")
    print(f"handle_missing {handle_missing}")
    print(f"silent_with_ocr {silent_with_ocr}")

    for idx, text, names in rows:
        tag = f" [{', '.join(names)}]" if names else ""
        print(f"F{idx}{tag}: {text}")
    for idx, q in frame_missing:
        print(f"   !! MISSING F{idx}: {q[:80]}")


if __name__ == "__main__":
    main()
