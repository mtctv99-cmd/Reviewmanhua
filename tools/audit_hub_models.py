"""Audit các model Narra đang cấu hình trong Settings: probe API trực tiếp + chạy
12 frame qua OpenCode cho từng model. Mỗi lượt dùng settings, database và output
riêng; không sửa settings hay session của app.

Dùng: python -I tools/audit_hub_models.py
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = Path(os.environ["APPDATA"]) / "mk-studio-v2" / "settings.json"
HARNESS = ROOT / "target" / "debug" / "narra_e2e_50.exe"
SOURCE_MK = ROOT / "test_output" / "app_2358_hy4" / "hy4_50.mk"
OUT_BASE = ROOT / "test_output" / "model_audit"

NAMED_KEYS = [
    "Tô Tiểu Mạt", "Tiểu Mạt", "Thủy Vân", "Quân Thường Tiếu", "Tô Cẩu Thặng",
    "trưởng lão", "Thái Huyền", "lão giả", "Quân Thiên Lão Nhân",
]


def direct_probe(provider, model):
    """Probe /models + chat/completions nhỏ. Trả dict kết quả, không in key."""
    base = provider["base_url"].rstrip("/")
    key = provider["api_key"]
    result = {}
    try:
        started = time.time()
        req = urllib.request.Request(
            base + "/models", headers={"Authorization": "Bearer " + key}
        )
        raw = urllib.request.urlopen(req, timeout=20).read().decode()
        result["models_latency"] = round(time.time() - started, 2)
        try:
            ids = [m.get("id") for m in json.loads(raw.split("data: [DONE]")[0]).get("data", [])]
        except Exception:
            ids = re.findall(r'"id"\s*:\s*"([^"]+)"', raw)
        result["model_listed"] = model in ids
        result["model_count"] = len(ids)
    except Exception as exc:
        result["models_error"] = str(exc)[:120]

    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "Chỉ trả chữ OK."}],
        "max_tokens": 30,
    }).encode()
    try:
        started = time.time()
        req = urllib.request.Request(
            base + "/chat/completions",
            data=body,
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        raw = urllib.request.urlopen(req, timeout=60).read().decode()
        result["chat_latency"] = round(time.time() - started, 2)
        result["chat_ok"] = "OK" in raw or '"content"' in raw
    except urllib.error.HTTPError as exc:
        result["chat_latency"] = round(time.time() - started, 2)
        result["chat_error"] = f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:160]}"
    except Exception as exc:
        result["chat_error"] = str(exc)[:160]
    return result


def run_e2e(model_label, settings):
    out_dir = Path(tempfile.mkdtemp(prefix=f"{model_label}_", dir=OUT_BASE))
    log_path = out_dir / "e2e.log"
    env = os.environ.copy()
    env["RUST_LOG"] = "info,wgpu_hal=off,wgpu_core=off"
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="mk-model-audit-") as appdata:
        app_dir = Path(appdata) / "mk-studio-v2"
        app_dir.mkdir()
        (app_dir / "settings.json").write_text(
            json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        env["APPDATA"] = appdata
        with log_path.open("w", encoding="utf-8") as fh:
            proc = subprocess.Popen(
                [str(HARNESS), str(SOURCE_MK), "12", "--out-dir", str(out_dir)],
                stdout=fh, stderr=subprocess.STDOUT,
                env=env, cwd=ROOT,
            )
            try:
                exit_code = proc.wait(timeout=600)
            except subprocess.TimeoutExpired:
                exit_code = "TIMEOUT"
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True, check=False,
                    )
                else:
                    proc.kill()
                proc.wait(timeout=30)
    elapsed = round(time.time() - started, 1)
    log = log_path.read_text(encoding="utf-8", errors="replace")
    return exit_code, elapsed, log, out_dir


def parse_result(log, out_dir):
    attempts = len(re.findall(r"Narra OpenCode call", log))
    warns = re.findall(r"WARN.*?\] (.*)", log)
    errors = re.findall(r"ERROR.*?\] (.*)", log)
    job = re.search(r"Job .*? xong trong ([\d.]+)s", log)
    narrated = named = total = chars = None
    mk = out_dir / "hy4_e2e.mk"
    if mk.is_file():
        try:
            scenes = json.loads(mk.read_text(encoding="utf-8"))["chapters"][0]["scenes"]
            texts = [s["narration_text"] for s in scenes]
            total = len(texts)
            narrated = sum(1 for t in texts if t.strip())
            named = sum(any(k in t for k in NAMED_KEYS) for t in texts)
            chars = round(sum(len(t) for t in texts) / max(total, 1), 1)
        except Exception:
            pass
    return {
        "attempts": attempts,
        "warn": warns[0][:110] if warns else None,
        "error": errors[0][:110] if errors else None,
        "job_secs": job.group(1) if job else None,
        "narrated": narrated, "total": total,
        "named": named, "chars_per_frame": chars,
    }


def main():
    original = SETTINGS_PATH.read_text(encoding="utf-8")
    settings = json.loads(original)
    args = sys.argv[1:]
    if args:
        if len(args) % 2 != 0:
            raise SystemExit("Dùng: audit_hub_models.py [provider_id model ...]")
        tiers = [
            {"provider_id": args[i], "model": args[i + 1]}
            for i in range(0, len(args), 2)
        ]
    else:
        tiers = settings["ai"]["narration_engine_v2"]["analyst"]["tiers"]
    providers = {p["id"]: p for p in settings["ai"]["providers"]}
    OUT_BASE.mkdir(parents=True, exist_ok=True)
    report = []
    for tier in tiers:
        provider = providers.get(tier["provider_id"])
        if not provider:
            report.append({"model": tier["model"], "skip": "provider thiếu"})
            continue
        label = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{tier['provider_id']}_{tier['model']}")[:60]
        entry = {"model": tier["model"], "provider": tier["provider_id"]}
        entry.update(direct_probe(provider, tier["model"]))
        settings["ai"]["narration_engine_v2"]["analyst"]["tiers"] = [tier]
        code, elapsed, log, out_dir = run_e2e(label, settings)
        entry["exit"] = code
        entry["wall_secs"] = elapsed
        entry["output_dir"] = str(out_dir)
        entry.update(parse_result(log, out_dir))
        report.append(entry)

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
