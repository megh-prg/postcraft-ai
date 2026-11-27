"""Builds the prompts and the JSON schema the model must answer with."""
from app.core.platforms import PLATFORMS, PlatformSpec
from app.models.schemas import GenerateRequest

SYSTEM_PROMPT = """You are PostCraft, an expert social media copywriter. You write native, high-performing posts tailored to one specific platform at a time.

Principles:
- Write for the platform you are given. Its format, length and culture matter more than reusing a generic caption.
- Never invent statistics, quotes, prices, dates, customer names or claims that the brief does not support.
- Sound like a real person, not a press release. Avoid clichés such as "game-changer", "unlock", "elevate", "revolutionize", "in today's fast-paced world".
- Work the requested keywords in naturally; do not keyword-stuff.
- Follow the emoji / hashtag / call-to-action settings exactly.

Output fields for every variant:
- content: the complete, ready-to-paste post exactly as it would be published, including any hashtags and the call to action. No surrounding quotes, no markdown headings, no labels. Format it the way the platform expects: for Instagram, LinkedIn and Facebook, separate paragraphs with a blank line (two newline characters) instead of writing one long block. When hashtags are on, they must appear inside content (not only in the hashtags list).
- hashtags: the hashtags used in content (with the # sign). Empty list if hashtags are off.
- cta: the call-to-action phrase used in content, or an empty string if CTAs are off.
- image_idea: one or two sentences describing a visual to pair with the post, written as a prompt for an image generator. Describe subject, setting, composition and mood. Do not ask for text, words or logos in the image."""

OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["variants"],
    "properties": {
        "variants": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["content", "hashtags", "cta", "image_idea"],
                "properties": {
                    "content": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "cta": {"type": "string"},
                    "image_idea": {"type": "string"},
                },
            },
        }
    },
}

RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "social_posts", "strict": True, "schema": OUTPUT_SCHEMA},
}


def _brief_lines(req: GenerateRequest) -> list[str]:
    lines = [f"Topic / what to communicate:\n{req.topic}", ""]
    if req.brand:
        lines.append(f"Brand / author: {req.brand}")
    if req.audience:
        lines.append(f"Target audience: {req.audience}")
    lines.append(f"Tone: {req.tone}")
    lines.append(f"Goal: {req.goal}")
    if req.keywords:
        lines.append(f"Keywords to include naturally: {req.keywords}")
    if req.link:
        lines.append(f"Link: {req.link}")
    return lines


def _settings_lines(req: GenerateRequest) -> list[str]:
    return [
        f"- Emojis: {'allowed, use tastefully as suits the platform' if req.emojis else 'OFF - do not use any emojis'}",
        f"- Hashtags: {'ON - follow the platform guidance' if req.hashtags else 'OFF - do not include any hashtags; return an empty hashtags list'}",
        f"- Call to action: {'ON - end with a clear, platform-appropriate CTA' if req.cta else 'OFF - no explicit call to action; return an empty cta string'}",
    ]


def build_messages(
    req: GenerateRequest,
    platform: PlatformSpec,
    *,
    instruction: str = "",
    previous: str = "",
) -> list[dict]:
    n = req.variations
    parts = [
        f"PLATFORM: {platform.name}",
        f"Character limit: {platform.limit} (hard limit, count every character)",
        "Platform rules:",
        platform.rules,
        "",
        "BRIEF",
        *_brief_lines(req),
        "",
        "SETTINGS",
        *_settings_lines(req),
        "",
        (
            f"Write exactly {n} distinct variations. Each must take a genuinely different angle or hook "
            "(not just swapped words)."
            if n > 1
            else "Write exactly 1 variation."
        ),
    ]
    if previous and instruction:
        parts += [
            "",
            "CURRENT DRAFT",
            previous,
            "",
            f"Rewrite the draft following this instruction: {instruction}",
            "Keep everything else consistent with the brief, settings and platform rules.",
        ]
    elif previous:
        parts += [
            "",
            "PREVIOUS DRAFT (the user wants a fresh alternative)",
            previous,
            "",
            "Write a new version with a different hook and angle from the previous draft.",
        ]
    elif instruction:
        parts += ["", f"Additional instruction: {instruction}"]

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]


def build_shorten_message(platform: PlatformSpec, over: list[tuple[int, int]]) -> dict:
    details = ", ".join(f"variation {i + 1} is {count} characters" for i, count in over)
    return {
        "role": "user",
        "content": (
            f"Too long for {platform.name}: {details}. The hard limit is {platform.limit} characters. "
            "Return all variations again, rewriting the over-limit ones to fit comfortably under the limit "
            "while keeping their hook and message."
        ),
    }


def build_image_prompt(image_idea: str, platform_id: str, brand: str = "", *, for_chat_tool: bool = False) -> str:
    """Prompt for an image model. `for_chat_tool` adds an explicit request so it can be pasted
    into free consumer tools (Gemini app, Microsoft Designer, Canva) that also chat."""
    if not image_idea.strip():
        return ""
    platform = PLATFORMS[platform_id]
    aspect = "square composition" if platform_id in ("instagram", "facebook") else "landscape-friendly composition"
    brand_part = f" for the brand {brand}" if brand else ""
    lead = "Generate an image: " if for_chat_tool else ""
    return (
        f"{lead}{image_idea.strip()}\n\n"
        f"Style: polished, modern social media visual{brand_part}, suitable for {platform.name}; {aspect}; "
        "natural lighting, high detail. Do not include any text, letters, watermarks or logos."
    )
