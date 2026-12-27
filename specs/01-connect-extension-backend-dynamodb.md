# SPEC 01 — Connect YouTube extension to FastAPI backend and DynamoDB

> **Status:** Approved
> **Depends on:** None
> **Date:** 2026-12-27
> **Objective:** Connect the YouTube browser extension to the FastAPI backend and AWS DynamoDB via `GET` and `POST` endpoints to automatically check subtitle availability when opening a video and request or retry subtitle generation.

---

## Scope

**In:**

- Configuration in `apps/backend` via `pydantic-settings` to read the DynamoDB table name (`DYNAMODB_TABLE_NAME`, defaulting to `captio-subtitles`) and allowed CORS origins.
- AWS DynamoDB repository using `boto3` against a pre-existing table (PK `video_id`, SK `language`).
- `GET /subtitles/{video_id}?language=es` endpoint returning `200 OK` with the DynamoDB record or `404 Not Found` if it does not exist.
- `POST /subtitles` endpoint accepting `{ video_id, language }` that:
  - Creates a record with `status: "processing"` and returns `202 Accepted` when no record exists.
  - Updates an existing `failed` record back to `status: "processing"` (retry) and returns `202 Accepted`.
  - Leaves an existing `processing` or `completed` record untouched and returns `200 OK` with the current record (idempotent).
- Manifest V3 background script in `apps/extension` compatible with both Firefox and Chrome that centralizes HTTP requests to `VITE_API_BASE_URL` (defaulting to `http://localhost:8000`) via `chrome.runtime.sendMessage`.
- Update `apps/extension/src/App.tsx` to:
  - Automatically query the backend when opening or navigating to a YouTube video (`/watch?v=...`).
  - Render button states in Spanish (`Cargando...`, `Generar subtítulos`, `Generando subtítulos...`, `Subtítulos: ON` / `Subtítulos: OFF`, `Error al generar (Reintentar)`, and `Error de conexión`).
  - Allow requesting generation via `POST` when no record exists and retrying via `POST` when status is `failed`.
  - Allow retrying `GET` when clicking `Error de conexión`.
  - Remove `TARGET_VIDEO_ID` and the hardcoded sample cues (`SUBTITULOS_PRUEBA`); in `completed` state, the button toggles between `Subtítulos: ON` and `Subtítulos: OFF` without rendering cues until S3 integration lands.

**Out of scope (for future specs):**

- Audio download (`yt-dlp`), speech transcription (`faster-whisper`), LLM translation, and actual background pipeline execution.
- AWS S3 integration for uploading or fetching subtitle JSON files and rendering real cues in the player.
- Automatic status polling from the extension while status is `processing`.
- Automatic DynamoDB table creation or DynamoDB Local setup.
- Multi-language selector in the UI (`language = "es"` is used by default).
- User authentication and automated test suites (`pytest` / Vitest).

---

## Data model

### DynamoDB record (`captio-subtitles`)

Composite primary key: `video_id` (Partition Key, `S`) and `language` (Sort Key, `S`).

```json
{
  "video_id": "40SLdQmvODM",
  "language": "es",
  "status": "processing",
  "s3_key": null,
  "created_at": "2026-12-27T20:00:00+00:00",
  "updated_at": "2026-12-27T20:00:00+00:00"
}
```

Conventions:

- `status`: `"processing" | "completed" | "failed"`.
- `s3_key`: `string | null` (stored as `null` or omitted when created in `processing`; the JSON response always exposes `"s3_key": null` when unset).
- `created_at` and `updated_at`: ISO-8601 UTC timestamps. When retrying a `failed` record, `created_at` is preserved and `updated_at` is updated.

### Backend HTTP contract (`apps/backend/schemas.py`)

```python
from typing import Literal
from pydantic import BaseModel, Field

SubtitleStatus = Literal["processing", "completed", "failed"]

class SubtitleCreateRequest(BaseModel):
    video_id: str = Field(min_length=1, max_length=64)
    language: str = Field(default="es", min_length=2, max_length=10)

class SubtitleResponse(BaseModel):
    video_id: str
    language: str
    status: SubtitleStatus
    s3_key: str | None = None
    created_at: str
    updated_at: str
```

HTTP responses:

- `GET /subtitles/{video_id}?language=es`
  - `200 OK`: `SubtitleResponse`
  - `404 Not Found`: `{ "detail": "Subtitles not found" }`
- `POST /subtitles` (body: `SubtitleCreateRequest`)
  - `202 Accepted`: `SubtitleResponse` (when creating a new record or retrying a `failed` one)
  - `200 OK`: `SubtitleResponse` (idempotent, when already in `processing` or `completed`)

### Extension internal messages (`apps/extension/src/types/subtitles.ts`)

```ts
export type SubtitleStatus = 'processing' | 'completed' | 'failed';

export interface SubtitleRecord {
    video_id: string;
    language: string;
    status: SubtitleStatus;
    s3_key: string | null;
    created_at: string;
    updated_at: string;
}

export type BackgroundRequest =
    | { type: 'GET_SUBTITLE_STATUS'; videoId: string; language?: string }
    | { type: 'REQUEST_SUBTITLE_GENERATION'; videoId: string; language?: string };

export type BackgroundResponse =
    | { ok: true; statusCode: number; data: SubtitleRecord | null }
    | { ok: false; statusCode: number | null; error: string };
```

Conventions:

- When `GET` returns `404`, the background script responds with `{ ok: true, statusCode: 404, data: null }` to distinguish "subtitles not found" from a network or `5xx` error.
- On network failure or `5xx` responses, it responds with `{ ok: false, statusCode: number | null, error: string }`.

---

## Implementation plan

1. **Backend configuration and schemas:** Create `apps/backend/config.py` (using `pydantic-settings` with `dynamodb_table_name: str = "captio-subtitles"` and `cors_origins: list[str] = ["https://www.youtube.com"]`) and `apps/backend/schemas.py`. Add `DYNAMODB_TABLE_NAME=${DYNAMODB_TABLE_NAME:-captio-subtitles}` to `docker-compose.yml`.
2. **DynamoDB repository:** Create `apps/backend/dynamodb.py` with `get_subtitle(video_id, language)` and `create_or_retry_subtitle(video_id, language)` using `boto3.resource("dynamodb")`. Implement idempotency and `failed` retry logic preserving `created_at` and updating `updated_at`.
3. **FastAPI endpoints and CORS:** Update `apps/backend/main.py` to register `CORSMiddleware`, `GET /subtitles/{video_id}` (with query parameter `language: str = "es"`), and `POST /subtitles` returning `202` or `200` accordingly. Verify with `docker compose up` and `/docs` or `curl` against AWS DynamoDB.
4. **Extension types and build setup:** Install `@types/chrome` in `apps/extension/package.json`, create `apps/extension/src/types/subtitles.ts`, and update `apps/extension/vite.config.ts` to bundle both `content: 'src/content.tsx'` and `background: 'src/background.ts'` into standalone files (`content.js` and `background.js`).
5. **Firefox + Chrome Manifest V3:** Update `apps/extension/public/manifest.json` to add `host_permissions` for `http://localhost:8000/*`, a `background` block with both `"scripts": ["background.js"]` and `"service_worker": "background.js"`, and `browser_specific_settings.gecko.id` so Firefox MV3 loads the extension cleanly.
6. **Background script:** Create `apps/extension/src/background.ts` listening to `chrome.runtime.onMessage`, reading `import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'`, and performing the `GET` and `POST` `fetch` calls with async response handling (`return true`).
7. **State integration in `App.tsx`:** Refactor `apps/extension/src/App.tsx` to remove `TARGET_VIDEO_ID` and `SUBTITULOS_PRUEBA`, extract `video_id` from `window.location.search` on mount and on `yt-navigate-finish`, discard stale responses if the user navigated to another video, and render all Spanish button states with their actions (`Generar subtítulos`, `Generando subtítulos...`, `Subtítulos: ON/OFF`, `Error al generar (Reintentar)`, `Error de conexión`).

---

## Acceptance criteria

- [ ] `GET /subtitles/{video_id}?language=es` returns `404` when no record exists in DynamoDB for that `(video_id, language)`.
- [ ] `POST /subtitles` with `{ "video_id": "<id>", "language": "es" }` for a non-existent video returns `202` and creates the DynamoDB item with `status: "processing"`, `created_at`, and `updated_at`.
- [ ] A subsequent `GET /subtitles/{video_id}?language=es` returns `200` with the newly created record.
- [ ] A second `POST /subtitles` for the same `(video_id, language)` while in `processing` or `completed` returns `200` without overwriting the item or changing `created_at` or `updated_at`.
- [ ] If a DynamoDB record has `status: "failed"`, calling `POST /subtitles` returns `202`, sets `status` to `"processing"`, preserves `created_at`, and updates `updated_at`.
- [ ] `pnpm build` in `apps/extension` succeeds with no TypeScript or Vite errors and outputs `dist/content.js`, `dist/background.js`, and `dist/manifest.json`.
- [ ] The extension loads without errors in Firefox (`about:debugging`) and automatically queries the backend when opening a YouTube video (`/watch?v=...`).
- [ ] When the backend returns `404`, the button displays `Generar subtítulos`; clicking it sends `POST` and transitions to `Generando subtítulos...` (disabled).
- [ ] When the DynamoDB record is in `processing`, opening or reloading the video displays `Generando subtítulos...`.
- [ ] When the DynamoDB record is in `completed`, the button toggles between `Subtítulos: ON` and `Subtítulos: OFF` without rendering sample cues.
- [ ] When the DynamoDB record is in `failed`, the button displays `Error al generar (Reintentar)` and clicking it sends `POST`, transitioning to `Generando subtítulos...`.
- [ ] When the backend is stopped or unreachable, the button displays `Error de conexión` and clicking it retries the `GET` request.
- [ ] Navigating between two videos inside YouTube (SPA navigation without full reload) queries the new `video_id` and updates the button state without mixing in the previous video's state.

---

## Decisions

- **Yes:** Limit this spec to the DynamoDB metadata layer (no S3 or transcription/translation pipeline). Validates the end-to-end extension-backend-AWS integration before adding GPU processing.
- **No:** Fetch JSON from S3 or keep hardcoded sample cues in `completed`. Removes mock data to keep the extension clean until the S3 spec lands.
- **Yes:** Use an MV3 background script with `chrome.runtime.sendMessage` compatible with both Firefox and Chrome (`scripts` + `service_worker` in `manifest.json`). Avoids Mixed Content blocks (`https://www.youtube.com` -> `http://localhost:8000`) and centralizes network permissions.
- **No:** Direct `fetch` calls from the content script to `http://localhost:8000`.
- **Yes:** REST contract with `GET /subtitles/{video_id}?language=es` (`200` / `404`) and `POST /subtitles` (`202` on create/retry, `200` idempotent). Keeps standard HTTP semantics and prepares multi-language support without breaking routes.
- **Yes:** Read `DYNAMODB_TABLE_NAME` (default `captio-subtitles`) via `pydantic-settings` and `VITE_API_BASE_URL` (default `http://localhost:8000`) in the extension, assuming the table already exists in AWS.
- **No:** Auto-create the DynamoDB table on startup or add DynamoDB Local to `docker-compose.yml`.
- **Yes:** Keep the extension button UI labels in Spanish (matching the current `App.tsx` MVP) and allow retrying `POST` when `status` is `failed`.
- **No:** Add an automated test suite in this spec; verification is performed manually against real AWS DynamoDB and Firefox.

---

## Risks

| Risk | Mitigation |
| --- | --- |
| Manifest V3 differences between Firefox and Chrome for `background` | Declare both `"scripts": ["background.js"]` and `"service_worker": "background.js"` in `manifest.json` and set `browser_specific_settings.gecko.id`; test first in Firefox. |
| Vite emitting shared runtime chunks between `content.js` and `background.js` that break MV3 loading | Share only TypeScript types (`import type` from `src/types/subtitles.ts`) between both entry points, with no shared runtime code. |
| Race condition during rapid YouTube SPA navigation (`yt-navigate-finish`) | Track the active `video_id` in `App.tsx` (or use a cancellation flag inside `useEffect`) and discard responses whose `video_id` no longer matches the current video. |
| Expired local AWS session (`aws login --profile captio`) | Catch `boto3` errors (`ClientError` / `NoCredentialsError`) in the backend and return a controlled `500`/`503` with clear logs, allowing the extension to display `Error de conexión`. |

---

## What is **not** in this spec

- Audio download with `yt-dlp`, transcription with `faster-whisper`, and LLM translation.
- Reading or writing JSON files in AWS S3 and rendering subtitles in the video player.
- Automatic status polling while a video is in `processing`.
- Automatic AWS infrastructure provisioning (DynamoDB tables or S3 buckets).
- Language selector in the UI and user authentication.
- Automated test suites (`pytest` or Vitest).

Each of these belongs in its own spec when it lands.
