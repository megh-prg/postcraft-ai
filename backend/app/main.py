"""PostCraft AI - FastAPI application factory."""
import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import Settings, get_settings
from app.core.platforms import GOALS, PLATFORMS, TONES
from app.core.rate_limit import RateLimiter
from app.models.database import Post, SavedPost, init_db, make_engine
from app.routes import generate, history, images, status
from app.services.ai_service import AIService
from app.services.errors import AIServiceError
from app.services.image_service import ImageService
from app.services.providers import build_providers

log = logging.getLogger("postcraft")

FIELD_LABELS = {
    "topic": "What's the post about?",
    "brand": "Brand / author",
    "audience": "Target audience",
    "tone": "Tone",
    "goal": "Goal",
    "keywords": "Keywords",
    "link": "Link",
    "platforms": "Platforms",
    "variations": "Number of variations",
    "content": "Post content",
    "instruction": "Instruction",
}


def _friendly_validation(exc: RequestValidationError) -> tuple[str, list[dict]]:
    fields = []
    for e in exc.errors():
        loc = [str(p) for p in e.get("loc", []) if p != "body"]
        field = loc[0] if loc else "request"
        msg = str(e.get("msg", "Invalid value")).removeprefix("Value error, ")
        if field == "topic" and e.get("type") == "string_too_short":
            msg = "Please describe what the post is about (at least 3 characters)."
        elif field == "platforms" and e.get("type") in ("too_short", "missing"):
            msg = "Select at least one platform."
        elif field == "platforms" and e.get("type") == "literal_error":
            msg = "Unsupported platform. Choose from X, Instagram, LinkedIn and Facebook."
        fields.append({"field": field, "message": msg})
    first = fields[0] if fields else {"field": "request", "message": "Invalid request."}
    label = FIELD_LABELS.get(first["field"], first["field"])
    summary = first["message"] if first["message"].startswith(("Please", "Select", "Unsupported")) else f"{label}: {first['message']}"
    return summary, fields


def create_app(settings: Settings | None = None, openai_client=None, gemini_client=None) -> FastAPI:
    """`openai_client` / `gemini_client` let tests inject fakes; normally built from settings."""
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # The SDK/HTTP loggers can include request details at DEBUG; keep them quiet.
    for noisy in ("openai", "httpx", "httpx2", "httpcore", "google_genai", "google.genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    app = FastAPI(
        title="PostCraft AI API",
        version="2.0.0",
        description="Turn one content brief into platform-native social media posts.",
    )

    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.session_factory = init_db(engine)
    text_provider, image_provider = build_providers(settings, openai_client, gemini_client)
    app.state.ai_service = AIService(settings, text_provider)
    app.state.image_service = ImageService(settings, image_provider)
    log.info("AI provider: %s (%s)", settings.provider_name, "configured" if text_provider else "no API key")
    app.state.text_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.image_limiter = RateLimiter(settings.image_rate_limit_per_minute)

    def cleanup_image(db: Session, filename: str | None, exclude_post_id: int | None = None) -> None:
        """Delete an image file once nothing references it any more."""
        if not filename:
            return
        q = select(Post.id).where(Post.image_filename == filename)
        if exclude_post_id is not None:
            q = q.where(Post.id != exclude_post_id)
        in_use = db.scalar(q.limit(1)) or db.scalar(
            select(SavedPost.id).where(SavedPost.image_filename == filename).limit(1)
        )
        if not in_use:
            app.state.image_service.delete(filename)

    app.state.cleanup_image = cleanup_image

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            # Method, path, status and timing only: never bodies, headers or keys.
            log.info("%s %s -> %d (%.0f ms)", request.method, request.url.path, response.status_code,
                     (time.perf_counter() - start) * 1000)
        return response

    @app.exception_handler(AIServiceError)
    async def _ai_error(_req, exc: AIServiceError):
        return JSONResponse({"error": exc.message}, status_code=exc.status_code)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_req, exc: StarletteHTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_req, exc: RequestValidationError):
        summary, fields = _friendly_validation(exc)
        return JSONResponse({"error": summary, "fields": fields}, status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(_req, exc: Exception):
        log.exception("Unhandled error", exc_info=exc)
        return JSONResponse({"error": "Something went wrong on the server."}, status_code=500)

    @app.get("/api/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @app.get("/api/config", tags=["meta"])
    def config():
        return {
            "ai_configured": app.state.ai_service.configured,
            "image_configured": app.state.image_service.configured,
            # Why images are off, so the UI can offer the free "copy prompt" route instead.
            "image_disabled_reason": (
                "" if app.state.image_service.configured
                else "turned_off" if app.state.ai_service.configured else "no_key"
            ),
            "provider": settings.ai_provider,
            "provider_name": settings.provider_name,
            "api_key_env": settings.api_key_env,
            "model": settings.text_model if app.state.ai_service.configured else None,
            "image_model": settings.image_model if app.state.image_service.configured else None,
            "platforms": {k: {"name": p.name, "limit": p.limit} for k, p in PLATFORMS.items()},
            "tones": TONES,
            "goals": GOALS,
            "max_variations": 3,
        }

    app.include_router(generate.router, prefix="/api")
    app.include_router(history.router, prefix="/api")
    app.include_router(images.router, prefix="/api")
    app.include_router(status.router, prefix="/api")

    if settings.serve_frontend and settings.frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")

    return app


app = create_app()
