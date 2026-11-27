"""Verified connection status for the active AI provider (drives the header badge)."""
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request

from app.services.errors import AIServiceError

router = APIRouter(tags=["meta"])

OK_TTL_SECONDS = 300      # re-verify a healthy connection every 5 minutes at most
FAIL_TTL_SECONDS = 20     # re-check failures sooner


def _classify(err: AIServiceError) -> str:
    msg = err.message.lower()
    if "api key" in msg or "rejected" in msg:
        return "auth_error"
    if "isn't available" in msg or "not found" in msg:
        return "model_error"
    if err.status_code in (502, 504) or "overloaded" in msg or "couldn't reach" in msg:
        return "unavailable"
    if err.status_code in (402, 429):
        return "quota"
    return "error"


def remember(app, state: str, message: str = "", model: str | None = None) -> dict:
    settings = app.state.settings
    result = {
        "state": state,
        "connected": state == "connected",
        "provider": settings.ai_provider,
        "provider_name": settings.provider_name,
        "api_key_env": settings.api_key_env,
        "model": model,
        "message": message,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    app.state.status_cache = (time.monotonic(), result)
    return result


@router.get("/status")
async def status(request: Request, refresh: bool = Query(False)):
    """Actually contact the provider (cached) instead of only checking that a key exists."""
    app = request.app
    settings = app.state.settings
    provider = app.state.ai_service.provider
    if provider is None:
        return remember(app, "not_configured",
                        f"Add {settings.api_key_env} to backend/.env and restart the server.")

    cached = getattr(app.state, "status_cache", None)
    if cached and not refresh:
        age = time.monotonic() - cached[0]
        ttl = OK_TTL_SECONDS if cached[1]["connected"] else FAIL_TTL_SECONDS
        if age < ttl:
            return cached[1]

    try:
        model = await provider.check()
    except AIServiceError as err:
        return remember(app, _classify(err), err.message)
    return remember(app, "connected", f"Connected to {settings.provider_name}.", model)
