"""Platform definitions shared by prompting, validation and the API."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformSpec:
    id: str
    name: str
    limit: int
    rules: str


PLATFORMS: dict[str, PlatformSpec] = {
    "x": PlatformSpec(
        id="x",
        name="X",
        limit=280,
        rules=(
            "- HARD LIMIT: 280 characters total, counting every character including hashtags, the link and emojis. Aim for 200-260.\n"
            "- Open with a strong hook in the first few words.\n"
            "- One concise idea. No threads, no line-by-line lists.\n"
            "- If hashtags are allowed, use 1-2 relevant ones at most."
        ),
    ),
    "instagram": PlatformSpec(
        id="instagram",
        name="Instagram",
        limit=2200,
        rules=(
            "- Caption for a visual post. The first line must stop the scroll.\n"
            "- Conversational, warm caption, 60-180 words, short paragraphs with line breaks.\n"
            "- If emojis are allowed, use them naturally (not on every line).\n"
            "- If hashtags are allowed, finish with a block of 6-12 relevant, specific hashtags.\n"
            "- Links are not clickable in captions: if a link is given, say 'link in bio' instead of pasting it."
        ),
    ),
    "linkedin": PlatformSpec(
        id="linkedin",
        name="LinkedIn",
        limit=3000,
        rules=(
            "- Professional opening hook (the first ~140 characters show before 'see more').\n"
            "- Give useful insight or context: a lesson, a problem/solution, or a concrete takeaway. 120-250 words.\n"
            "- Readable structure: short paragraphs separated by blank lines; a short list is fine.\n"
            "- Professional CTA (e.g. invite perspectives, suggest reading more).\n"
            "- Avoid excessive emojis (0-2 max even when allowed) and use at most 3 hashtags at the end."
        ),
    ),
    "facebook": PlatformSpec(
        id="facebook",
        name="Facebook",
        limit=63206,
        rules=(
            "- Conversational, accessible, friendly. 40-120 words.\n"
            "- Encourage comments and shares (ask a simple question or invite people to tag someone).\n"
            "- Include the link directly if one is given.\n"
            "- If hashtags are allowed, use 0-3."
        ),
    ),
}

TONES = ["Professional", "Friendly", "Witty", "Inspirational", "Bold", "Educational", "Luxury", "Playful"]
GOALS = ["Awareness", "Engagement", "Drive traffic", "Sales / conversions", "Announcement", "Thought leadership"]

_HASHTAG_RE = re.compile(r"(?<![\w#&])#(\w*[^\W\d]\w*)", re.UNICODE)
_HASHTAG_LINE_RE = re.compile(r"^\s*(#\w+\s*)+$", re.UNICODE)


def extract_hashtags(text: str) -> list[str]:
    """Hashtags that actually appear in the text, de-duplicated case-insensitively, in order."""
    seen: set[str] = set()
    out: list[str] = []
    for m in _HASHTAG_RE.finditer(text):
        tag = "#" + m.group(1)
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def strip_hashtag_lines(text: str) -> str:
    """Remove lines that consist only of hashtags (used when hashtags are turned off)."""
    lines = [ln for ln in text.splitlines() if not _HASHTAG_LINE_RE.match(ln)]
    return "\n".join(lines).strip()


def char_count(text: str) -> int:
    # Count Unicode code points (what users perceive as characters for most text).
    return len(text)
