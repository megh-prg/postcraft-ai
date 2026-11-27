"""Optional image generation (OpenAI or Gemini). Images are stored on disk."""
import logging
import re
import uuid
from pathlib import Path

from app.core.config import Settings
from app.services.errors import AIServiceError

log = logging.getLogger("postcraft.images")

FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(png|jpg|webp)$")
EXT_FOR_MIME = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MIME_FOR_EXT = {v: k for k, v in EXT_FOR_MIME.items()}


class ImageService:
    def __init__(self, settings: Settings, provider=None):
        self.settings = settings
        self.provider = provider
        self.dir = Path(settings.images_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    @property
    def configured(self) -> bool:
        return self.provider is not None and self.settings.image_generation_enabled

    def ensure_configured(self) -> None:
        if self.provider is None:
            raise AIServiceError(
                f"Image generation requires {'an' if self.settings.provider_name == 'OpenAI' else 'a'} {self.settings.provider_name} API connection. "
                f"Add {self.settings.api_key_env} to backend/.env and restart.",
                503,
            )
        if not self.settings.image_generation_enabled:
            raise AIServiceError("Image generation is turned off on this server (IMAGE_GENERATION_ENABLED=false).", 503)

    async def generate(self, prompt: str) -> str:
        """Generate an image and return its stored filename."""
        self.ensure_configured()
        raw, mime = await self.provider.generate(prompt)
        if not raw:
            raise AIServiceError("The image service returned no image. Please try again.", 502)
        name = f"{uuid.uuid4().hex}.{EXT_FOR_MIME.get(mime, 'png')}"
        (self.dir / name).write_bytes(raw)
        log.info("stored image %s (%d bytes, %s)", name, len(raw), mime)
        return name

    def path_for(self, filename: str) -> Path | None:
        if not FILENAME_RE.match(filename):
            return None
        p = self.dir / filename
        return p if p.is_file() else None

    def delete(self, filename: str | None) -> None:
        if filename and FILENAME_RE.match(filename):
            (self.dir / filename).unlink(missing_ok=True)


def image_url(filename: str | None) -> str | None:
    return f"/api/images/{filename}" if filename else None


def media_type_for(filename: str) -> str:
    return MIME_FOR_EXT.get(filename.rsplit(".", 1)[-1], "image/png")
