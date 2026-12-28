# Captio — Agent Guide

Hybrid monorepo (not a workspace tool): React/TS Chrome+Firefox MV3 extension in `apps/extension`, FastAPI backend in `apps/backend`. Product: YouTube extension that requests/stores Spanish-translated subtitles; backend has DynamoDB metadata endpoints plus background YouTube audio download (`yt-dlp`) and GPU transcription (`faster-whisper`), while LLM translation and S3 storage are still roadmap. Read `README.md` for the domain model and subtitle JSON format.

## Spec-driven workflow (required for features)

- Skills live in `.agents/skills/`: `spec` creates `specs/NN-slug.md`, `spec-impl` implements one. They are `disable-model-invocation: true` — invoke explicitly (`/spec`, `/spec-impl NN-slug`), don't silently apply the flow.
- `spec-impl` refuses unless the spec status means "Approved" (human flips it; don't self-approve). It requires a clean working tree / confirmation before branching.
- `specs/.spec-config.yml`: `AutoCreateBranch: true`, `AutoCommitSteps: false`. Do **not** commit automatically; only commit when asked (if enabled, message is exactly `spec-NN-step-MM`).
- Match existing specs (English, `## Scope` / `## Data model` / `## Implementation plan` / `## Acceptance criteria` / `## Decisions` / risks). Check `specs/` for the next number. Existing specs (01, 02) were implemented without automated tests; don't retro-claim tests.

## Backend (`apps/backend`)

- Always run via Docker from repo root: `docker compose up --build` (API `http://localhost:8000`, hot reload, NVIDIA GPU reservation). There is **no local Python/uv/Python venv setup** — do not try `uv run`/`pytest` on the host.
- Before starting, host AWS auth must be fresh: `aws login --profile captio` (~12h expiry). Compose bind-mounts `~/.aws/config` read-only and `~/.aws/login/cache` read-write; profile/region are `AWS_PROFILE` (default `captio`) and `AWS_DEFAULT_REGION` (default `us-east-1`). DynamoDB access is real AWS, not local emulation.
- Root `.env` (copy of `.env.example`) is injected into the container via `env_file: ./.env` in `docker-compose.yml` (no need to list app vars one by one in `environment:`). `DYNAMODB_TABLE_NAME` and `CORS_ORIGIN_REGEX` are **required** by `pydantic-settings` (`config.py`) with no defaults; backend fails at import if missing. Optional `WHISPER_MODEL_SIZE` (`small`), `WHISPER_DEVICE` (`cuda`), `WHISPER_COMPUTE_TYPE` (`float16`), and `WHISPER_VAD_FILTER` (`true`) have defaults in `config.py`.
- Add Python deps from repo root (PowerShell):
  `docker run --rm -v "${PWD}\apps\backend:/app" -w /app ghcr.io/astral-sh/uv:python3.11-bookworm-slim uv add --no-sync <package>`
  This updates `pyproject.toml` + `uv.lock`; Dockerfile installs with `uv sync --frozen`, so never hand-edit `uv.lock`.
- Imports are flat modules (`from config import settings`, `from dynamodb import ...`), not a package. Run entrypoint as `uvicorn main:app` from `/app` (Dockerfile/compose already do).
- DynamoDB table is pre-existing (PK `video_id`, SK `language`), not auto-created. Endpoints: `GET /health`, `GET /subtitles/{video_id}?language=es` (`200`/`404`/`503`), `POST /subtitles` (`202` create or failed→processing retry, `200` idempotent for processing/completed, `503` on DynamoDB error). DynamoDB schema/API contract is duplicated across `specs/01-connect-extension-backend-dynamodb.md`, `apps/backend/schemas.py`, and `apps/extension/src/types/subtitles.ts` — keep them in sync.
- Background pipeline: on `202`, `POST /subtitles` enqueues onto a dedicated `ThreadPoolExecutor(max_workers=1)` in `pipeline.py` (in-memory FIFO queue, isolated from FastAPI's threadpool, shut down in `main.py` `lifespan`). `audio.py` downloads `bestaudio/best` into `tempfile.TemporaryDirectory` (no `ffmpeg`; PyAV decodes natively), `transcriber.py` lazy-loads a singleton `WhisperModel`, errors mark `status="failed"` via `mark_subtitle_failed` in `dynamodb.py`, and successes stay `processing` until LLM translation + S3 land.
- No backend test/lint/typecheck setup exists. Verify manually against real DynamoDB (e.g. `/docs` or curl).

## Extension (`apps/extension`)

- Package manager is `pnpm`. From `apps/extension`: `pnpm install`, `pnpm build`, `pnpm lint`. `build` = `tsc -b && vite build`; output in `dist/` (load unpacked from there; Firefox via `about:debugging`). No dev-server workflow for the extension content script; rebuild and reload extension.
- No tests exist. Verify manually in a browser against the backend.
- Vite has two explicit entrypoints (`src/content.tsx` → `content.js`, `src/background.ts` → `background.js`) with `entryFileNames: '[name].js'`. **Never share runtime code between content and background** (types-only imports via `src/types/subtitles.ts`); shared runtime would emit chunks that break MV3 loading.
- Content scripts run on YouTube's https origin, so all HTTP to the backend goes through the background script via `chrome.runtime.sendMessage` (`GET_SUBTITLE_STATUS`, `REQUEST_SUBTITLE_GENERATION`) — do not add direct `fetch` from content script (mixed-content blocks). `manifest.json` declares both `background.scripts` and `service_worker` plus `gecko.id` for Firefox+Chrome compatibility.
- API base URL: `VITE_API_BASE_URL` (default `http://localhost:8000`) read in `background.ts`; `public/manifest.json` `host_permissions` only allows `http://localhost:8000/*` — update if the base URL changes.
- UI labels are Spanish (product requirement), while code, identifiers and docs stay English. `App.tsx` uses the MV3 message pattern and discards stale responses on YouTube SPA navigation (`yt-navigate-finish`); preserve that guard.
- React Compiler is enabled via Babel in `vite.config.ts`; `tsconfig.app.json` enforces `verbatimModuleSyntax` and `erasableSyntaxOnly` (use `import type`; no enums/parameter properties).
