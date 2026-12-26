# SubSync

A hybrid TypeScript + Python monorepo for a YouTube browser extension that generates, stores, and overlays Spanish-translated subtitles with **speaker diarization** (distinct colors per speaker) and **simultaneous speech support**.

---

## Current Status vs. Project Vision

### Current Status (MVP)
The repository is organized as a monorepo (`apps/extension` and `apps/backend`) and currently contains the working browser extension prototype:
- **Chrome Manifest V3** extension built with **React + TypeScript + Vite** under `apps/extension/`.
- Injects into YouTube `/watch` pages ([apps/extension/src/content.tsx](apps/extension/src/content.tsx)) and mounts a control button next to the video actions bar.
- Renders overlaid subtitles inside the YouTube player (`.html5-video-player`) via a React portal ([apps/extension/src/App.tsx](apps/extension/src/App.tsx)), supporting:
  - Distinct text colors per speaker (`speaker`).
  - Automatic vertical stacking when two or more people speak at the same time.
- Subtitle data is currently hardcoded in `apps/extension/src/App.tsx` as sample cues (manually generated from audio downloaded with `yt-dlp` and processed with an LLM).
- `apps/backend/` is initialized as the home for the upcoming Python API and processing worker.

### Vision (Full Application)
Connect the extension to a **Python backend** backed by **AWS DynamoDB + S3** to automate the entire pipeline end to end: audio extraction, speech transcription and speaker diarization (**WhisperX**), Spanish translation via a pluggable **LLM**, and shared storage reusable across users.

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
4. **Transcription & speaker diarization (`WhisperX`):** Runs locally on an NVIDIA GPU during development to generate accurate timestamps and label who spoke what and when (`speaker`).
5. **Translation (`LLM`):** Sends the diarized transcript to an LLM (behind a decoupled provider interface so free or low-cost models can be swapped in easily) to translate into natural Spanish while preserving timestamps, speaker IDs, and overlapping speech.
6. **Storage & completion:** Uploads the final subtitle JSON to **AWS S3** and updates the **DynamoDB** item to `status: "completed"` (along with the S3 object reference).

---

## Architecture & Tech Stack

### Extension (`apps/extension` — Current)
- **React 19** + **TypeScript** + **Vite 8** (managed with `pnpm`)
- **Chrome Extension Manifest V3** (`apps/extension/public/manifest.json`)

### Backend & Processing (`apps/backend` — Planned)
- **Python** (HTTP API + background worker, managed separately from Node/pnpm)
- **yt-dlp** for downloading YouTube audio
- **WhisperX** (running locally on NVIDIA GPU during development; speaker diarization via `pyannote`)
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
- **Near-zero development cost:** Local NVIDIA GPU execution for WhisperX, free/low-cost LLM provider, and lightweight DynamoDB + S3 usage.
- **No automatic polling initially:** While a video is in `processing`, the extension displays a generating state; automatic status polling is deferred to a later iteration.

---

## Subtitle JSON Format

The file stored in S3 and consumed by the extension is a JSON array of cues:

```json
[
  {
    "start": 17.6,
    "end": 18.8,
    "speaker": 2,
    "text": "Oiga, ¿por qué así...?"
  },
  {
    "start": 18.2,
    "end": 20.1,
    "speaker": 3,
    "text": "¡Ay, este es mi lugar!"
  }
]
```

### Key Format Rules
- `start` / `end`: timestamps in seconds (`number`).
- `speaker`: numeric speaker identifier (`1`, `2`, `3`, ...), mapped to a distinct color in the player overlay.
- `text`: translated subtitle line (Spanish).
- **Simultaneous speech:** Two or more cues may have overlapping `[start, end]` intervals. The extension renders all cues active at `video.currentTime` **stacked vertically** (one above the other, never overlapping visually), colored by speaker.

---

## Monorepo Structure

SubSync uses a simple folder-based hybrid monorepo keeping the TypeScript extension and the Python backend side by side so API contracts and the subtitle JSON schema stay in sync:

```text
subsync/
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
│   └── backend/                   # Python API & async subtitle pipeline (planned)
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

## Roadmap

- [x] Extension MVP on YouTube with subtitle overlay, speaker colors, and simultaneous speech stacking
- [x] Audio extraction proof of concept with `yt-dlp`
- [ ] Scaffold Python backend (API + background job execution)
- [ ] Integrate AWS DynamoDB (`video_id` + `language` + `status`) and S3
- [ ] Integrate local `yt-dlp` + `WhisperX` (NVIDIA GPU) pipeline
- [ ] Implement decoupled LLM translation layer preserving JSON schema and overlapping cues
- [ ] Connect extension to backend (generate, generating, ON/OFF, and error/retry states)
- [ ] Future improvements: status polling, multi-language support, cloud GPU deployment
