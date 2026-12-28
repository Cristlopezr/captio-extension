# Captio

A hybrid TypeScript + Python monorepo for a YouTube browser extension that generates, stores, and overlays Spanish-translated subtitles.

---

## Current Status vs. Project Vision

### Current Status (MVP)
The repository is organized as a monorepo (`apps/extension` and `apps/backend`) and currently contains the working browser extension prototype:
- **Chrome Manifest V3** extension built with **React + TypeScript + Vite** under `apps/extension/`.
- Injects into YouTube `/watch` pages ([apps/extension/src/content.tsx](apps/extension/src/content.tsx)) and mounts a control button next to the video actions bar.
- Renders overlaid subtitles inside the YouTube player (`.html5-video-player`) via a React portal ([apps/extension/src/App.tsx](apps/extension/src/App.tsx)).
- Subtitle data is currently hardcoded in `apps/extension/src/App.tsx` as sample cues (manually generated from audio downloaded with `yt-dlp` and processed with an LLM).
- `apps/backend/` has a working Dockerized **FastAPI** scaffold (`GET /health`) managed with `uv`, pre-configured with `faster-whisper`, `yt-dlp`, `boto3`, and NVIDIA GPU passthrough via `docker-compose.yml`.

### Vision (Full Application)
Connect the extension to a **Python backend** backed by **AWS DynamoDB + S3** to automate the entire pipeline end to end: audio extraction, speech transcription (**faster-whisper**), Spanish translation via a pluggable **LLM**, and shared storage reusable across users.

---

## Target Application Flow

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
  └──► status: "completed"   ──► Fetches JSON from S3 and shows "Subtitles: ON / OFF"
```

### Asynchronous Backend Pipeline
When a user clicks **"Generate Subtitles"**:

1. **Idempotency check:** The backend queries **DynamoDB** by `(video_id, language)` again to prevent duplicate processing.
2. **Job record creation:** If no record exists, it inserts a DynamoDB item with `status: "processing"`.
3. **Audio download (`yt-dlp`):** Downloads the best audio track from YouTube using `yt_dlp` (`format: "bestaudio/best"`).
4. **Transcription (`faster-whisper`):** Runs locally on an NVIDIA GPU during development to transcribe the audio into timestamped segments (`start`, `end`, `text`).
5. **Translation (`LLM`):** Sends the transcript to an LLM (behind a decoupled provider interface so free or low-cost models can be swapped in easily) to translate into natural Spanish while preserving timestamps.
6. **Storage & completion:** Uploads the final subtitle JSON to **AWS S3** and updates the **DynamoDB** item to `status: "completed"` (along with the S3 object reference).

---

## Architecture & Tech Stack

### Extension (`apps/extension` — Current)
- **React 19** + **TypeScript** + **Vite 8** (managed with `pnpm`)
- **Chrome Extension Manifest V3** (`apps/extension/public/manifest.json`)

### Backend & Processing (`apps/backend` — In Progress)
- **Python** (FastAPI HTTP API + background worker, managed with `uv`)
- **yt-dlp** for downloading YouTube audio
- **faster-whisper** (running locally on NVIDIA GPU during development)
- **Pluggable LLM provider** for Spanish translation (TBD, prioritizing free or minimal-cost models)

### AWS Infrastructure
- **DynamoDB:** Stores only job metadata and status (avoids high RCU/WCU usage from large payloads and the 400 KB item size limit).
  - **Partition Key:** `video_id` (String)
  - **Sort Key:** `language` (String, defaulting to `"es"` — ready for multi-language support later)
  - **Core attributes:** `status` (`processing` | `completed` | `failed`), `s3_key`, `created_at`, `updated_at`
- **S3:** Stores the final subtitle JSON files (e.g. `subtitles/{video_id}/{language}.json`).

### Initial Design Decisions
- **English-first codebase and docs:** All code, identifiers, UI strings, and documentation are written in English; generated subtitles default to Spanish (`es`).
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

---

## Monorepo Structure

Captio uses a simple folder-based hybrid monorepo keeping the TypeScript extension and the Python backend side by side so API contracts and the subtitle JSON schema stay in sync:

```text
captio/
├── apps/
│   ├── extension/                 # Browser extension (React + TypeScript + Vite + pnpm)
│   │   ├── public/
│   │   │   └── manifest.json      # Chrome Extension Manifest V3 config
│   │   ├── src/
│   │   │   ├── content.tsx        # Content script mounting React on YouTube (/watch)
│   │   │   ├── App.tsx            # Control button and subtitle overlay (MVP)
│   │   │   └── main.tsx           # Standard Vite entry point
│   │   ├── vite.config.ts         # Build setup outputting content.js
│   │   └── package.json
│   └── backend/                   # Python FastAPI service & async subtitle pipeline (in progress)
│       ├── Dockerfile             # Python 3.11 + uv + CUDA 12 runtime libs (cuBLAS, cuDNN 9)
│       ├── main.py                # FastAPI entrypoint (GET /health)
│       ├── pyproject.toml         # Python dependencies
│       └── uv.lock                # Locked dependency versions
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

This outputs the extension bundle to `apps/extension/dist/` (`content.js` and `manifest.json`).

### Load in Chrome / Edge / Brave
1. Open `chrome://extensions/`
2. Enable **Developer mode**
3. Click **Load unpacked** and select the `apps/extension/dist/` directory
4. Open any YouTube video to test the extension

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
Copy `.env.example` to `.env` at the repository root and update the values if needed.

### Run the Backend
From the repository root:
```bash
docker compose up --build
```

The API runs on `http://localhost:8000` (health check: `GET /health`).

### Add Python Dependencies
From the repository root (PowerShell):
```powershell
docker run --rm -v "${PWD}\apps\backend:/app" -w /app ghcr.io/astral-sh/uv:python3.11-bookworm-slim uv add --no-sync <package>
```

---

## Roadmap

- [x] Extension MVP on YouTube with subtitle overlay
- [x] Audio extraction proof of concept with `yt-dlp`
- [x] Scaffold Dockerized FastAPI backend with `uv` and NVIDIA GPU support
- [ ] Implement background job execution in the backend
- [ ] Integrate AWS DynamoDB (`video_id` + `language` + `status`) and S3
- [ ] Integrate local `yt-dlp` + `faster-whisper` (NVIDIA GPU) pipeline
- [ ] Implement decoupled LLM translation layer preserving JSON schema and timestamps
- [ ] Connect extension to backend (generate, generating, ON/OFF, and error/retry states)
- [ ] Future improvements: status polling, multi-language support, cloud GPU deployment
