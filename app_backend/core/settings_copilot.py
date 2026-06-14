from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app_backend.core.settings import Settings


def coerce_copilot_account(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    account_id = str(raw.get("id") or "").strip()
    if not account_id:
        return None
    return {
        "id": account_id,
        "label": str(raw.get("label") or "").strip(),
        "email": str(raw.get("email") or "").strip(),
        "password": str(raw.get("password") or ""),
    }


def load_copilot_accounts(S: type[Settings]) -> list[dict]:
    raw = S._read_value("copilot_accounts", []) or []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen_ids: set[str] = set()
    for entry in raw:
        normalized = coerce_copilot_account(entry)
        if normalized is None:
            continue
        if normalized["id"] in seen_ids:
            continue
        seen_ids.add(normalized["id"])
        out.append(normalized)
    return out


def save_copilot_accounts(S: type[Settings], accounts: list[dict]) -> list[dict]:
    with S._lock:
        normalized: list[dict] = []
        seen_ids: set[str] = set()
        for raw in accounts or []:
            entry = coerce_copilot_account(raw)
            if entry is None:
                continue
            if entry["id"] in seen_ids:
                continue
            seen_ids.add(entry["id"])
            normalized.append(entry)
        S._write_value("copilot_accounts", normalized)
        return normalized


def list_copilot_accounts_public(S: type[Settings]) -> list[dict]:
    return [
        {
            "id": acc["id"],
            "label": acc["label"],
            "email": acc["email"],
            "has_password": bool(acc.get("password")),
        }
        for acc in load_copilot_accounts(S)
    ]
