"""Pydantic request / response schemas."""
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

PlatformId = Literal["x", "instagram", "linkedin", "facebook"]
Tone = Literal["Professional", "Friendly", "Witty", "Inspirational", "Bold", "Educational", "Luxury", "Playful"]
Goal = Literal["Awareness", "Engagement", "Drive traffic", "Sales / conversions", "Announcement", "Thought leadership"]


# ---------- requests ----------

class GenerateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    topic: str = Field(min_length=3, max_length=3000)
    brand: str = Field("", max_length=200)
    audience: str = Field("", max_length=300)
    tone: Tone = "Friendly"
    goal: Goal = "Engagement"
    keywords: str = Field("", max_length=300)
    link: str = Field("", max_length=500)
    platforms: list[PlatformId] = Field(min_length=1, max_length=4)
    emojis: bool = True
    hashtags: bool = True
    cta: bool = True
    variations: int = Field(1, ge=1, le=3)

    @field_validator("platforms")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("link")
    @classmethod
    def _valid_link(cls, v: str) -> str:
        if not v:
            return v
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in v:
            raise ValueError("Link must be a full URL starting with http:// or https://")
        return v


class RegenerateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    instruction: str = Field("", max_length=500)
    base_content: str = Field("", max_length=8000)


class ApplyRequest(BaseModel):
    variant_index: int = Field(0, ge=0, le=2)
    content: str = Field(min_length=1, max_length=70000)


class SaveRequest(BaseModel):
    post_id: int
    variant_index: int = Field(0, ge=0, le=2)
    content: str = Field(min_length=1, max_length=70000)


class ImageRequest(BaseModel):
    variant_index: int = Field(0, ge=0, le=2)


# ---------- responses ----------

class PostVariant(BaseModel):
    content: str
    character_count: int
    over_limit: bool
    hashtags: list[str]
    cta: str
    image_idea: str
    image_prompt: str = ""  # ready to paste into a free image tool


class PlatformPost(BaseModel):
    """One platform's post. Top-level fields mirror the selected variant."""
    id: int
    platform: str               # display name, e.g. "Instagram"
    platform_id: PlatformId
    content: str
    character_count: int
    char_limit: int
    over_limit: bool
    hashtags: list[str]
    image_idea: str
    image_prompt: str = ""
    cta: str
    variations: list[PostVariant]  # alternative versions (excluding the selected one)
    variants: list[PostVariant]    # every version, in order
    selected_variant: int
    image_url: str | None = None
    updated_at: datetime


class PlatformError(BaseModel):
    platform_id: PlatformId
    platform: str
    error: str


class GenerationOut(BaseModel):
    generation_id: int
    created_at: datetime
    brief: GenerateRequest
    posts: list[PlatformPost]
    errors: list[PlatformError] = []


class GenerationSummary(BaseModel):
    id: int
    created_at: datetime
    topic: str
    platforms: list[PlatformId]
    post_count: int


class SavedPostOut(BaseModel):
    id: int
    created_at: datetime
    platform: str
    platform_id: PlatformId
    topic: str
    content: str
    character_count: int
    hashtags: list[str]
    cta: str
    image_idea: str
    image_url: str | None = None
    generation_id: int | None = None


class ImageOut(BaseModel):
    image_url: str
    post: PlatformPost


class ErrorOut(BaseModel):
    error: str
