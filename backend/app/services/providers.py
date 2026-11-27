"""Provider adapters: the only code that talks to OpenAI or Gemini.

Text providers take chat-style messages ({"role": system|user|assistant, "content": str})
and return the model's raw JSON text. Image providers take a prompt and return
(image bytes, mime type). Everything else (validation, retries, storage) is shared.
"""
import asyncio
import base64
import logging
import time

from app.core.config import Settings
from app.services.errors import AIServiceError, map_gemini_error, map_openai_error
from app.services.prompt_service import OUTPUT_SCHEMA, RESPONSE_FORMAT

log = logging.getLogger("postcraft.ai")

_BLOCKED_FINISH = {
    "SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
}


def _enum_name(value) -> str:
    return getattr(value, "name", None) or (str(value).split(".")[-1] if value is not None else "")


# ----------------------------------------------------------------- OpenAI

class OpenAITextProvider:
    name = "OpenAI"

    def __init__(self, settings: Settings, client):
        self.settings = settings
        self.client = client  # openai.AsyncOpenAI or a test double

    async def check(self) -> str:
        """Verify key + connectivity without generating anything. Returns the model checked."""
        try:
            await self.client.models.retrieve(self.settings.openai_model)
        except Exception as err:  # noqa: BLE001
            raise map_openai_error(err) from err
        return self.settings.openai_model

    async def complete_json(self, messages: list[dict]) -> str:
        try:
            resp = await self.client.chat.completions.create(
                model=self.settings.openai_model,
                messages=messages,
                response_format=RESPONSE_FORMAT,
                max_completion_tokens=self.settings.max_output_tokens,
            )
        except Exception as err:  # noqa: BLE001 - mapped to typed errors
            raise map_openai_error(err) from err

        if not resp.choices:
            raise AIServiceError("The AI service returned an empty response. Please try again.", 502)
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise AIServiceError("The AI declined to write this post. Try rephrasing the brief.", 422)
        if choice.finish_reason == "length":
            raise AIServiceError("The AI response was cut off before it finished. Please try again.", 502)
        if choice.finish_reason == "content_filter":
            raise AIServiceError("The response was blocked by OpenAI's content filter. Try rephrasing.", 422)
        if not choice.message.content:
            raise AIServiceError("The AI service returned an empty response. Please try again.", 502)
        return choice.message.content


class OpenAIImageProvider:
    name = "OpenAI"

    def __init__(self, settings: Settings, client):
        self.settings = settings
        self.client = client

    async def generate(self, prompt: str) -> tuple[bytes, str]:
        try:
            resp = await self.client.images.generate(
                model=self.settings.openai_image_model,
                prompt=prompt,
                size=self.settings.image_size,
                n=1,
            )
        except Exception as err:  # noqa: BLE001
            raise map_openai_error(err, "The image service") from err
        data = (resp.data or [None])[0]
        b64 = getattr(data, "b64_json", None) if data else None
        if not b64:
            raise AIServiceError("The image service returned no image. Please try again.", 502)
        try:
            return base64.b64decode(b64, validate=True), "image/png"
        except ValueError as err:
            raise AIServiceError("The image service returned an invalid image.", 502) from err


# ----------------------------------------------------------------- Gemini

def _gemini_contents(messages: list[dict]):
    """Split chat messages into Gemini's system instruction + contents (assistant -> model)."""
    from google.genai import types

    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = [
        types.Content(role="model" if m["role"] == "assistant" else "user", parts=[types.Part(text=m["content"])])
        for m in messages
        if m["role"] != "system"
    ]
    return system, contents


def _check_gemini_response(resp, *, image: bool = False):
    """Raise a clear error for blocked / truncated / empty responses; return the first candidate's parts."""
    feedback = getattr(resp, "prompt_feedback", None)
    if feedback is not None and getattr(feedback, "block_reason", None):
        raise AIServiceError("The request was blocked by Gemini's safety filters. Try rephrasing.", 422)
    candidates = getattr(resp, "candidates", None) or []
    if not candidates:
        raise AIServiceError("Gemini returned an empty response. Please try again.", 502)
    cand = candidates[0]
    reason = _enum_name(getattr(cand, "finish_reason", None))
    if reason in _BLOCKED_FINISH:
        raise AIServiceError("The response was blocked by Gemini's safety filters. Try rephrasing.", 422)
    if reason == "MAX_TOKENS":
        raise AIServiceError("The AI response was cut off before it finished. Please try again.", 502)
    if image and reason == "NO_IMAGE":
        raise AIServiceError("Gemini didn't return an image for this idea. Try again.", 502)
    content = getattr(cand, "content", None)
    return list(getattr(content, "parts", None) or [])


class GeminiTextProvider:
    name = "Gemini"

    def __init__(self, settings: Settings, client):
        self.settings = settings
        self.client = client  # google.genai.Client or a test double

    async def check(self) -> str:
        """Verify key + connectivity without generating anything (no generation quota used).

        Returns the first model in the chain that the API knows about.
        """
        last: Exception | None = None
        for model in self.settings.gemini_model_chain:
            try:
                await asyncio.wait_for(self.client.aio.models.get(model=model), 15)
                return model
            except Exception as err:  # noqa: BLE001
                last = map_gemini_error(err)
                if last.status_code != 503 or "isn't available" not in last.message:
                    raise last from err
        raise last

    async def complete_json(self, messages: list[dict]) -> str:
        from google.genai import types

        system, contents = _gemini_contents(messages)
        config = types.GenerateContentConfig(
            system_instruction=system or None,
            response_mime_type="application/json",
            response_json_schema=OUTPUT_SCHEMA,
            max_output_tokens=self.settings.max_output_tokens,
        )
        resp = await self._generate_with_fallback(contents, config)
        parts = _check_gemini_response(resp)
        # Skip "thought" parts; join the answer text.
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        if not text.strip():
            raise AIServiceError("Gemini returned an empty response. Please try again.", 502)
        return text


    # Pass 2: after a short pause, retry only the models that failed for a temporary reason
    # (overloaded, or cut off by the quick-handover limit), this time with the full timeout.
    # Models that are out of quota or retired are not retried. Skipped if the request is already old.
    RETRY_DELAY_SECONDS = 2.0
    RETRY_IF_ELAPSED_UNDER_SECONDS = 30.0

    async def _generate_with_fallback(self, contents, config):
        """Try the main model, then each fallback, on errors another model could avoid."""
        chain = self.settings.gemini_model_chain
        started = time.monotonic()
        last: AIServiceError | None = None
        temporary: list[str] = []

        async def attempt(model: str, limit: float | None):
            call = self.client.aio.models.generate_content(model=model, contents=contents, config=config)
            return await (asyncio.wait_for(call, limit) if limit else call)

        # Pass 1: whole chain. Every model but the last gets the quick-handover limit.
        for i, model in enumerate(chain):
            limit = None if i == len(chain) - 1 else self.settings.gemini_fallback_after_seconds
            try:
                resp = await attempt(model, limit)
                if i:
                    log.info("gemini fallback model %s succeeded", model)
                return resp
            except Exception as err:  # noqa: BLE001
                last = map_gemini_error(err)
                if not self._switchable(last):
                    raise last from err  # bad key, blocked request, ...: another model won't fix it
                if self._temporary(last):
                    temporary.append(model)
                log.warning("gemini model %s failed (%s): %s", model, last.status_code, last.message[:80])

        if not temporary or time.monotonic() - started > self.RETRY_IF_ELAPSED_UNDER_SECONDS:
            raise last
        await asyncio.sleep(self.RETRY_DELAY_SECONDS)

        # Pass 2: temporary failures only, full timeout.
        for model in temporary:
            try:
                resp = await attempt(model, None)
                log.info("gemini model %s succeeded on retry", model)
                return resp
            except Exception as err:  # noqa: BLE001
                last = map_gemini_error(err)
                if not self._switchable(last):
                    raise last from err
                log.warning("gemini model %s failed again (%s)", model, last.status_code)
        raise last

    @staticmethod
    def _temporary(err: AIServiceError) -> bool:
        return err.status_code == 504 or (err.status_code == 503 and "overloaded" in err.message)

    @staticmethod
    def _switchable(err: AIServiceError) -> bool:
        """429 quota, 503 overloaded, 504 timeout, retired model: worth trying the next model."""
        return err.status_code in (429, 504) or (
            err.status_code == 503 and ("overloaded" in err.message or "isn't available" in err.message)
        )


class GeminiImageProvider:
    name = "Gemini"

    def __init__(self, settings: Settings, client):
        self.settings = settings
        self.client = client

    async def generate(self, prompt: str) -> tuple[bytes, str]:
        from google.genai import types

        config = types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="1:1"),
        )
        try:
            resp = await self.client.aio.models.generate_content(
                model=self.settings.gemini_image_model, contents=prompt, config=config
            )
        except Exception as err:  # noqa: BLE001
            raise map_gemini_error(err, "The image service", image=True) from err

        for part in _check_gemini_response(resp, image=True):
            blob = getattr(part, "inline_data", None)
            if blob is not None and getattr(blob, "data", None):
                data = blob.data
                if isinstance(data, str):  # some transports return base64 text
                    data = base64.b64decode(data)
                return data, (getattr(blob, "mime_type", None) or "image/png")
        raise AIServiceError("Gemini didn't return an image for this idea. Try again.", 502)


# ----------------------------------------------------------------- factory

def build_providers(settings: Settings, openai_client=None, gemini_client=None):
    """Return (text_provider, image_provider) for the configured provider, or (None, None) without a key."""
    if settings.ai_provider == "gemini":
        client = gemini_client
        if client is None and settings.gemini_api_key is not None:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=settings.gemini_api_key.get_secret_value(),
                http_options=types.HttpOptions(timeout=int(settings.ai_timeout_seconds * 1000)),
            )
        if client is None:
            return None, None
        return GeminiTextProvider(settings, client), GeminiImageProvider(settings, client)

    client = openai_client
    if client is None and settings.openai_api_key is not None:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            timeout=settings.ai_timeout_seconds,
            max_retries=settings.openai_max_retries,
        )
    if client is None:
        return None, None
    return OpenAITextProvider(settings, client), OpenAIImageProvider(settings, client)
