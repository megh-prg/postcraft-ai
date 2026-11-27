"""The same API, served by the Gemini provider (fake google-genai client, no network)."""
import json
import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from google.genai import types

from app.core.config import Settings
from app.main import create_app
from tests.conftest import brief

JPEG = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


def text_response(text: str, finish=types.FinishReason.STOP, block_reason=None):
    return SimpleNamespace(
        prompt_feedback=SimpleNamespace(block_reason=block_reason) if block_reason else None,
        candidates=[SimpleNamespace(
            finish_reason=finish,
            content=SimpleNamespace(parts=[SimpleNamespace(text=text, thought=False, inline_data=None)]),
        )],
    )


def image_response(data=JPEG, mime="image/jpeg"):
    return SimpleNamespace(
        prompt_feedback=None,
        candidates=[SimpleNamespace(
            finish_reason=types.FinishReason.STOP,
            content=SimpleNamespace(parts=[SimpleNamespace(text=None, inline_data=SimpleNamespace(data=data, mime_type=mime))]),
        )],
    )


def prompt_text(call) -> str:
    return call["contents"][0].parts[0].text


def default_text(call):
    prompt = prompt_text(call)
    platform = re.search(r"PLATFORM: (\w+)", prompt).group(1)
    n = int(re.search(r"Write exactly (\d)", prompt).group(1))
    return text_response(json.dumps({"variants": [
        {"content": f"Gemini {platform} v{i + 1} #MealPrep", "hashtags": ["#MealPrep"], "cta": "Try it", "image_idea": f"{platform} kitchen"}
        for i in range(n)
    ]}))


class FakeGeminiModels:
    def __init__(self):
        self.calls = []
        self.text_handler = default_text
        self.image_handler = lambda call: image_response()
        self.get_calls = []
        self.get_handler = lambda model: SimpleNamespace(name=f"models/{model}")

    async def get(self, *, model):
        self.get_calls.append(model)
        result = self.get_handler(model)
        if isinstance(result, BaseException):
            raise result
        return result

    async def generate_content(self, *, model, contents, config):
        call = {"model": model, "contents": contents, "config": config}
        self.calls.append(call)
        is_image = bool(config and config.response_modalities)
        result = (self.image_handler if is_image else self.text_handler)(call)
        if isinstance(result, BaseException):
            raise result
        return result


class FakeGemini:
    def __init__(self):
        self.aio = SimpleNamespace(models=FakeGeminiModels())


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch):
    from app.services.providers import GeminiTextProvider
    monkeypatch.setattr(GeminiTextProvider, "RETRY_DELAY_SECONDS", 0)


@pytest.fixture
def gemini():
    return FakeGemini()


@pytest.fixture
def gsettings(tmp_path):
    return Settings(
        _env_file=None,
        ai_provider="gemini",
        gemini_api_key="test-gemini-key",
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        images_dir=tmp_path / "images",
        serve_frontend=False,
        rate_limit_per_minute=1000,
        image_rate_limit_per_minute=1000,
    )


@pytest.fixture
def gclient(gsettings, gemini):
    with TestClient(create_app(gsettings, gemini_client=gemini)) as c:
        yield c


def api_error(code, status, message):
    cls = genai_errors.ServerError if code >= 500 else genai_errors.ClientError
    return cls(code, {"error": {"code": code, "status": status, "message": message}})


def test_config_reports_gemini(gclient):
    cfg = gclient.get("/api/config").json()
    assert cfg["provider"] == "gemini" and cfg["provider_name"] == "Gemini"
    assert cfg["model"] == "gemini-3.1-flash-lite" and cfg["image_model"] == "gemini-3.1-flash-image"
    assert cfg["ai_configured"] and cfg["image_configured"]


def test_generate_all_platforms_with_gemini(gclient, gemini):
    r = gclient.post("/api/generate", json=brief(platforms=["x", "instagram", "linkedin", "facebook"], variations=2))
    assert r.status_code == 201, r.text
    posts = r.json()["posts"]
    assert [p["content"] for p in posts] == ["Gemini X v1 #MealPrep", "Gemini Instagram v1 #MealPrep",
                                             "Gemini LinkedIn v1 #MealPrep", "Gemini Facebook v1 #MealPrep"]
    assert all(len(p["variants"]) == 2 for p in posts)
    call = gemini.aio.models.calls[0]
    assert call["model"] == "gemini-3.1-flash-lite"
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema["required"] == ["variants"]
    assert "PostCraft" in call["config"].system_instruction  # system prompt goes to system_instruction
    assert call["contents"][0].role == "user"


def test_gemini_over_limit_retry_uses_model_role(gclient, gemini):
    n = {"calls": 0}

    def handler(call):
        n["calls"] += 1
        text = "Z" * 400 if n["calls"] == 1 else "Short now #Ok"
        return text_response(json.dumps({"variants": [{"content": text, "hashtags": [], "cta": "", "image_idea": "i"}]}))

    gemini.aio.models.text_handler = handler
    post = gclient.post("/api/generate", json=brief()).json()["posts"][0]
    assert post["content"] == "Short now #Ok"
    retry = gemini.aio.models.calls[1]["contents"]
    assert [c.role for c in retry] == ["user", "model", "user"]


@pytest.mark.parametrize("response,status", [
    (lambda c: text_response("", block_reason="SAFETY"), 422),
    (lambda c: text_response('{"variants": [', finish=types.FinishReason.MAX_TOKENS), 502),
    (lambda c: text_response("{}", finish=types.FinishReason.SAFETY), 422),
    (lambda c: text_response("not json"), 502),
    (lambda c: SimpleNamespace(prompt_feedback=None, candidates=[]), 502),
])
def test_gemini_bad_responses(gclient, gemini, response, status):
    gemini.aio.models.text_handler = response
    assert gclient.post("/api/generate", json=brief()).status_code == status


@pytest.mark.parametrize("error,status,snippet", [
    (api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded"), 429, "Gemini quota reached"),
    (api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), 503, "GEMINI_API_KEY"),
    (api_error(403, "PERMISSION_DENIED", "denied"), 503, "GEMINI_API_KEY"),
    (api_error(404, "NOT_FOUND", "models/x is not found"), 503, "GEMINI_MODEL"),
    (api_error(503, "UNAVAILABLE", "overloaded"), 503, "overloaded"),
    (httpx.ReadTimeout("slow"), 504, "timed out"),
    (httpx.ConnectError("down"), 502, "Couldn't reach"),
])
def test_gemini_errors(gclient, gemini, error, status, snippet):
    gemini.aio.models.text_handler = lambda c: error
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == status
    assert snippet in r.json()["error"]


def test_gemini_image_flow(gclient, gemini):
    post = gclient.post("/api/generate", json=brief(platforms=["instagram"])).json()["posts"][0]
    r = gclient.post(f"/api/posts/{post['id']}/image", json={})
    assert r.status_code == 200, r.text
    url = r.json()["image_url"]
    assert url.endswith(".jpg")
    call = gemini.aio.models.calls[-1]
    assert call["model"] == "gemini-3.1-flash-image"
    assert call["config"].response_modalities == ["IMAGE"]
    assert "Instagram kitchen" in call["contents"]
    img = gclient.get(url)
    assert img.status_code == 200 and img.content == JPEG
    assert img.headers["content-type"] == "image/jpeg"
    assert gclient.get(url + "?download=1").headers["content-disposition"].endswith('.jpg"')


def test_gemini_image_not_on_free_tier(gclient, gemini):
    post = gclient.post("/api/generate", json=brief()).json()["posts"][0]
    gemini.aio.models.image_handler = lambda c: api_error(
        429, "RESOURCE_EXHAUSTED", "Quota exceeded for metric: generate_content_free_tier_requests, limit: 0"
    )
    r = gclient.post(f"/api/posts/{post['id']}/image", json={})
    assert r.status_code == 402 and "isn't included in your Gemini plan" in r.json()["error"]


def test_gemini_image_returns_no_image(gclient, gemini):
    post = gclient.post("/api/generate", json=brief()).json()["posts"][0]
    gemini.aio.models.image_handler = lambda c: text_response("I can't draw that")
    r = gclient.post(f"/api/posts/{post['id']}/image", json={})
    assert r.status_code == 502 and "didn't return an image" in r.json()["error"]


def test_gemini_missing_key(tmp_path):
    s = Settings(_env_file=None, ai_provider="gemini", gemini_api_key="", openai_api_key="sk-ignored",
                 database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}", images_dir=tmp_path / "img",
                 serve_frontend=False)
    with TestClient(create_app(s)) as c:
        cfg = c.get("/api/config").json()
        assert cfg["ai_configured"] is False and cfg["api_key_env"] == "GEMINI_API_KEY"
        r = c.post("/api/generate", json=brief())
        assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["error"]
        r = c.post("/api/posts/1/image", json={})
        assert r.status_code == 503 and "requires a Gemini API connection" in r.json()["error"]


def test_real_gemini_client_is_built_from_settings(tmp_path):
    """No fake injected: the factory builds a google-genai client (no request is sent)."""
    s = Settings(_env_file=None, ai_provider="gemini", gemini_api_key="k",
                 database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}", images_dir=tmp_path / "img",
                 serve_frontend=False)
    app = create_app(s)
    assert type(app.state.ai_service.provider).__name__ == "GeminiTextProvider"
    assert type(app.state.image_service.provider).__name__ == "GeminiImageProvider"


# ---------- model fallback ----------

def test_falls_back_when_main_model_overloaded(gclient, gemini):
    def handler(call):
        if call["model"] == "gemini-3.1-flash-lite":
            return api_error(503, "UNAVAILABLE", "This model is currently experiencing high demand.")
        return default_text(call)

    gemini.aio.models.text_handler = handler
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == 201
    assert [c["model"] for c in gemini.aio.models.calls] == ["gemini-3.1-flash-lite", "gemini-3.8-flash"]


@pytest.mark.parametrize("error", [
    api_error(404, "NOT_FOUND", "This model is no longer available to new users."),
    api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded"),
    httpx.ReadTimeout("slow"),
])
def test_falls_back_on_retired_quota_or_timeout(gclient, gemini, error):
    gemini.aio.models.text_handler = lambda c: error if c["model"] == "gemini-3.1-flash-lite" else default_text(c)
    assert gclient.post("/api/generate", json=brief()).status_code == 201


def test_no_fallback_for_bad_key(gclient, gemini):
    gemini.aio.models.text_handler = lambda c: api_error(400, "INVALID_ARGUMENT", "API key not valid.")
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == 503
    assert len(gemini.aio.models.calls) == 1  # switching models can't fix a bad key


def test_retired_model_message_includes_googles_reason(gclient, gemini):
    gemini.aio.models.text_handler = lambda c: api_error(404, "NOT_FOUND", "This model is no longer available to new users.")
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == 503
    assert "no longer available to new users" in r.json()["error"]
    assert [c["model"] for c in gemini.aio.models.calls] == ["gemini-3.1-flash-lite", "gemini-3.8-flash"]


def test_image_quota_plan_message(gclient, gemini):
    post = gclient.post("/api/generate", json=brief()).json()["posts"][0]
    gemini.aio.models.image_handler = lambda c: api_error(
        429, "RESOURCE_EXHAUSTED", "You exceeded your current quota, please check your plan and billing details."
    )
    r = gclient.post(f"/api/posts/{post['id']}/image", json={})
    assert r.status_code == 402 and "isn't included in your Gemini plan" in r.json()["error"]


def test_google_504_is_a_timeout_and_falls_back(gclient, gemini):
    gemini.aio.models.text_handler = lambda c: (
        api_error(504, "DEADLINE_EXCEEDED", "Deadline expired") if c["model"] == "gemini-3.1-flash-lite" else default_text(c)
    )
    assert gclient.post("/api/generate", json=brief()).status_code == 201


def test_whole_chain_overloaded_gets_one_more_pass(gclient, gemini, monkeypatch):
    from app.services.providers import GeminiTextProvider
    monkeypatch.setattr(GeminiTextProvider, "RETRY_DELAY_SECONDS", 0)
    n = {"calls": 0}

    def handler(c):
        n["calls"] += 1
        return api_error(503, "UNAVAILABLE", "high demand") if n["calls"] <= 2 else default_text(c)

    gemini.aio.models.text_handler = handler
    assert gclient.post("/api/generate", json=brief()).status_code == 201
    assert [c["model"] for c in gemini.aio.models.calls] == ["gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite"]


def test_persistent_overload_gives_up_after_second_pass(gclient, gemini, monkeypatch):
    from app.services.providers import GeminiTextProvider
    monkeypatch.setattr(GeminiTextProvider, "RETRY_DELAY_SECONDS", 0)
    gemini.aio.models.text_handler = lambda c: api_error(503, "UNAVAILABLE", "high demand")
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == 503 and "overloaded" in r.json()["error"]
    assert len(gemini.aio.models.calls) == 4


def test_hanging_main_model_hands_over_quickly(gsettings, gemini):
    import asyncio
    import time
    gsettings.gemini_fallback_after_seconds = 0.2
    models = gemini.aio.models
    original = models.generate_content

    async def slow_then_ok(*, model, contents, config):
        if model == "gemini-3.1-flash-lite":
            await asyncio.sleep(5)
        return await original(model=model, contents=contents, config=config)

    models.generate_content = slow_then_ok
    with TestClient(create_app(gsettings, gemini_client=gemini)) as c:
        t = time.monotonic()
        r = c.post("/api/generate", json=brief())
        assert r.status_code == 201
        assert time.monotonic() - t < 3


def test_timed_out_main_model_is_retried_when_fallback_out_of_quota(gclient, gemini):
    """Main model is slower than the handover limit and the fallback is out of quota."""
    n = {"main": 0}

    def handler(c):
        if c["model"] == "gemini-3.1-flash-lite":
            n["main"] += 1
            return api_error(504, "DEADLINE_EXCEEDED", "Deadline expired") if n["main"] == 1 else default_text(c)
        return api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded")

    gemini.aio.models.text_handler = handler
    assert gclient.post("/api/generate", json=brief()).status_code == 201
    assert [c["model"] for c in gemini.aio.models.calls] == ["gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite"]


def test_quota_only_failures_are_not_retried(gclient, gemini):
    gemini.aio.models.text_handler = lambda c: api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded")
    r = gclient.post("/api/generate", json=brief())
    assert r.status_code == 429
    assert len(gemini.aio.models.calls) == 2  # each model once; retrying quota errors is pointless


# ---------- verified connection status ----------

def test_status_connected_uses_no_generation(gclient, gemini):
    st = gclient.get("/api/status").json()
    assert st["state"] == "connected" and st["connected"] is True
    assert st["model"] == "gemini-3.1-flash-lite" and st["provider_name"] == "Gemini"
    assert gemini.aio.models.calls == []  # verified via a model lookup, not a generation


def test_status_bad_key(gclient, gemini):
    gemini.aio.models.get_handler = lambda m: api_error(400, "INVALID_ARGUMENT", "API key not valid.")
    st = gclient.get("/api/status").json()
    assert st["state"] == "auth_error" and st["connected"] is False
    assert "GEMINI_API_KEY" in st["message"]


def test_status_unreachable_then_refresh(gclient, gemini):
    gemini.aio.models.get_handler = lambda m: httpx.ConnectError("down")
    assert gclient.get("/api/status").json()["state"] == "unavailable"
    gemini.aio.models.get_handler = lambda m: SimpleNamespace(name=m)
    assert gclient.get("/api/status").json()["state"] == "unavailable"  # cached briefly
    assert gclient.get("/api/status?refresh=1").json()["state"] == "connected"


def test_status_skips_unknown_main_model(gclient, gemini):
    gemini.aio.models.get_handler = lambda m: (
        api_error(404, "NOT_FOUND", "not found") if m == "gemini-3.1-flash-lite" else SimpleNamespace(name=m)
    )
    st = gclient.get("/api/status").json()
    assert st["state"] == "connected" and st["model"] == "gemini-3.8-flash"


def test_successful_generation_marks_connected(gclient, gemini):
    gemini.aio.models.get_handler = lambda m: httpx.ConnectError("down")
    assert gclient.get("/api/status").json()["state"] == "unavailable"
    assert gclient.post("/api/generate", json=brief()).status_code == 201
    assert gclient.get("/api/status").json()["state"] == "connected"
