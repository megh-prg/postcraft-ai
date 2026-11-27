"""Maps OpenAI and Gemini SDK failures to user-facing errors with sensible HTTP status codes."""
import logging

import httpx
import openai
from google.genai import errors as genai_errors

log = logging.getLogger("postcraft.ai")


class AIServiceError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def map_openai_error(err: Exception, what: str = "The AI service") -> AIServiceError:
    # Order matters: APITimeoutError subclasses APIConnectionError.
    if isinstance(err, AIServiceError):
        return err
    if isinstance(err, openai.APITimeoutError):
        return AIServiceError(f"{what} timed out. Please try again.", 504)
    if isinstance(err, openai.APIConnectionError):
        return AIServiceError(f"Couldn't reach {what.lower()}. Check the server's internet connection.", 502)
    if isinstance(err, openai.AuthenticationError):
        return AIServiceError("OpenAI rejected the API key. Check OPENAI_API_KEY in backend/.env.", 503)
    if isinstance(err, openai.PermissionDeniedError):
        return AIServiceError(
            "Your OpenAI account doesn't have access to this model. Check the model name or your organization's access.",
            503,
        )
    if isinstance(err, openai.RateLimitError):
        body = err.body if isinstance(getattr(err, "body", None), dict) else {}
        if body.get("type") == "insufficient_quota" or body.get("code") in ("insufficient_quota", "credit_balance_exhausted"):
            # Not transient: retrying won't help until the account has credit.
            return AIServiceError(
                "Your OpenAI account has no API credits left. Add credits at platform.openai.com → Settings → Billing, then try again.",
                402,
            )
        return AIServiceError("OpenAI rate limit reached. Wait a moment and try again.", 429)
    if isinstance(err, openai.NotFoundError):
        return AIServiceError("The configured OpenAI model was not found. Check OPENAI_MODEL / OPENAI_IMAGE_MODEL.", 503)
    if isinstance(err, openai.BadRequestError):
        msg = getattr(err, "message", "") or str(err)
        if "safety" in msg.lower() or "moderation" in msg.lower() or "content_policy" in msg.lower():
            return AIServiceError("The request was blocked by OpenAI's content policy. Try rephrasing.", 422)
        log.warning("OpenAI bad request: %s", msg[:300])
        return AIServiceError("OpenAI rejected the request. Try adjusting the brief.", 502)
    if isinstance(err, openai.APIStatusError):
        return AIServiceError(f"{what} returned an error ({err.status_code}). Please try again.", 502)
    log.exception("Unexpected AI error", exc_info=err)
    return AIServiceError("Unexpected error while contacting the AI service.", 500)


def map_gemini_error(err: Exception, what: str = "The AI service", *, image: bool = False) -> AIServiceError:
    if isinstance(err, AIServiceError):
        return err
    if isinstance(err, (httpx.TimeoutException, TimeoutError)) or type(err).__name__ in ("TimeoutError", "ReadTimeout"):
        return AIServiceError(f"{what} timed out. Please try again.", 504)
    if isinstance(err, httpx.TransportError):
        return AIServiceError(f"Couldn't reach {what.lower()}. Check the server's internet connection.", 502)
    if isinstance(err, genai_errors.APIError):
        code = getattr(err, "code", 0) or 0
        status = (getattr(err, "status", "") or "").upper()
        msg = getattr(err, "message", "") or str(err)
        low = msg.lower()
        if code == 400 and ("api key" in low or "api_key" in low):
            return AIServiceError("Gemini rejected the API key. Check GEMINI_API_KEY in backend/.env.", 503)
        if code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return AIServiceError(
                "Gemini rejected the API key or doesn't allow access to this model. Check GEMINI_API_KEY and the model name.",
                503,
            )
        if code == 404 or status == "NOT_FOUND":
            # Google's message says why (e.g. "no longer available to new users") and what to use instead.
            detail = f" Google says: {msg.strip()[:220]}" if msg else ""
            return AIServiceError(f"The configured Gemini model isn't available. Check GEMINI_MODEL / GEMINI_IMAGE_MODEL.{detail}", 503)
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            if image and any(k in low for k in ("limit: 0", "free_tier", "free tier", "plan and billing")):
                return AIServiceError(
                    "Image generation isn't included in your Gemini plan (the free tier has no quota for this image model). "
                    "Enable billing in Google AI Studio to use it.",
                    402,
                )
            return AIServiceError(
                "Gemini quota reached for this API key (per-minute or daily free-tier limit). "
                "Wait a minute and try again, or check your plan at aistudio.google.com.",
                429,
            )
        if code == 400:
            if "safety" in low or "blocked" in low:
                return AIServiceError("The request was blocked by Gemini's safety filters. Try rephrasing.", 422)
            log.warning("Gemini bad request: %s", msg[:300])
            return AIServiceError("Gemini rejected the request. Try adjusting the brief.", 502)
        if code == 504 or status == "DEADLINE_EXCEEDED":
            return AIServiceError(f"{what} timed out. Please try again.", 504)
        if code == 503 or status == "UNAVAILABLE":
            return AIServiceError("Gemini is overloaded right now. Please try again in a moment.", 503)
        return AIServiceError(f"{what} returned an error ({code}). Please try again.", 502)
    log.exception("Unexpected AI error", exc_info=err)
    return AIServiceError("Unexpected error while contacting the AI service.", 500)
