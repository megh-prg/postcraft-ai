import json

import httpx
import openai
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.conftest import brief, completion, png_bytes

REQ = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


# ---------- generation ----------

def test_generate_single_platform(client, fake):
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["errors"] == []
    [post] = data["posts"]
    assert post["platform"] == "X" and post["platform_id"] == "x"
    assert post["character_count"] == len(post["content"])
    assert post["char_limit"] == 280 and post["over_limit"] is False
    assert post["hashtags"] == ["#MealPrep", "#XTips"]
    assert post["image_idea"] and post["cta"] == "Try it free"
    assert post["variations"] == []
    # The request used strict structured output
    call = fake.chat.completions.calls[0]
    assert call["response_format"]["type"] == "json_schema"
    assert call["response_format"]["json_schema"]["strict"] is True


def test_generate_multiple_platforms_are_distinct(client, fake):
    r = client.post("/api/generate", json=brief(platforms=["x", "instagram", "linkedin", "facebook"]))
    assert r.status_code == 201
    posts = r.json()["posts"]
    assert [p["platform_id"] for p in posts] == ["x", "instagram", "linkedin", "facebook"]
    assert len({p["content"] for p in posts}) == 4
    # Each platform got its own prompt with its own rules
    prompts = [c["messages"][1]["content"] for c in fake.chat.completions.calls]
    assert any("280" in p and "PLATFORM: X" in p for p in prompts)
    assert any("link in bio" in p and "PLATFORM: Instagram" in p for p in prompts)


def test_generate_variations(client):
    r = client.post("/api/generate", json=brief(variations=3))
    post = r.json()["posts"][0]
    assert len(post["variants"]) == 3
    assert len(post["variations"]) == 2
    assert post["selected_variant"] == 0


def test_settings_reach_the_prompt(client, fake):
    client.post("/api/generate", json=brief(emojis=False, hashtags=False, cta=False))
    prompt = fake.chat.completions.calls[0]["messages"][1]["content"]
    assert "do not use any emojis" in prompt
    assert "do not include any hashtags" in prompt
    assert "no explicit call to action" in prompt


def test_hashtags_off_strips_hashtag_lines(client, fake):
    fake.chat.completions.handler = lambda kw: json.dumps(
        {"variants": [{"content": "Dinner, sorted.\n#MealPrep #Food", "hashtags": ["#MealPrep"], "cta": "Go", "image_idea": "x"}]}
    )
    post = client.post("/api/generate", json=brief(hashtags=False, cta=False)).json()["posts"][0]
    assert post["content"] == "Dinner, sorted."
    assert post["hashtags"] == [] and post["cta"] == ""


# ---------- validation ----------

def test_validation_errors_are_friendly(client):
    r = client.post("/api/generate", json=brief(topic=""))
    assert r.status_code == 422
    assert "what the post is about" in r.json()["error"]

    r = client.post("/api/generate", json=brief(platforms=[]))
    assert r.status_code == 422 and "at least one platform" in r.json()["error"]

    r = client.post("/api/generate", json=brief(platforms=["tiktok"]))
    assert r.status_code == 422 and "Unsupported platform" in r.json()["error"]

    r = client.post("/api/generate", json=brief(link="not a url"))
    assert r.status_code == 422 and "Link" in r.json()["error"]

    r = client.post("/api/generate", json=brief(variations=4))
    assert r.status_code == 422


# ---------- character limits ----------

def test_over_limit_post_is_retried_and_shortened(client, fake):
    long_text = "A" * 400
    calls = {"n": 0}

    def handler(kw):
        calls["n"] += 1
        text = long_text if calls["n"] == 1 else "Short and sweet. #MealPrep"
        return json.dumps({"variants": [{"content": text, "hashtags": [], "cta": "", "image_idea": "i"}]})

    fake.chat.completions.handler = handler
    post = client.post("/api/generate", json=brief()).json()["posts"][0]
    assert calls["n"] == 2
    assert "400 characters" in fake.chat.completions.calls[1]["messages"][-1]["content"]
    assert post["content"] == "Short and sweet. #MealPrep"
    assert post["over_limit"] is False


def test_still_over_limit_is_flagged(client, fake):
    fake.chat.completions.handler = lambda kw: json.dumps(
        {"variants": [{"content": "B" * 300, "hashtags": [], "cta": "", "image_idea": "i"}]}
    )
    post = client.post("/api/generate", json=brief()).json()["posts"][0]
    assert post["character_count"] == 300 and post["over_limit"] is True


# ---------- failures ----------

def test_missing_api_key(tmp_path):
    s = Settings(_env_file=None, openai_api_key="", database_url=f"sqlite:///{(tmp_path / 'db.db').as_posix()}",
                 images_dir=tmp_path / "img", serve_frontend=False)
    with TestClient(create_app(s)) as c:
        cfg = c.get("/api/config").json()
        assert cfg["ai_configured"] is False and cfg["image_configured"] is False
        r = c.post("/api/generate", json=brief())
        assert r.status_code == 503
        assert "OPENAI_API_KEY" in r.json()["error"]


def test_timeout_returns_504(client, fake):
    fake.chat.completions.handler = lambda kw: openai.APITimeoutError(request=REQ)
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 504 and "timed out" in r.json()["error"]


def test_auth_error_returns_503(client, fake):
    resp = httpx.Response(401, request=REQ)
    fake.chat.completions.handler = lambda kw: openai.AuthenticationError("bad key", response=resp, body=None)
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 503 and "API key" in r.json()["error"]


def test_no_credits_vs_rate_limit(client, fake):
    resp = httpx.Response(429, request=REQ)
    body = {"code": "credit_balance_exhausted", "type": "insufficient_quota", "message": "no credits"}
    fake.chat.completions.handler = lambda kw: openai.RateLimitError("no credits", response=resp, body=body)
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 402 and "no API credits" in r.json()["error"]

    fake.chat.completions.handler = lambda kw: openai.RateLimitError("slow down", response=resp, body={"code": "rate_limit_exceeded"})
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 429 and "rate limit" in r.json()["error"]


def test_invalid_json_from_model(client, fake):
    fake.chat.completions.handler = lambda kw: "not json at all"
    r = client.post("/api/generate", json=brief())
    assert r.status_code == 502 and "invalid response" in r.json()["error"]


def test_refusal_and_truncation(client, fake):
    fake.chat.completions.handler = lambda kw: completion("", refusal="I can't help with that")
    assert client.post("/api/generate", json=brief()).status_code == 422
    fake.chat.completions.handler = lambda kw: completion('{"variants": [', finish_reason="length")
    assert client.post("/api/generate", json=brief()).status_code == 502


def test_partial_failure_returns_successful_platforms(client, fake):
    from tests.conftest import default_handler

    def handler(kw):
        if "PLATFORM: LinkedIn" in kw["messages"][1]["content"]:
            return openai.APITimeoutError(request=REQ)
        return default_handler(kw)

    fake.chat.completions.handler = handler
    r = client.post("/api/generate", json=brief(platforms=["x", "linkedin"]))
    assert r.status_code == 201
    data = r.json()
    assert [p["platform_id"] for p in data["posts"]] == ["x"]
    assert data["errors"][0]["platform_id"] == "linkedin"

    # Retrying the failed platform creates its post
    fake.chat.completions.handler = default_handler
    r = client.post(f"/api/generations/{data['generation_id']}/platforms/linkedin/regenerate", json={})
    assert r.status_code == 200 and r.json()["platform_id"] == "linkedin"
    assert len(client.get(f"/api/history/{data['generation_id']}").json()["posts"]) == 2


def test_rate_limit(tmp_path, fake):
    s = Settings(_env_file=None, openai_api_key="k", database_url=f"sqlite:///{(tmp_path / 'db.db').as_posix()}",
                 images_dir=tmp_path / "img", serve_frontend=False, rate_limit_per_minute=2)
    with TestClient(create_app(s, openai_client=fake)) as c:
        assert c.post("/api/generate", json=brief()).status_code == 201
        assert c.post("/api/generate", json=brief()).status_code == 201
        r = c.post("/api/generate", json=brief())
        assert r.status_code == 429 and "Retry-After" in r.headers


# ---------- regenerate / apply ----------

def test_regenerate_only_changes_one_platform(client, fake):
    gen = client.post("/api/generate", json=brief(platforms=["x", "linkedin"])).json()
    gid = gen["generation_id"]
    before = {p["platform_id"]: p["content"] for p in gen["posts"]}

    fake.chat.completions.handler = lambda kw: json.dumps(
        {"variants": [{"content": "Brand new X take. #Fresh", "hashtags": [], "cta": "", "image_idea": "new"}]}
    )
    r = client.post(f"/api/generations/{gid}/platforms/x/regenerate",
                    json={"instruction": "Make it punchier", "base_content": before["x"]})
    assert r.status_code == 200
    assert r.json()["content"] == "Brand new X take. #Fresh"
    prompt = fake.chat.completions.calls[-1]["messages"][1]["content"]
    assert "Make it punchier" in prompt and before["x"] in prompt

    after = {p["platform_id"]: p["content"] for p in client.get(f"/api/history/{gid}").json()["posts"]}
    assert after["x"] == "Brand new X take. #Fresh"
    assert after["linkedin"] == before["linkedin"]


def test_regenerate_unknown(client):
    assert client.post("/api/generations/999/platforms/x/regenerate", json={}).status_code == 404
    gid = client.post("/api/generate", json=brief()).json()["generation_id"]
    assert client.post(f"/api/generations/{gid}/platforms/facebook/regenerate", json={}).status_code == 404


def test_apply_edit_persists(client):
    gen = client.post("/api/generate", json=brief(variations=2)).json()
    post = gen["posts"][0]
    r = client.patch(f"/api/posts/{post['id']}", json={"variant_index": 1, "content": "My edited version #Edited"})
    assert r.status_code == 200
    out = r.json()
    assert out["selected_variant"] == 1
    assert out["content"] == "My edited version #Edited"
    assert out["hashtags"] == ["#Edited"]
    assert out["character_count"] == len("My edited version #Edited")
    stored = client.get(f"/api/history/{gen['generation_id']}").json()["posts"][0]
    assert stored["content"] == "My edited version #Edited"

    assert client.patch(f"/api/posts/{post['id']}", json={"variant_index": 2, "content": "x"}).status_code == 422
    assert client.patch(f"/api/posts/{post['id']}", json={"variant_index": 0, "content": ""}).status_code == 422
    assert client.patch("/api/posts/9999", json={"content": "x"}).status_code == 404


# ---------- history & saved ----------

def test_history_list_get_delete(client):
    g1 = client.post("/api/generate", json=brief(topic="First topic")).json()
    g2 = client.post("/api/generate", json=brief(topic="Second topic", platforms=["x", "facebook"])).json()
    items = client.get("/api/history").json()
    assert [i["topic"] for i in items] == ["Second topic", "First topic"]
    assert items[0]["platforms"] == ["x", "facebook"] and items[0]["post_count"] == 2

    full = client.get(f"/api/history/{g2['generation_id']}").json()
    assert full["brief"]["topic"] == "Second topic" and len(full["posts"]) == 2

    assert client.delete(f"/api/history/{g1['generation_id']}").status_code == 204
    assert client.get(f"/api/history/{g1['generation_id']}").status_code == 404
    assert len(client.get("/api/history").json()) == 1
    assert client.delete(f"/api/history/{g1['generation_id']}").status_code == 404


def test_save_list_delete_saved(client):
    post = client.post("/api/generate", json=brief()).json()["posts"][0]
    r = client.post("/api/saved", json={"post_id": post["id"], "variant_index": 0, "content": "Edited before save #Saved"})
    assert r.status_code == 201
    saved = r.json()
    assert saved["content"] == "Edited before save #Saved"
    assert saved["platform"] == "X" and saved["hashtags"] == ["#Saved"]
    assert saved["topic"].startswith("We launched QuickPlate")

    assert [s["id"] for s in client.get("/api/saved").json()] == [saved["id"]]
    assert client.delete(f"/api/saved/{saved['id']}").status_code == 204
    assert client.get("/api/saved").json() == []
    assert client.post("/api/saved", json={"post_id": 999, "content": "x"}).status_code == 404


# ---------- images ----------

def test_image_generation_flow(client, fake, settings):
    post = client.post("/api/generate", json=brief(platforms=["instagram"])).json()["posts"][0]
    assert post["image_url"] is None  # never generated automatically

    r = client.post(f"/api/posts/{post['id']}/image", json={"variant_index": 0})
    assert r.status_code == 200, r.text
    url = r.json()["image_url"]
    assert url.startswith("/api/images/") and r.json()["post"]["image_url"] == url
    assert "kitchen scene" in fake.images.calls[0]["prompt"]
    assert fake.images.calls[0]["model"] == settings.openai_image_model

    img = client.get(url)
    assert img.status_code == 200 and img.content == png_bytes()
    dl = client.get(url + "?download=1")
    assert "attachment" in dl.headers["content-disposition"]

    # Regenerating replaces the file and removes the old one
    url2 = client.post(f"/api/posts/{post['id']}/image", json={}).json()["image_url"]
    assert url2 != url
    assert client.get(url).status_code == 404
    assert client.get(url2).status_code == 200


def test_image_errors(client, fake, tmp_path):
    post = client.post("/api/generate", json=brief()).json()["posts"][0]
    fake.images.error = openai.APITimeoutError(request=REQ)
    r = client.post(f"/api/posts/{post['id']}/image", json={})
    assert r.status_code == 504
    assert client.get("/api/images/../../etc.png").status_code == 404
    assert client.get("/api/images/" + "0" * 32 + ".png").status_code == 404


def test_image_not_configured(tmp_path):
    s = Settings(_env_file=None, openai_api_key=None, database_url=f"sqlite:///{(tmp_path / 'db.db').as_posix()}",
                 images_dir=tmp_path / "img", serve_frontend=False)
    with TestClient(create_app(s)) as c:
        r = c.post("/api/posts/1/image", json={})
        assert r.status_code == 503 and "requires an OpenAI API connection" in r.json()["error"]


# ---------- hashtag repair ----------

def _one(content, tags):
    return lambda kw: json.dumps({"variants": [{"content": content, "hashtags": tags, "cta": "", "image_idea": "i"}]})


def test_missing_hashtags_are_added_to_text(client, fake):
    fake.chat.completions.handler = _one("Dinner, sorted.\n\nTry it today.", ["#MealPrep", "BusyParents", "#mealprep", "#"])
    post = client.post("/api/generate", json=brief(platforms=["instagram"])).json()["posts"][0]
    assert post["content"] == "Dinner, sorted.\n\nTry it today.\n\n#MealPrep #BusyParents"
    assert post["hashtags"] == ["#MealPrep", "#BusyParents"]


def test_x_hashtag_repair_respects_limit(client, fake):
    fake.chat.completions.handler = _one("Short post.", ["#One", "#Two", "#Three"])
    assert client.post("/api/generate", json=brief()).json()["posts"][0]["content"] == "Short post. #One #Two"

    long_text = "L" * 275
    fake.chat.completions.handler = _one(long_text, ["#TooLongToFit"])
    assert client.post("/api/generate", json=brief()).json()["posts"][0]["content"] == long_text


def test_hashtags_in_text_are_left_alone(client, fake):
    fake.chat.completions.handler = _one("Already tagged #Food", ["#Other"])
    post = client.post("/api/generate", json=brief(platforms=["linkedin"])).json()["posts"][0]
    assert post["content"] == "Already tagged #Food"


# ---------- verified connection status ----------

def test_status_openai_connected_and_cached(client, fake):
    assert client.get("/api/status").json()["state"] == "connected"
    client.get("/api/status")
    assert fake.models.calls == ["gpt-5.4-mini"]  # second call served from cache


def test_status_openai_bad_key(client, fake):
    fake.models.error = openai.AuthenticationError("bad", response=httpx.Response(401, request=REQ), body=None)
    st = client.get("/api/status").json()
    assert st["state"] == "auth_error" and "OPENAI_API_KEY" in st["message"]


def test_status_not_configured(tmp_path):
    s = Settings(_env_file=None, openai_api_key=None, database_url=f"sqlite:///{(tmp_path / 'db.db').as_posix()}",
                 images_dir=tmp_path / "img", serve_frontend=False)
    with TestClient(create_app(s)) as c:
        st = c.get("/api/status").json()
        assert st["state"] == "not_configured" and st["connected"] is False


# ---------- free mode: copyable image prompt instead of paid image generation ----------

def test_posts_include_ready_to_paste_image_prompt(client):
    post = client.post("/api/generate", json=brief(platforms=["instagram"], variations=2)).json()["posts"][0]
    assert post["image_prompt"].startswith("Generate an image: A cozy kitchen scene for Instagram")
    assert "QuickPlate" in post["image_prompt"]  # brand is included
    assert "square composition" in post["image_prompt"]
    assert all(v["image_prompt"].startswith("Generate an image:") for v in post["variants"])


def test_free_mode_turns_off_paid_images(tmp_path, fake):
    s = Settings(_env_file=None, openai_api_key="k", image_generation_enabled=False,
                 database_url=f"sqlite:///{(tmp_path / 'db.db').as_posix()}", images_dir=tmp_path / "img",
                 serve_frontend=False)
    with TestClient(create_app(s, openai_client=fake)) as c:
        cfg = c.get("/api/config").json()
        assert cfg["ai_configured"] is True and cfg["image_configured"] is False
        assert cfg["image_disabled_reason"] == "turned_off"
        post = c.post("/api/generate", json=brief()).json()["posts"][0]
        assert post["image_prompt"]  # the free route still works
        r = c.post(f"/api/posts/{post['id']}/image", json={})
        assert r.status_code == 503 and "turned off" in r.json()["error"]
        assert fake.images.calls == []  # nothing paid was called
