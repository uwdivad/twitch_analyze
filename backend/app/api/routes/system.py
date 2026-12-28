"""Health check, feature flags, the Settings page API and the ingested channel list."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.routes.deps import current_settings, require_api_key
from app.core import runtime_settings
from app.core.config import Settings, get_settings
from app.models.chat import ChannelInfo
from app.models.settings import SettingsResponse, SettingsUpdate

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _settings_response(request: Request, **extra: Any) -> SettingsResponse:
    settings = current_settings()
    return SettingsResponse(
        groups=list(runtime_settings.GROUPS),
        settings=runtime_settings.describe(
            settings,
            overrides=runtime_settings.read_overrides(settings.settings_overrides_file),
            startup=getattr(request.app.state, "startup_settings", None),
            base=Settings(),
        ),
        features=runtime_settings.feature_flags(settings),
        overrides_file=settings.settings_overrides_file,
        **extra,
    )


@router.get("/api/features", response_model=dict[str, bool])
async def features(settings: Settings = Depends(get_settings)) -> dict[str, bool]:
    return runtime_settings.feature_flags(settings)


@router.get("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_api_key)])
async def read_settings(request: Request) -> SettingsResponse:
    return _settings_response(request)


@router.put("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_api_key)])
async def update_settings(request: Request, payload: SettingsUpdate) -> SettingsResponse:
    try:
        changed = runtime_settings.save_overrides(payload.values)
    except runtime_settings.SettingsUpdateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("Failed to write settings overrides")
        raise HTTPException(status_code=500, detail="Failed to save settings") from exc

    ingestion = getattr(request.app.state, "ingestion", None)
    restart_ingestion = ingestion is not None and bool(changed & runtime_settings.INGESTION_SETTINGS)
    if restart_ingestion:
        await ingestion.restart(current_settings())
    if changed:
        logger.info("Settings updated: %s", ", ".join(sorted(changed)))
    return _settings_response(request, changed=sorted(changed), ingestion_restarted=restart_ingestion)


@router.get("/api/channels", response_model=list[ChannelInfo])
async def channels(request: Request) -> list[ChannelInfo]:
    return list(request.app.state.channels.values())
