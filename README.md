# PostCraft AI

Write one brief and get posts for X, Instagram, LinkedIn and Facebook, each written for that platform: X stays under 280 characters, LinkedIn gets short paragraphs and a question at the end, Instagram gets a hashtag block and "link in bio", and so on.

It runs on Gemini's free tier by default, so you can use it without paying anything. OpenAI works too if you have credits.

![Generated posts for all four platforms](docs/screenshots/generated-posts.png)

## Screenshots

| Writing the brief | One post card |
|---|---|
| ![Brief form with platform selection](docs/screenshots/brief.png) | ![Instagram card with hashtags, image concept and actions](docs/screenshots/post-card.png) |

| History | Mobile |
|---|---|
| ![History drawer with past generations](docs/screenshots/history.png) | ![Mobile layout](docs/screenshots/mobile.png) |

## Features

- Brief with topic, brand, audience, tone, goal, keywords and an optional link
- Toggles for emojis, hashtags and call to action, plus 1–3 versions per platform
- Platforms are generated in parallel, and each post is checked against the platform's character limit (the model gets one retry if it goes over)
- Editable cards with a live character counter, hashtags and an image concept
- Copy, Regenerate (only that platform changes), Apply edits, Save, and quick rewrites (shorter, punchier, more formal, more casual, or your own instruction)
- **Copy image prompt**: a ready-made prompt you can paste into a free image tool such as the Gemini app, Microsoft Designer or Canva
- Optional in-app image generation if you have billing set up (off by default)
- History stored in SQLite: reopen or delete past generations, and copy, open or delete saved posts
- The header badge only says "connected" after the backend has actually reached the AI provider

## Tech stack

- **Backend:** Python, FastAPI, Pydantic, SQLAlchemy + SQLite
- **AI:** Google Gen AI SDK (Gemini) or the OpenAI SDK, selected with one setting
- **Frontend:** plain HTML, CSS and JavaScript, no build step
- **Tests:** pytest with fake AI clients (no key or network needed)

## Project structure

```
backend/
  app/
    main.py              app setup, CORS, logging, error handlers
    routes/              generate, history, images, status
    services/
      providers.py       the only code that talks to Gemini / OpenAI
      ai_service.py      parsing, validation, character-limit retry
      prompt_service.py  prompts and per-platform rules
      image_service.py   optional image generation and storage
      errors.py          maps provider errors to readable messages
    models/              Pydantic schemas and database models
    core/                settings, platform specs, rate limiting
  tests/
frontend/
  index.html, styles.css, app.js
```

## Setup

You need Python 3.10+ and a Gemini API key, which is free from [Google AI Studio](https://aistudio.google.com/apikey).

```bash
cd backend
python -m venv .venv
```

Activate the environment (Windows):

```bash
.venv\Scripts\activate
```

or on macOS / Linux:

```bash
source .venv/bin/activate
```

Then install the dependencies:

```bash
pip install -r requirements.txt
```

Copy `backend/.env.example` to `backend/.env` and set `GEMINI_API_KEY`. Don't commit `.env`; it's already in `.gitignore`.

### Configuration

| Variable | Default | Notes |
|---|---|---|
| `AI_PROVIDER` | `openai` | `gemini` or `openai` (`.env.example` uses `gemini`) |
| `GEMINI_API_KEY` | | Needed when the provider is `gemini` |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Main text model |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.8-flash` | Tried if the main model is overloaded, slow, retired or out of quota |
| `GEMINI_FALLBACK_AFTER_SECONDS` | `20` | How long to wait before moving to the fallback |
| `GEMINI_IMAGE_MODEL` | `gemini-3.1-flash-image` | Only used when image generation is on |
| `OPENAI_API_KEY` | | Needed when the provider is `openai` |
| `OPENAI_MODEL` / `OPENAI_IMAGE_MODEL` | `gpt-5.4-mini` / `gpt-image-2` | |
| `IMAGE_GENERATION_ENABLED` | `true` | Set to `false` (as in `.env.example`) to stay free and use Copy image prompt instead |
| `DATABASE_URL` | SQLite in `backend/data/` | Any SQLAlchemy URL |
| `AI_TIMEOUT_SECONDS` | `60` | |
| `CORS_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | |
| `RATE_LIMIT_PER_MINUTE` / `IMAGE_RATE_LIMIT_PER_MINUTE` | `20` / `5` | Per IP |

### Running it for free

Use `AI_PROVIDER=gemini` with a free key and `IMAGE_GENERATION_ENABLED=false`. Nothing is charged as long as billing isn't enabled in Google AI Studio; if you hit a free-tier limit, the app tells you to wait. Google may use free-tier prompts to improve its products, so don't put anything confidential in a brief.

## Running

```bash
cd backend
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000. FastAPI serves the frontend too, and the API docs are at http://localhost:8000/docs.

To serve the frontend separately, set `window.POSTCRAFT_API_BASE` in `frontend/index.html` (there's a commented example) and add that origin to `CORS_ORIGINS`.

## Tests

```bash
cd backend
pytest
```

The tests run against fake Gemini and OpenAI clients. They cover generation, validation, the character-limit retry, regenerate/apply/save, history, images, model fallback, and the error cases (missing or bad key, timeouts, quota, blocked or cut-off responses).

`tests/stub_openai_server.py` is a small fake OpenAI server I use for clicking through the UI without a key. The app only uses it if you point `OPENAI_BASE_URL` at it.

## API

Errors come back as `{"error": "message"}`. Validation errors (422) also include a `fields` list.

| Endpoint | What it does |
|---|---|
| `GET /api/health` | Liveness check |
| `GET /api/config` | Platforms, limits, tones, goals, active provider |
| `GET /api/status` | Contacts the provider and reports `connected`, `not_configured`, `auth_error`, `model_error`, `unavailable`, `quota` or `error`. Add `?refresh=1` to skip the cache. |
| `POST /api/generate` | Generate posts for the selected platforms |
| `POST /api/generations/{id}/platforms/{platform}/regenerate` | Regenerate one platform. Optional `instruction` and `base_content` |
| `PATCH /api/posts/{id}` | Save edits to a post (`variant_index`, `content`) |
| `POST /api/posts/{id}/image` | Generate an image (only when image generation is on) |
| `GET /api/images/{file}` | Get a generated image; `?download=1` to download |
| `GET /api/history` / `GET /api/history/{id}` / `DELETE /api/history/{id}` | Past generations |
| `GET /api/saved` / `POST /api/saved` / `DELETE /api/saved/{id}` | Saved posts |

Example request:

```json
{
  "topic": "We launched QuickPlate, a 10-minute meal-prep app for busy parents",
  "brand": "QuickPlate",
  "audience": "working parents",
  "tone": "Friendly",
  "goal": "Engagement",
  "keywords": "meal prep, healthy eating",
  "link": "https://quickplate.example",
  "platforms": ["x", "instagram", "linkedin", "facebook"],
  "emojis": true,
  "hashtags": true,
  "cta": true,
  "variations": 1
}
```

Each post in the response includes `content`, `character_count`, `char_limit`, `over_limit`, `hashtags`, `cta`, `image_idea`, `image_prompt`, and the list of versions. If some platforms fail, the rest are still returned and the failures are listed in `errors`.

## Known limitations

- Character counts are plain character counts. X counts links and some emoji differently, so double-check posts that are right at the limit.
- Rate limiting is in memory, so it's per process.
- The free Gemini tier has per-minute and daily limits.
