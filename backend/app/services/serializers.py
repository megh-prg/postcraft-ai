"""Convert ORM rows to API schemas."""
from app.core.platforms import PLATFORMS, char_count
from app.models.database import Generation, Post, SavedPost
from app.models.schemas import GenerateRequest, GenerationOut, PlatformPost, PostVariant, SavedPostOut
from app.services.image_service import image_url
from app.services.prompt_service import build_image_prompt


def variant_out(v: dict, limit: int, platform_id: str = "x", brand: str = "") -> PostVariant:
    n = char_count(v["content"])
    idea = v.get("image_idea", "")
    return PostVariant(
        content=v["content"],
        character_count=n,
        over_limit=n > limit,
        hashtags=v.get("hashtags", []),
        cta=v.get("cta", ""),
        image_idea=idea,
        image_prompt=build_image_prompt(idea, platform_id, brand, for_chat_tool=True),
    )


def post_out(post: Post) -> PlatformPost:
    spec = PLATFORMS[post.platform]
    brand = ((post.generation.brief if post.generation else None) or {}).get("brand", "")
    variants = [variant_out(v, spec.limit, post.platform, brand) for v in post.variants]
    sel = min(post.selected_variant, len(variants) - 1)
    cur = variants[sel]
    return PlatformPost(
        id=post.id,
        platform=spec.name,
        platform_id=post.platform,
        content=cur.content,
        character_count=cur.character_count,
        char_limit=spec.limit,
        over_limit=cur.over_limit,
        hashtags=cur.hashtags,
        image_idea=cur.image_idea,
        image_prompt=cur.image_prompt,
        cta=cur.cta,
        variations=[v for i, v in enumerate(variants) if i != sel],
        variants=variants,
        selected_variant=sel,
        image_url=image_url(post.image_filename),
        updated_at=post.updated_at,
    )


def generation_out(gen: Generation, errors=None) -> GenerationOut:
    return GenerationOut(
        generation_id=gen.id,
        created_at=gen.created_at,
        brief=GenerateRequest.model_validate(gen.brief),
        posts=[post_out(p) for p in gen.posts],
        errors=errors or [],
    )


def saved_out(s: SavedPost) -> SavedPostOut:
    return SavedPostOut(
        id=s.id,
        created_at=s.created_at,
        platform=PLATFORMS[s.platform].name,
        platform_id=s.platform,
        topic=s.topic,
        content=s.content,
        character_count=char_count(s.content),
        hashtags=s.hashtags or [],
        cta=s.cta or "",
        image_idea=s.image_idea or "",
        image_url=image_url(s.image_filename),
        generation_id=s.generation_id,
    )
