"""Copilot accounts management routes."""

from __future__ import annotations

from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.settings import SaveCopilotAccountsRequest
from app_backend.core.settings import Settings

router = APIRouter()


@router.get("/copilot-accounts", response_model=ApiResponse)
def list_copilot_accounts() -> ApiResponse:
    return ApiResponse(data={"accounts": Settings.list_copilot_accounts_public()})


@router.post("/copilot-accounts", response_model=ApiResponse)
def save_copilot_accounts(payload: SaveCopilotAccountsRequest) -> ApiResponse:
    incoming = [item.model_dump() for item in payload.accounts]
    existing_by_id = {acc["id"]: acc for acc in Settings.load_copilot_accounts()}
    merged: list[dict] = []
    for entry in incoming:
        prior = existing_by_id.get(str(entry.get("id") or ""))
        if not (entry.get("password") or "") and prior:
            entry = {**entry, "password": prior.get("password") or ""}
        merged.append(entry)
    Settings.save_copilot_accounts(merged)
    return ApiResponse(data={"accounts": Settings.list_copilot_accounts_public()})
