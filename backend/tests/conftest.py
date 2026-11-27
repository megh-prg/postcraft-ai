"""Test fixtures: an in-process fake of the OpenAI async client (no network, no key)."""
import base64
import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

# 1x1 transparent PNG
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def platform_of(messages) -> str:
    # messages[1] is always the brief (later messages are retry feedback).
    return re.search(r"PLATFORM: (\w+)", messages[1]["content"]).group(1)


def default_handler(kw) -> str:
    """Return distinct, valid content per platform and per variation."""
    msgs = kw["messages"]
    platform = platform_of(msgs)
    n = int(re.search(r"Write exactly (\d)", msgs[1]["content"]).group(1))
    variants = [
        {
            "content": f"{platform} post v{i + 1}: QuickPlate makes dinner easy. #MealPrep #{platform}Tips",
            "hashtags": ["#MealPrep", f"#{platform}Tips"],
            "cta": "Try it free",
            "image_idea": f"A cozy kitchen scene for {platform}, variation {i + 1}.",
        }
        for i in range(n)
    ]
    return json.dumps({"variants": variants})


def completion(content: str, finish_reason: str = "stop", refusal=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(content=content, refusal=refusal))]
    )


class FakeCompletions:
    def __init__(self):
        self.calls: list[dict] = []
        self.handler = default_handler

    async def create(self, **kw):
        self.calls.append(kw)
        result = self.handler(kw)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, str):
            return completion(result)
        return result


class FakeImages:
    def __init__(self):
        self.calls: list[dict] = []
        self.error: BaseException | None = None

    async def generate(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return SimpleNamespace(data=[SimpleNamespace(b64_json=PNG_B64, url=None)])


class FakeModels:
    def __init__(self):
        self.calls: list[str] = []
        self.error: BaseException | None = None

    async def retrieve(self, model):
        self.calls.append(model)
        if self.error:
            raise self.error
        return SimpleNamespace(id=model)


class FakeOpenAI:
    def __init__(self):
        self.chat = SimpleNamespace(completions=FakeCompletions())
        self.images = FakeImages()
        self.models = FakeModels()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        openai_api_key="sk-test-not-real",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        images_dir=tmp_path / "images",
        serve_frontend=False,
        rate_limit_per_minute=1000,
        image_rate_limit_per_minute=1000,
    )


@pytest.fixture
def fake():
    return FakeOpenAI()


@pytest.fixture
def client(settings, fake):
    app = create_app(settings, openai_client=fake)
    with TestClient(app) as c:
        yield c


BRIEF = {
    "topic": "We launched QuickPlate, a 10-minute meal-prep app for busy parents",
    "brand": "QuickPlate",
    "audience": "working parents",
    "tone": "Friendly",
    "goal": "Engagement",
    "keywords": "meal prep, healthy eating",
    "link": "https://quickplate.example",
    "emojis": True,
    "hashtags": True,
    "cta": True,
    "variations": 1,
}


def brief(**overrides):
    return {**BRIEF, "platforms": ["x"], **overrides}


def png_bytes() -> bytes:
    return base64.b64decode(PNG_B64)
