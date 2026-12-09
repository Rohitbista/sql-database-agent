"""Per-user LLM provider, model and API key. The key is write-only: it is never returned."""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from sql_database_agent.app.deps import CurrentUser, DbSession, HttpClient, get_current_user
from sql_database_agent.database.models import LLMProvider, UserLLMSettings
from sql_database_agent.service import llm_settings_service as svc

router = APIRouter(prefix="/settings/llm", tags=["llm-settings"], dependencies=[Depends(get_current_user)])

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,119}$")


# ───────────────────────── schemas ─────────────────────────

class LLMSettingsUpdate(BaseModel):
    provider: LLMProvider
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = Field(
        default=None, min_length=8, max_length=500,
        description="Required on first save or when changing provider; omit to keep the stored key.")

    @field_validator("model")
    @classmethod
    def _check_model(cls, v: str) -> str:
        v = v.strip()
        if not _MODEL_RE.match(v):
            raise ValueError("model name may only contain letters, digits and . _ : / -")
        return v

    @field_validator("api_key")
    @classmethod
    def _strip_key(cls, v: str | None) -> str | None:
        return v.strip() if v else None


class LLMSettingsResponse(BaseModel):
    provider: str
    model: str
    api_key_hint: str
    updated_at: datetime

    @classmethod
    def from_row(cls, row: UserLLMSettings) -> "LLMSettingsResponse":
        return cls(provider=row.provider, model=row.model,
                   api_key_hint=f"••••{row.api_key_last4}", updated_at=row.updated_at)


class LLMTestResponse(BaseModel):
    ok: bool
    provider: str
    model: str
    error: str | None = None


# ───────────────────────── routes ─────────────────────────

@router.get("/providers")
async def list_providers() -> dict[str, list[str]]:
    """Providers and suggested model ids (suggestions only; any model id is accepted)."""
    return svc.SUGGESTED_MODELS


@router.get("", response_model=LLMSettingsResponse)
async def get_llm_settings(user: CurrentUser, db: DbSession):
    row = await svc.get_settings(db, user.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "LLM settings have not been configured yet.")
    return LLMSettingsResponse.from_row(row)


@router.put("", response_model=LLMSettingsResponse)
async def save_llm_settings(body: LLMSettingsUpdate, user: CurrentUser, db: DbSession):
    try:
        row = await svc.upsert_settings(
            db, user.id, provider=body.provider.value, model=body.model, api_key=body.api_key)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    return LLMSettingsResponse.from_row(row)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_settings(user: CurrentUser, db: DbSession):
    if not await svc.delete_settings(db, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "LLM settings have not been configured yet.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/test", response_model=LLMTestResponse)
async def test_llm_settings(user: CurrentUser, db: DbSession, client: HttpClient):
    """Sends one tiny prompt so a bad key / model name shows up now, not mid-question."""
    try:
        cfg = await svc.load_llm_config(db, user.id)
    except svc.LLMNotConfiguredError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    error = await svc.test_settings(db, client, user.id)
    return LLMTestResponse(ok=error is None, provider=cfg.provider, model=cfg.model, error=error)
