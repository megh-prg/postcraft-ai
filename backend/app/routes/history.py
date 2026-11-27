"""History of generations and explicitly saved posts."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.platforms import extract_hashtags
from app.models.database import Generation, Post, SavedPost, get_db
from app.models.schemas import GenerationOut, GenerationSummary, SaveRequest, SavedPostOut
from app.services.serializers import generation_out, saved_out

router = APIRouter(tags=["history"])


# ---------- generations ----------

@router.get("/history", response_model=list[GenerationSummary])
def list_generations(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    counts = (
        select(Post.generation_id, func.count(Post.id).label("n")).group_by(Post.generation_id).subquery()
    )
    rows = db.execute(
        select(Generation, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.generation_id == Generation.id)
        .order_by(Generation.created_at.desc(), Generation.id.desc())
        .limit(limit)
    ).all()
    return [
        GenerationSummary(id=g.id, created_at=g.created_at, topic=g.topic, platforms=g.platforms, post_count=n)
        for g, n in rows
    ]


@router.get("/history/{generation_id}", response_model=GenerationOut)
def get_generation(generation_id: int, db: Session = Depends(get_db)):
    gen = db.scalar(
        select(Generation).where(Generation.id == generation_id).options(selectinload(Generation.posts))
    )
    if gen is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Generation not found.")
    return generation_out(gen)


@router.delete("/history/{generation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_generation(generation_id: int, request: Request, db: Session = Depends(get_db)):
    gen = db.get(Generation, generation_id)
    if gen is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Generation not found.")
    images = [p.image_filename for p in gen.posts if p.image_filename]
    db.delete(gen)
    db.commit()
    for name in images:
        request.app.state.cleanup_image(db, name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- saved posts ----------

@router.get("/saved", response_model=list[SavedPostOut])
def list_saved(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    rows = db.scalars(select(SavedPost).order_by(SavedPost.created_at.desc(), SavedPost.id.desc()).limit(limit))
    return [saved_out(s) for s in rows]


@router.post("/saved", response_model=SavedPostOut, status_code=status.HTTP_201_CREATED)
def save_post(body: SaveRequest, db: Session = Depends(get_db)):
    post = db.get(Post, body.post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found.")
    if body.variant_index >= len(post.variants):
        raise HTTPException(422, "That variation doesn't exist.")
    variant = post.variants[body.variant_index]
    content = body.content.strip()
    saved = SavedPost(
        generation_id=post.generation_id,
        platform=post.platform,
        topic=post.generation.topic,
        content=content,
        hashtags=extract_hashtags(content),
        cta=variant.get("cta", ""),
        image_idea=variant.get("image_idea", ""),
        image_filename=post.image_filename,
    )
    db.add(saved)
    db.commit()
    db.refresh(saved)
    return saved_out(saved)


@router.delete("/saved/{saved_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved(saved_id: int, request: Request, db: Session = Depends(get_db)):
    saved = db.get(SavedPost, saved_id)
    if saved is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Saved post not found.")
    image = saved.image_filename
    db.delete(saved)
    db.commit()
    request.app.state.cleanup_image(db, image)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
