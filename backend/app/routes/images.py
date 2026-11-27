"""Optional AI image generation for a post, plus serving stored images."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.rate_limit import image_rate_limit
from app.models.database import Post, get_db
from app.models.schemas import ImageOut, ImageRequest
from app.services.image_service import media_type_for
from app.services.prompt_service import build_image_prompt
from app.services.serializers import post_out

router = APIRouter(tags=["images"])


@router.post("/posts/{post_id}/image", response_model=ImageOut, dependencies=[Depends(image_rate_limit)])
async def generate_image(post_id: int, body: ImageRequest, request: Request, db: Session = Depends(get_db)):
    """Generate (or regenerate) an image from the post's image idea. Only runs when the user asks."""
    images = request.app.state.image_service
    images.ensure_configured()

    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found.")
    idx = min(body.variant_index, len(post.variants) - 1)
    idea = post.variants[idx].get("image_idea", "").strip()
    if not idea:
        raise HTTPException(422, "This post has no image idea to generate from.")

    prompt = build_image_prompt(idea, post.platform, post.generation.brief.get("brand", ""))
    filename = await images.generate(prompt)

    old = post.image_filename
    post.image_filename = filename
    db.commit()
    db.refresh(post)
    request.app.state.cleanup_image(db, old, exclude_post_id=post.id)
    out = post_out(post)
    return ImageOut(image_url=out.image_url, post=out)


@router.get("/images/{filename}", include_in_schema=False)
def get_image(filename: str, request: Request, download: bool = Query(False)):
    path = request.app.state.image_service.path_for(filename)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image not found.")
    headers = {"Cache-Control": "public, max-age=31536000, immutable"}
    media_type = media_type_for(filename)
    if download:
        ext = filename.rsplit(".", 1)[-1]
        return FileResponse(path, media_type=media_type, filename=f"postcraft-{filename[:8]}.{ext}", headers=headers)
    return FileResponse(path, media_type=media_type, headers=headers)
