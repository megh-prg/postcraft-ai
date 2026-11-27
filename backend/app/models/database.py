"""SQLAlchemy models and session plumbing (SQLite by default)."""
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from sqlalchemy import JSON, ForeignKey, Integer, String, Text, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Generation(Base):
    """One brief and the posts generated from it."""
    __tablename__ = "generations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    topic: Mapped[str] = mapped_column(Text)
    brief: Mapped[dict] = mapped_column(JSON)
    platforms: Mapped[list] = mapped_column(JSON)

    posts: Mapped[list["Post"]] = relationship(
        back_populates="generation", cascade="all, delete-orphan", order_by="Post.position"
    )


class Post(Base):
    """A platform's post inside a generation. `variants` holds 1-3 versions."""
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    generation_id: Mapped[int] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(20))
    position: Mapped[int] = mapped_column(default=0)
    # list[{content, hashtags, cta, image_idea}]
    variants: Mapped[list] = mapped_column(JSON)
    selected_variant: Mapped[int] = mapped_column(default=0)
    image_filename: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    generation: Mapped[Generation] = relationship(back_populates="posts")


class SavedPost(Base):
    """A snapshot the user explicitly saved."""
    __tablename__ = "saved_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    generation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    platform: Mapped[str] = mapped_column(String(20))
    topic: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    hashtags: Mapped[list] = mapped_column(JSON)
    cta: Mapped[str] = mapped_column(Text, default="")
    image_idea: Mapped[str] = mapped_column(Text, default="")
    image_filename: Mapped[str | None] = mapped_column(String(64), nullable=True)


def make_engine(url: str) -> Engine:
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args=connect_args)

    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):  # enforce ON DELETE CASCADE in SQLite
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


def init_db(engine: Engine) -> sessionmaker[Session]:
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def get_db(request: Request):
    db: Session = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()
