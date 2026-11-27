"""Provider-independent post generation: prompting, JSON validation and limit enforcement."""
import json
import logging
import time

from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.core.platforms import PLATFORMS, PlatformSpec, char_count, extract_hashtags, strip_hashtag_lines
from app.models.schemas import GenerateRequest
from app.services import prompt_service
from app.services.errors import AIServiceError

log = logging.getLogger("postcraft.ai")


class _ModelVariant(BaseModel):
    content: str = Field(min_length=1)
    hashtags: list[str]
    cta: str
    image_idea: str


class _ModelOutput(BaseModel):
    variants: list[_ModelVariant] = Field(min_length=1)


class AIService:
    def __init__(self, settings: Settings, provider=None):
        self.settings = settings
        self.provider = provider  # OpenAITextProvider / GeminiTextProvider (or None without a key)

    @property
    def configured(self) -> bool:
        return self.provider is not None

    def ensure_configured(self) -> None:
        if not self.configured:
            raise AIServiceError(
                f"AI generation isn't configured. Add {self.settings.api_key_env} to backend/.env and restart the server.",
                503,
            )

    async def generate_platform(
        self, req: GenerateRequest, platform_id: str, *, instruction: str = "", previous: str = ""
    ) -> list[dict]:
        """Return 1-3 validated variants: [{content, hashtags, cta, image_idea}]."""
        self.ensure_configured()
        platform = PLATFORMS[platform_id]
        messages = prompt_service.build_messages(req, platform, instruction=instruction, previous=previous)

        started = time.perf_counter()
        raw = await self._complete(messages)
        variants = self._validate(raw, req, platform)

        # Enforce the character limit: give the model one chance to shorten.
        over = [(i, char_count(v["content"])) for i, v in enumerate(variants) if char_count(v["content"]) > platform.limit]
        if over:
            log.info("platform=%s over_limit=%s -> retrying once", platform_id, over)
            retry_messages = messages + [
                {"role": "assistant", "content": raw},
                prompt_service.build_shorten_message(platform, over),
            ]
            try:
                retried = self._validate(await self._complete(retry_messages), req, platform)
                # Keep, per slot, whichever version fits (prefer the retried one).
                merged = []
                for i, old in enumerate(variants):
                    new = retried[i] if i < len(retried) else None
                    if new and char_count(new["content"]) <= platform.limit:
                        merged.append(new)
                    elif new and char_count(new["content"]) < char_count(old["content"]):
                        merged.append(new)
                    else:
                        merged.append(old)
                variants = merged
            except AIServiceError as e:
                log.warning("platform=%s shorten retry failed: %s", platform_id, e.message)

        log.info(
            "generated platform=%s variants=%d chars=%s in %.1fs",
            platform_id, len(variants), [char_count(v["content"]) for v in variants], time.perf_counter() - started,
        )
        return variants

    async def _complete(self, messages: list[dict]) -> str:
        return await self.provider.complete_json(messages)

    def _validate(self, raw: str, req: GenerateRequest, platform: PlatformSpec) -> list[dict]:
        try:
            parsed = _ModelOutput.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as err:
            log.warning("invalid model output for %s: %s", platform.id, str(err)[:300])
            raise AIServiceError("The AI returned an invalid response. Please try again.", 502) from err

        out = []
        for v in parsed.variants[: req.variations]:
            content = v.content.strip()
            if not req.hashtags:
                content = strip_hashtag_lines(content)
            elif not extract_hashtags(content):
                content = self._append_missing_hashtags(content, v.hashtags, platform)
            if not content:
                continue
            out.append(
                {
                    "content": content,
                    # Source of truth is the text itself, so the list always matches what gets posted.
                    "hashtags": extract_hashtags(content) if req.hashtags else [],
                    "cta": v.cta.strip() if req.cta else "",
                    "image_idea": v.image_idea.strip(),
                }
            )
        if not out:
            raise AIServiceError("The AI returned an empty post. Please try again.", 502)
        if len(out) < req.variations:
            log.warning("platform=%s asked for %d variations, got %d", platform.id, req.variations, len(out))
        return out

    @staticmethod
    def _append_missing_hashtags(content: str, tags: list[str], platform: PlatformSpec) -> str:
        """Some models list hashtags in the `hashtags` field but leave them out of the post text.

        The text is what gets published, so put them where the platform expects them.
        On X only append if the post still fits the limit.
        """
        clean = []
        for t in tags:
            t = t.strip()
            if not t:
                continue
            t = t if t.startswith("#") else "#" + t
            if extract_hashtags(t) == [t] and t.lower() not in {c.lower() for c in clean}:
                clean.append(t)
        if not clean:
            return content
        if platform.id == "x":
            for n in range(min(2, len(clean)), 0, -1):
                candidate = f"{content} {' '.join(clean[:n])}"
                if char_count(candidate) <= platform.limit:
                    return candidate
            return content
        limit = {"instagram": 12, "linkedin": 3, "facebook": 3}.get(platform.id, 5)
        log.info("platform=%s: model left hashtags out of the text; appending %d", platform.id, min(limit, len(clean)))
        return f"{content}\n\n{' '.join(clean[:limit])}"
