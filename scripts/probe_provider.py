#!/usr/bin/env python3
"""Dò model khả dụng của provider OpenAI-compatible — CHẠY TRÊN MÁY USER.

Vì engine MK Studio chạy trong VM cách ly không với tới localhost của máy
bạn, hãy chạy script này trực tiếp trên Windows để biết model nào dùng được.

Cách dùng:
    python scripts/probe_provider.py
    python scripts/probe_provider.py --url http://localhost:20128/v1 --key sk-...

Mặc định đọc URL/key từ tham số, rồi tới biến môi trường
OPENAI_BASE_URL / OPENAI_API_KEY. KHÔNG hardcode key trong file này.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def _get(url: str, key: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, key: str, payload: dict, timeout: int = 60) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("OPENAI_BASE_URL", "http://localhost:20128/v1"))
    ap.add_argument("--key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--test-chat", action="store_true", help="Thử gọi chat completion model đầu tiên")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    key = args.key.strip()
    if not key:
        print("! Chưa có API key. Truyền --key sk-... hoặc đặt OPENAI_API_KEY.")
        return 2

    print(f"→ Provider: {base}")
    try:
        models = _get(f"{base}/models", key)
    except urllib.error.HTTPError as e:
        print(f"! HTTP {e.code} khi gọi /models: {e.read()[:300]!r}")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"! Không kết nối được /models: {type(e).__name__}: {e}")
        return 1

    ids = [m.get("id") for m in (models.get("data") or []) if isinstance(m, dict) and m.get("id")]
    if not ids:
        print("! /models không trả về model nào.")
        return 1

    print(f"✓ Tìm thấy {len(ids)} model:")
    for mid in ids:
        print(f"    - {mid}")

    chosen = ids[0]
    if args.test_chat:
        print(f"\n→ Thử chat completion với model: {chosen}")
        try:
            resp = _post(
                f"{base}/chat/completions",
                key,
                {
                    "model": chosen,
                    "messages": [{"role": "user", "content": "Trả lời đúng 1 từ: ping"}],
                    "max_tokens": 10,
                    "temperature": 0,
                },
            )
            choices = resp.get("choices") or []
            content = (choices[0].get("message", {}).get("content") if choices else "") or ""
            print(f"✓ Chat OK. Phản hồi: {content[:80]!r}")
        except Exception as e:  # noqa: BLE001
            print(f"! Chat completion lỗi với {chosen}: {type(e).__name__}: {e}")

    print("\n--- Gợi ý điền vào settings.json (khối narration_engine_v3.call_profiles) ---")
    print(json.dumps({
        "narration_engine_v3": {
            "call_profiles": {
                "scene_plan": {"backend": "provider", "model": chosen, "temperature": 0.2},
                "summary":    {"backend": "provider", "model": chosen, "temperature": 0.2},
                "writer":     {"backend": "provider", "model": chosen, "temperature": 0.55, "fallback": ["copilot"]},
                "critic":     {"backend": "provider", "model": chosen, "temperature": 0.0},
                "repair":     {"backend": "provider", "model": chosen, "temperature": 0.5},
                "vision":     {"backend": "copilot",  "model": "copilot", "fallback": ["provider"]},
            }
        }
    }, ensure_ascii=False, indent=2))
    print("\n(Đổi 'model' sang model phù hợp nhất trong danh sách trên nếu muốn.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
