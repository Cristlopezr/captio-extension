# Captio

A YouTube browser extension that generates, stores, and overlays AI-translated Spanish subtitles.

---

## Why Captio?

YouTube's automatic captions aren't always available right away, and its auto-translated subtitles often miss context or misinterpret natural dialogue. Captio generates subtitles directly from the video's audio using `faster-whisper` transcription and AI-powered contextual translation, rendering them cleanly inside YouTube's player.

---

## Overview

Captio consists of two parts in a single repository:
- **Browser Extension (`apps/extension`):** Chrome & Firefox Manifest V3 extension that adds a subtitle toggle to YouTube's watch page and renders synchronized Spanish subtitles directly over the video player.
- **Backend (`apps/backend`):** Dockerized FastAPI service backed by **AWS DynamoDB** and **AWS S3** that downloads YouTube audio, transcribes it on GPU with `faster-whisper`, translates it via a swappable LLM provider, and serves the resulting subtitles.

---

## Application Flow

```text
User opens a YouTube video
  │
  ▼
Extension queries backend for (video_id, language="es")
  │
  ├──► Not found in DynamoDB ──► Shows "Generate Subtitles" button
  │                                   │
  │                                   ▼ (user clicks)
  │                              POST to backend (runs asynchronously in background;
  │                              user can close YouTube safely)
  │
  ├──► status: "processing"  ──► Shows "Generating subtitles..."
  │
  └──► status: "completed"   ──► Returns embedded cues from S3, shows "Subtitles: ON / OFF"
                                 (persisted), and renders the player overlay
```

### Asynchronous Backend Pipeline
When a user clicks **"Generate Subtitles"**:

1. **Idempotency check & job record creation:** The backend checks **DynamoDB** for `PK = "VIDEO#{video_id}"`, `SK = "SUBTITLE#{language}"`. If no record exists it creates one with `status: "processing"`; if it was `failed` it resets it to `processing`; if it is already `processing` or `completed` it returns it untouched (`200 OK`).
2. **Transcript cache lookup:** At the start of the background job, the worker queries DynamoDB for `PK = "VIDEO#{video_id}"`, `SK = "TRANSCRIPT"`. If present, it downloads `transcripts/{video_id}.json` from **AWS S3** and skips directly to translation (falling back to fresh transcription with a warning if the S3 object is missing or corrupt).
3. **Audio download (`yt-dlp`) & transcription (`faster-whisper`):** On a transcript cache miss, downloads the best audio track from YouTube (`format: "bestaudio/best"`), transcribes locally on an NVIDIA GPU into timestamped segments (`start`, `end`, `text`), uploads `{language, language_probability, duration, segments}` to S3 (`transcripts/{video_id}.json`), and persists the `TRANSCRIPT` item in DynamoDB.
4. **Translation (`LLM`):** Sends the transcript to an LLM (behind a decoupled provider interface so free or low-cost models can be swapped in easily) to translate into natural Spanish while preserving timestamps (skipped if Whisper already detected the target language with `p >= 0.85`).
5. **Storage & completion:** Uploads the final subtitle JSON to **AWS S3** (`subtitles/{video_id}/{language}.json`) and updates the **DynamoDB** `SUBTITLE#{language}` item to `status: "completed"` (along with its `s3_key`).

---

## Architecture & Tech Stack

### Extension (`apps/extension`)
- **React 19** + **TypeScript** + **Vite 8** (managed with `pnpm`)
- **Chrome & Firefox Extension Manifest V3** (`apps/extension/public/manifest.json`)

### Backend & Processing (`apps/backend`)
- **Python** (FastAPI HTTP API + background worker, managed with `uv`)
- **yt-dlp** (`yt-dlp[default]` + Deno) for downloading YouTube audio
- **faster-whisper** (running locally on NVIDIA GPU during development)
- **Decoupled LLM translator** (`SubtitleTranslator` Protocol + OpenAI-compatible client, defaulting to Gemini `gemini-3.5-flash-lite`)

### AWS Infrastructure
- **DynamoDB:** Single-table design storing only job and transcript metadata (avoids high RCU/WCU usage from large payloads and the 400 KB item size limit).
  - **Partition Key:** `PK` (String, e.g. `VIDEO#{video_id}`)
  - **Sort Key:** `SK` (String):
    - `SUBTITLE#{language}` (`entity_type: "SUBTITLE"`, `video_id`, `language`, `status`: `processing` | `completed` | `failed`, `s3_key`, `created_at`, `updated_at`)
    - `TRANSCRIPT` (`entity_type: "TRANSCRIPT"`, `video_id`, `detected_language`, `s3_key`, `whisper_model`, `created_at`, `updated_at`)
- **S3:** Stores cached Whisper transcript JSONs (`transcripts/{video_id}.json`) and final translated subtitle JSONs (`subtitles/{video_id}/{language}.json`).

### Design Decisions
- **English-first codebase and docs, Spanish UI:** All code, identifiers, and documentation are written in English; extension UI labels and generated subtitles default to Spanish (`es`).
- **No authentication in v1:** Generated subtitles act as a shared cache keyed by `(video_id, language)`.
- **Near-zero development cost:** Local NVIDIA GPU execution for faster-whisper, free/low-cost LLM provider, and lightweight DynamoDB + S3 usage.
- **No automatic polling initially:** While a video is in `processing`, the extension displays a generating state; automatic status polling is deferred to a later iteration.

---

## Subtitle JSON Format

The file stored in S3 and consumed by the extension is a JSON array of cues:

```json
[
  {
    "start": 17.6,
    "end": 18.8,
    "text": "Oiga, ¿por qué así...?"
  },
  {
    "start": 18.9,
    "end": 20.1,
    "text": "¡Ay, este es mi lugar!"
  }
]
```

### Key Format Rules
- `start` / `end`: timestamps in seconds (`number`).
- `text`: translated subtitle line (Spanish).

### Transcript JSON Format (`transcripts/{video_id}.json`)

Cached `faster-whisper` output stored in S3 for reuse across retries and future target languages:

```json
{
  "language": "en",
  "language_probability": 0.99,
  "duration": 184.5,
  "segments": [
    {
      "start": 0.0,
      "end": 3.4,
      "text": "Hello everyone, welcome back."
    }
  ]
}
```

---

## Monorepo Structure

Captio uses a simple folder-based hybrid monorepo keeping the TypeScript extension and the Python backend side by side so API contracts and the subtitle JSON schema stay in sync:

```text
captio/
├── apps/
│   ├── extension/                 # Browser extension (React + TypeScript + Vite + pnpm)
│   │   ├── public/
│   │   │   └── manifest.json      # Chrome + Firefox Manifest V3 config
│   │   └── src/
│   │       ├── components/
│   │       │   └── SubtitleOverlay.tsx  # Synced YouTube player subtitle overlay (React Portal)
│   │       ├── types/
│   │       │   └── subtitles.ts   # Shared TypeScript types for API/messaging contract
│   │       ├── background.ts      # MV3 background script handling backend HTTP requests
│   │       ├── content.tsx        # Content script mounting React on YouTube (/watch)
│   │       └── App.tsx            # Control button, state machine & overlay integration
│   └── backend/                   # Python FastAPI service & async subtitle pipeline
│       ├── Dockerfile             # Python 3.11 + uv + Deno + CUDA 12 runtime libs (cuBLAS, cuDNN 9)
│       ├── audio.py               # YouTube audio downloader via yt-dlp
│       ├── config.py              # pydantic-settings configuration (DynamoDB, S3, CORS, LLM, Whisper)
│       ├── dynamodb.py            # AWS DynamoDB single-table repository (SUBTITLE & TRANSCRIPT items)
│       ├── pipeline.py            # Single-worker FIFO executor orchestrating the full subtitle pipeline
│       ├── schemas.py             # Pydantic request/response models (including SubtitleCueSchema)
│       ├── storage.py             # AWS S3 uploader & downloader for transcripts and subtitle cues
│       ├── transcriber.py         # Lazy-loaded faster-whisper GPU singleton & transcription
│       ├── translator.py          # SubtitleTranslator Protocol & OpenAI-compatible chunked translator
│       └── main.py                # FastAPI entrypoint (GET /health, GET/POST /subtitles, lifespan)
├── specs/                         # Feature specifications
├── .env.example                   # Environment variable template
├── docker-compose.yml             # Backend container with hot reload, HF cache, and NVIDIA GPU
└── README.md
```

---

## Local Development (Extension)

### Prerequisites
- Node.js and `pnpm`

### Build the Extension
```bash
cd apps/extension
pnpm install
pnpm build
```

This outputs the extension bundle to `apps/extension/dist/` (`content.js`, `background.js`, and `manifest.json`).

### Load in Chrome / Edge / Brave
1. Open `chrome://extensions/`
2. Enable **Developer mode**
3. Click **Load unpacked** and select the `apps/extension/dist/` directory
4. Open any YouTube video to test the extension

### Load in Firefox
1. Open `about:debugging#/runtime/this-firefox`
2. Click **Load Temporary Add-on...** and select `apps/extension/dist/manifest.json`
3. Open any YouTube video to test the extension

---

## Local Development (Backend)

### Prerequisites
- Docker (no local Python or `uv` installation required)
- NVIDIA GPU with Docker GPU support enabled (Docker Desktop + WSL2 on Windows, or NVIDIA Container Toolkit on Linux)
- AWS CLI v2 (for local AWS authentication)

### AWS Authentication
Sign in to AWS locally before starting the backend:
```bash
aws login --profile captio
```

Temporary sessions expire after ~12 hours; re-run `aws login --profile captio` to refresh them. To use a different profile name or region, set `AWS_PROFILE` / `AWS_DEFAULT_REGION` in a local `.env` file.

### Environment Variables
Copy `.env.example` to `.env` at the repository root and set the required values (`DYNAMODB_TABLE_NAME`, `CORS_ORIGIN_REGEX`, `S3_BUCKET_NAME`, `LLM_API_KEY`). Optional LLM and `faster-whisper` overrides are also documented in `.env.example`.

### Run the Backend
From the repository root:
```bash
docker compose up --build
```

Docker automatically installs all locked Python dependencies from `uv.lock` during the build. The API runs on `http://localhost:8000` (`GET /health`, `GET /subtitles/{video_id}?language=es`, `POST /subtitles`, interactive docs at `/docs`).

### Add New Python Dependencies (Development Only)
Only needed when adding a new package to `pyproject.toml` / `uv.lock` (from the repository root in PowerShell):
```powershell
docker run --rm -v "${PWD}\apps\backend:/app" -w /app ghcr.io/astral-sh/uv:python3.11-bookworm-slim uv add --no-sync <package>
```

---

## Roadmap

- [x] Extension MVP on YouTube with subtitle overlay
- [x] Audio extraction proof of concept with `yt-dlp`
- [x] Scaffold Dockerized FastAPI backend with `uv` and NVIDIA GPU support
- [x] Integrate AWS DynamoDB single-table (`PK` / `SK`) metadata repository for subtitles and transcripts
- [x] Connect extension to backend (generate, generating, ON/OFF, and error/retry states)
- [x] Implement background job execution in the backend
- [x] Integrate local `yt-dlp` + `faster-whisper` (NVIDIA GPU) pipeline
- [x] Cache `faster-whisper` transcripts in S3 (`transcripts/{video_id}.json`) and DynamoDB (`SK = "TRANSCRIPT"`) for retry reuse
- [x] Implement decoupled LLM translation layer preserving JSON schema and timestamps
- [x] Upload final subtitle JSON to AWS S3 and mark DynamoDB records as `completed`
- [x] Serve subtitle JSON from S3 and render fetched subtitle cues in the YouTube player
- [ ] Future improvements: shorter Whisper segment splitting, status polling, multi-language support, cloud GPU deployment
