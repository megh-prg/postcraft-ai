"""TEST-ONLY stand-in for the OpenAI API, for end-to-end UI testing without a real key.

It is never used by the application itself. Run it, then point the backend at it:

    uvicorn tests.stub_openai_server:app --port 8001
    OPENAI_API_KEY=stub OPENAI_BASE_URL=http://127.0.0.1:8001/v1 uvicorn app.main:app

Responses are canned (clearly not AI-written) and only exercise the request/response plumbing.
"""
import asyncio
import base64
import json
import random
import re
import struct
import time
import zlib

from fastapi import FastAPI, Request

app = FastAPI(title="Stub OpenAI (tests only)")

SAMPLES = {
    "X": "[stub] Dinner in 10 minutes, even on a Tuesday. QuickPlate plans it, lists it, done. {link} {tags}",
    "Instagram": "[stub] Tuesday, 6:42pm. Fridge stare-down. Sound familiar?\n\nQuickPlate turns 10 minutes of prep into a week of real dinners.\n\nSave this for Sunday and tell us your go-to weeknight meal below.\n\nLink in bio.\n\n{tags}",
    "LinkedIn": "[stub] Most working parents don't lack recipes. They lack decision time.\n\nWe built QuickPlate around one idea: planning should take less time than cooking.\n\nWhat we learned from 200 beta families:\n- Decisions, not cooking, are the bottleneck\n- A grocery list beats a recipe library\n\nHow does your team protect evening time? {link}\n\n{tags}",
    "Facebook": "[stub] Busy week? QuickPlate plans your dinners in 10 minutes, and the first month is free. Tag a parent who needs this! {link} {tags}",
}
TAGS = {"X": "#MealPrep", "Instagram": "#MealPrep #BusyParents #WeeknightDinner #FamilyMeals #HealthyEating #QuickMeals", "LinkedIn": "#WorkLifeBalance #Parenting", "Facebook": "#MealPrep"}


def _png(w=256, h=256) -> bytes:
    """Gradient PNG so the UI has something to show (labelled as a stub in the image idea)."""
    rows = b"".join(b"\x00" + bytes(c for x in range(w) for c in (x % 256, y % 256, 180)) for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    prompt = body["messages"][1]["content"]
    platform = re.search(r"PLATFORM: (\w+)", prompt).group(1)
    n = int(re.search(r"Write exactly (\d)", prompt).group(1))
    hashtags_on = "Hashtags: ON" in prompt
    link = re.search(r"Link: (\S+)", prompt)
    await asyncio.sleep(1.2 + random.random())
    variants = []
    for i in range(n):
        text = SAMPLES[platform].format(link=link.group(1) if link else "", tags=TAGS[platform] if hashtags_on else "").strip()
        if "Rewrite the draft" in prompt or "fresh alternative" in prompt:
            text = f"[stub rewrite {random.randint(100, 999)}] " + text
        if i:
            text = f"[stub version {i + 1}] " + text
        variants.append({
            "content": re.sub(r"[ \t]+\n", "\n", text),
            "hashtags": TAGS[platform].split() if hashtags_on else [],
            "cta": "Tag a parent" if "Call to action: ON" in prompt else "",
            "image_idea": f"[stub] A bright kitchen counter with prepped meal containers, styled for {platform}.",
        })
    return {
        "id": "chatcmpl-stub", "object": "chat.completion", "created": int(time.time()), "model": body["model"],
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": json.dumps({"variants": variants}), "refusal": None}}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


@app.post("/v1/images/generations")
async def images(request: Request):
    await asyncio.sleep(1.0)
    return {"created": int(time.time()), "data": [{"b64_json": base64.b64encode(_png()).decode()}]}
