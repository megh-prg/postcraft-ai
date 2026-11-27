"""Generation endpoints: create posts, regenerate one platform, apply edits."""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.platforms import PLATFORMS, extract_hashtags
from app.core.rate_limit import text_rate_limit
from app.models.database import Generation, Post, get_db
from app.models.schemas import (
    ApplyRequest,
    GenerateRequest,
    GenerationOut,
    PlatformError,
    PlatformPost,
    RegenerateRequest,
)
from app.services.errors import AIServiceError
from app.services.serializers import generation_out, post_out

router = APIRouter(tags=["generate"])
log = logging.getLogger("postcraft.generate")


@router.post(
    "/generate",
    response_model=GenerationOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(text_rate_limit)],
)
async def generate(req: GenerateRequest, request: Request, db: Session = Depends(get_db)):
    """Generate platform-specific posts for every selected platform (in parallel)."""
    ai = request.app.state.ai_service
    ai.ensure_configured()

    results = await asyncio.gather(
        *(ai.generate_platform(req, p) for p in req.platforms), return_exceptions=True
    )

    successes: list[tuple[str, list[dict]]] = []
    errors: list[PlatformError] = []
    first_error: AIServiceError | None = None
    for platform_id, result in zip(req.platforms, results):
        if isinstance(result, BaseException):
            err = result if isinstance(result, AIServiceError) else AIServiceError("Unexpected error.", 500)
            if not isinstance(result, AIServiceError):
                log.exception("generation failed for %s", platform_id, exc_info=result)
            first_error = first_error or err
            errors.append(PlatformError(platform_id=platform_id, platform=PLATFORMS[platform_id].name, error=err.message))
        else:
            successes.append((platform_id, result))

    if not successes:
        raise first_error  # every platform failed: surface the real reason and status

    gen = Generation(topic=req.topic, brief=req.model_dump(), platforms=list(req.platforms))
    for i, (platform_id, variants) in enumerate(successes):
        gen.posts.append(Post(platform=platform_id, position=req.platforms.index(platform_id), variants=variants))
    db.add(gen)
    db.commit()
    db.refresh(gen)
    remember_connected(request.app, successes)
    return generation_out(gen, errors)


def remember_connected(app, successes) -> None:
    from app.routes.status import remember

    settings = app.state.settings
    remember(app, "connected", f"Connected to {settings.provider_name}.", settings.text_model)


@router.post(
    "/generations/{generation_id}/platforms/{platform_id}/regenerate",
    response_model=PlatformPost,
    dependencies=[Depends(text_rate_limit)],
)
async def regenerate(
    generation_id: int,
    platform_id: str,
    body: RegenerateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Regenerate (or rewrite with an instruction) one platform's post. Other platforms are untouched."""
    gen = db.get(Generation, generation_id)
    if gen is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Generation not found.")
    if platform_id not in gen.platforms:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That platform isn't part of this generation.")

    ai = request.app.state.ai_service
    brief = GenerateRequest.model_validate(gen.brief)
    variants = await ai.generate_platform(
        brief, platform_id, instruction=body.instruction, previous=body.base_content
    )

    post = next((p for p in gen.posts if p.platform == platform_id), None)
    if post is None:  # platform failed during the original generation
        post = Post(platform=platform_id, position=gen.platforms.index(platform_id), variants=variants)
        gen.posts.append(post)
    else:
        old_image = post.image_filename
        post.variants = variants
        post.selected_variant = 0
        post.image_filename = None
        request.app.state.cleanup_image(db, old_image, exclude_post_id=post.id)
    db.commit()
    db.refresh(post)
    return post_out(post)


@router.patch("/posts/{post_id}", response_model=PlatformPost)
def apply_edit(post_id: int, body: ApplyRequest, db: Session = Depends(get_db)):
    """Apply the user's edited text to a variant and make it the selected version."""
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found.")
    if body.variant_index >= len(post.variants):
        raise HTTPException(422, "That variation doesn't exist.")

    content = body.content.strip()
    variants = [dict(v) for v in post.variants]  # new list so SQLAlchemy sees the change
    variants[body.variant_index] = {
        **variants[body.variant_index],
        "content": content,
        "hashtags": extract_hashtags(content),
    }
    post.variants = variants
    post.selected_variant = body.variant_index
    db.commit()
    db.refresh(post)
    return post_out(post)
