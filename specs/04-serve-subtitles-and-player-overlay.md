# SPEC 04 — Serve subtitle JSON from S3 and render synchronized YouTube player overlay

> **Status:** Implemented
> **Depends on:** SPEC 01, SPEC 03
> **Date:** 2026-12-28
> **Objective:** Embed the subtitle JSON cues from AWS S3 into completed FastAPI subtitle responses and render a synchronized, preference-persisted subtitle overlay inside the YouTube video player when the user enables `Subtítulos: ON`.

---

## Scope

**In:**

- Backend (`apps/backend`):
  - Add `SubtitleCueSchema` (`start: float`, `end: float`, `text: str`) and an optional `cues: list[SubtitleCueSchema] | None = None` field to `SubtitleResponse` in `apps/backend/schemas.py`.
  - Add `download_subtitles(s3_key: str) -> list[dict[str, Any]]` in `apps/backend/storage.py` to fetch and parse the UTF-8 JSON cue array from `settings.s3_bucket_name` via `boto3.client("s3").get_object(...)`.
  - Update `GET /subtitles/{video_id}` and `POST /subtitles` (`200 OK` for already-`completed` records) in `apps/backend/main.py` to load `cues` from S3 using the DynamoDB record's `s3_key` whenever `record["status"] == "completed"`. Return `503 Service Unavailable` if `s3_key` is missing/empty, if S3 fails (`ClientError`/`BotoCoreError`), or if the stored JSON is invalid/corrupt. Return `cues: null` for `processing` and `failed` records.
- Extension (`apps/extension`):
  - Add `"permissions": ["storage"]` to `apps/extension/public/manifest.json` so the extension can persist the user's `Subtítulos: ON/OFF` preference in `chrome.storage.local`.
  - Add `SubtitleCue` and `cues: SubtitleCue[] | null` to `SubtitleRecord` in `apps/extension/src/types/subtitles.ts` (keeping the API contract in sync with `apps/backend/schemas.py`).
  - Create `apps/extension/src/components/SubtitleOverlay.tsx` rendered via React `createPortal` into YouTube's `.html5-video-player` container, supporting Normal, Theater, and Fullscreen modes:
    - Synchronizes with `<video class="html5-main-video">` via `timeupdate` and `seeked` events.
    - Uses binary search on cues sorted by `start` (bounded by precomputed max cue duration) to find all active cues where `start <= currentTime < end`.
    - Hides the overlay box completely during silence (no active cues) or when `visible` is `false`, and stacks multiple cues vertically if timestamps overlap.
    - Applies fixed YouTube-like styling (white text, semi-transparent dark background, rounded corners, `pointer-events: none`, bottom-centered above player controls, larger font size in fullscreen) without modifying YouTube's native CC captions.
  - Update `apps/extension/src/App.tsx`:
    - Load and persist the `Subtítulos: ON/OFF` preference in `chrome.storage.local` (key `captio:subtitlesEnabled`, defaulting to `false`), auto-activating subtitles on `completed` videos when the saved preference is `true`.
    - Keep `cues` in memory for the active `videoId` and clear them on YouTube SPA navigation (`yt-navigate-finish`) while preserving the persisted ON/OFF preference.
    - Add a recoverable `'load_error'` UI state displaying `'Error al cargar (Reintentar)'` when the backend returns an HTTP error (e.g., `503` on S3 failure) or a `completed` record arrives without valid `cues`, retrying `GET_SUBTITLE_STATUS` on click without triggering regeneration. Keep `'Error de conexión'` for network/messaging errors (`statusCode === null`).
    - Mount `<SubtitleOverlay />` from `App.tsx` when `videoId` is present and show cues when `uiState === 'completed' && subtitlesOn`.

**Out of scope (for future specs):**

- A separate subtitle download endpoint (`GET /subtitles/{video_id}/content`) or S3 presigned URLs.
- Automatic status polling while a video is in `processing`.
- User-configurable subtitle styling (font size, color, opacity, custom vertical position, drag-to-move).
- Disabling or toggling YouTube's native closed captions (CC) automatically.
- Multi-language selector UI in the extension (language remains fixed to `"es"`).
- Offline/persistent caching of subtitle cue arrays across browser restarts (only the boolean ON/OFF preference is persisted in `chrome.storage.local`).
- Automated test suites (`pytest`, Vitest, Playwright).

---

## Data model

### Backend HTTP response (`apps/backend/schemas.py`)

```python
class SubtitleCueSchema(BaseModel):
    start: float
    end: float
    text: str


class SubtitleResponse(BaseModel):
    video_id: str
    language: str
    status: SubtitleStatus
    created_at: str
    updated_at: str
    cues: list[SubtitleCueSchema] | None = None
```

### Extension TypeScript contract (`apps/extension/src/types/subtitles.ts`)

```ts
export interface SubtitleCue {
    start: number;
    end: number;
    text: string;
}

export interface SubtitleRecord {
    video_id: string;
    language: string;
    status: SubtitleStatus;
    created_at: string;
    updated_at: string;
    cues: SubtitleCue[] | null;
}
```

### Extension persisted preference (`chrome.storage.local`)

```ts
// Key: "captio:subtitlesEnabled"
// Value: boolean (defaults to false if unset)
```

Conventions:

- `cues` is an array of `{ start, end, text }` objects when `status === "completed"`, and `null` when `status` is `"processing"` or `"failed"`.
- `start` and `end` are timestamps in seconds (`number`); a cue is considered active when `cue.start <= video.currentTime && video.currentTime < cue.end`.
- `s3_key` remains internal to DynamoDB and is not exposed in `SubtitleResponse`.
- The DynamoDB table schema from SPEC 01 is unchanged.

---

## Implementation plan

1. **Extend backend response schema:** Add `SubtitleCueSchema` (`start: float`, `end: float`, `text: str`) and `cues: list[SubtitleCueSchema] | None = None` to `SubtitleResponse` in `apps/backend/schemas.py`.
2. **Add S3 subtitle downloader:** Add `download_subtitles(s3_key: str) -> list[dict[str, Any]]` in `apps/backend/storage.py` using `boto3.client("s3").get_object(Bucket=settings.s3_bucket_name, Key=s3_key)`, decoding the body as UTF-8, parsing JSON, and validating that the top-level value is a `list` (raising `ValueError` if malformed).
3. **Populate `cues` in FastAPI endpoints:** Add a small helper in `apps/backend/main.py` (e.g., `_build_subtitle_response(record: dict[str, Any]) -> SubtitleResponse`) used by both `GET /subtitles/{video_id}` and `POST /subtitles`. When `record.get("status") == "completed"`, verify `s3_key` is a non-empty string, fetch cues via `download_subtitles(s3_key)`, validate them via `SubtitleResponse(**record, cues=cues)`, and raise `HTTPException(status_code=503, detail="Subtitle storage error")` on missing `s3_key`, `(ClientError, BotoCoreError)`, `UnicodeDecodeError`, `json.JSONDecodeError`, `ValueError`, or Pydantic `ValidationError` (logging the full exception). For non-`completed` records, return `SubtitleResponse(**record, cues=None)`.
4. **Update extension manifest and shared types:** Add `"permissions": ["storage"]` to `apps/extension/public/manifest.json`. Add `SubtitleCue` and `cues: SubtitleCue[] | null` to `SubtitleRecord` in `apps/extension/src/types/subtitles.ts`. Keep `src/types/subtitles.ts` types-only so `background.ts` and `content.tsx` share zero runtime code.
5. **Create `SubtitleOverlay` component:** Create `apps/extension/src/components/SubtitleOverlay.tsx`:
   - Locate `.html5-video-player` and render the overlay via `createPortal` into it (re-checking cleanly if the player mounts slightly after the actions bar).
   - Locate `<video class="html5-main-video">` inside the player and subscribe to `timeupdate` and `seeked` events (plus an immediate sync on mount or when `cues`/`visible` changes), cleaning up listeners on unmount or video change.
   - Pre-sort cues by `start` ascending and compute `maxCueDuration` via `useMemo`; implement binary search to find all active cues where `start <= currentTime < end` in `O(log n + k)` time.
   - Scale font size proportionally to `.html5-video-player` width via `ResizeObserver` (clamped between `15px` and `36px`, disconnecting the observer on cleanup), and track fullscreen state (`fullscreenchange` / `.ytp-fullscreen`) for bottom offset and padding.
   - Render `null` when `!visible` or there are no active cues; otherwise render a `pointer-events: none` bottom-centered container above YouTube's control bar with stacked cue lines styled with white text on a semi-transparent dark background (`rgba(8, 8, 8, 0.92)`).
6. **Wire preference persistence, cues state, error handling, and overlay in `App.tsx`:** Update `apps/extension/src/App.tsx`:
   - Read `captio:subtitlesEnabled` from `chrome.storage.local` on mount (falling back to `false` if unavailable) and write back whenever the user toggles `Subtítulos: ON / OFF`.
   - Store `cues` in component state for the active `videoId`, resetting `cues` to `[]` on `yt-navigate-finish` while keeping `subtitlesOn` synced to the persisted preference.
   - Add `'load_error'` to `UiState` with label `'Error al cargar (Reintentar)'`: map HTTP errors (`!response.ok && response.statusCode !== null`) or `completed` responses with `!Array.isArray(response.data?.cues)` to `'load_error'`, and network/messaging errors (`statusCode === null`) to `'error'` (`'Error de conexión'`). Clicking either error state increments `retryCount` to re-run `GET_SUBTITLE_STATUS`.
   - Handle `REQUEST_SUBTITLE_GENERATION` returning `200 OK` with `status === 'completed'` by also storing `response.data.cues` (or transitioning to `'load_error'` if missing).
   - Render `<SubtitleOverlay cues={cues} visible={uiState === 'completed' && subtitlesOn} />` alongside the control button.

---

## Acceptance criteria

- [ ] `GET /subtitles/{video_id}?language=es` for a `completed` video returns `200 OK` with `cues` populated as a JSON array of `{ start, end, text }` matching the S3 object.
- [ ] `GET /subtitles/{video_id}?language=es` for a `processing` or `failed` video returns `200 OK` with `cues: null`.
- [ ] `POST /subtitles` for an already-`completed` video returns `200 OK` with `cues` populated from S3 (and does not enqueue a background job).
- [ ] If the S3 object is missing, S3 returns an error, or `s3_key` is absent on a `completed` DynamoDB record, `GET /subtitles/{video_id}` and `POST /subtitles` return `503 Service Unavailable` and log the error in backend stdout.
- [ ] `apps/extension` builds and lints cleanly (`pnpm build` and `pnpm lint` exit with code 0) with only `content.js`, `background.js`, and `manifest.json` in `dist/` (no shared runtime chunks).
- [ ] Opening a `completed` YouTube video for the first time shows `Subtítulos: OFF` and no overlay; clicking it switches to `Subtítulos: ON` and displays synchronized Spanish subtitles inside `.html5-video-player`.
- [ ] Seeking forward/backward updates the displayed subtitle immediately, silent gaps hide the subtitle box completely, and overlapping cues display stacked.
- [ ] Switching between Normal, Theater, and Fullscreen modes keeps the overlay centered above the player controls with readable scaled text, and clicking on the overlay area still toggles play/pause on the video (`pointer-events: none`).
- [ ] Reloading the page or navigating via YouTube SPA (`yt-navigate-finish`) to another `completed` video remembers `Subtítulos: ON` from `chrome.storage.local`, auto-activates the new video's subtitles, and never displays cues from the previous video.
- [ ] Navigating to a non-`completed` video (`not_found`, `processing`, `failed`) hides the overlay without losing the saved `Subtítulos: ON` preference for future `completed` videos.
- [ ] If the backend returns `503` while loading subtitles, the button displays `Error al cargar (Reintentar)`, and clicking it retries `GET_SUBTITLE_STATUS` without calling `POST /subtitles`.

---

## Decisions

- **Yes:** Embed `cues` directly inside `SubtitleResponse` for both `GET /subtitles/{video_id}` and `POST /subtitles` (`200 OK` when already `completed`), fetched once per video entry and kept in memory in `App.tsx`. Avoids an extra round-trip when the user has `Subtítulos: ON` persisted and keeps the extension messaging protocol unchanged (`GET_SUBTITLE_STATUS` and `REQUEST_SUBTITLE_GENERATION`).
- **No:** Dedicated `GET /subtitles/{video_id}/content` endpoint or S3 presigned URLs. Presigned URLs would require S3 CORS configuration and additional `host_permissions`; a separate endpoint adds an extra round-trip on every auto-activated `completed` video.
- **Yes:** Return `503 Service Unavailable` if S3 retrieval or JSON parsing fails on a `completed` record, and show a recoverable `Error al cargar (Reintentar)` button state in the extension that retries `GET_SUBTITLE_STATUS`. Prevents silently showing empty subtitles while keeping retries decoupled from `POST /subtitles` regeneration.
- **No:** Returning `200 OK` with `cues: null` on S3 failure or silently falling back to `Subtítulos: OFF`.
- **Yes:** Persist the boolean `Subtítulos: ON/OFF` preference in `chrome.storage.local` (`"permissions": ["storage"]`) and auto-activate on `completed` videos. Matches user expectations for a subtitle toggle across videos and browser sessions.
- **No:** Resetting to `Subtítulos: OFF` on every video or caching full subtitle JSON payloads in `chrome.storage.local`.
- **Yes:** Mount `SubtitleOverlay` via React `createPortal` into `.html5-video-player` from `App.tsx`. Keeps a single React tree and shared state without a second root in `content.tsx`, while natively inheriting Normal, Theater, and Fullscreen player layout.
- **No:** Mounting a second independent React root in `content.tsx` or positioning an overlay outside `.html5-video-player`.
- **Yes:** Synchronize cues using `timeupdate` and `seeked` events on `<video class="html5-main-video">` with binary search over `start`-sorted cues, stacking overlapping cues and hiding the overlay during silence. Low CPU overhead, instant response on seek, and handles overlapping Whisper segments cleanly.
- **No:** Continuous `requestAnimationFrame` loop or linear scan showing only the first matching cue.
- **Yes:** Use fixed YouTube-like overlay styling and leave YouTube's native CC captions untouched. Keeps scope focused; visual customization belongs in a future spec.
- **No:** Auto-disabling YouTube's native CC button or adding font/position settings controls in this spec.

---

## Risks

| Risk | Mitigation |
| --- | --- |
| `.html5-video-player` or `<video class="html5-main-video">` is not yet in the DOM when `App.tsx` first renders on slow loads or SPA transitions | Observe or re-query `.html5-video-player` and `<video>` on `videoId` changes and via a lightweight `MutationObserver` until found, disconnecting immediately once attached. |
| Large subtitle JSON files for multi-hour videos increase `GET /subtitles/{video_id}` payload size | Typical 1-hour subtitle JSON is ~50–150 KB, well within FastAPI/JSON and MV3 message limits; if multi-hour payloads ever become an issue, a dedicated streaming/compressed endpoint can be introduced later. |
| YouTube DOM class/layout changes affect overlay vertical clearance above the player control bar | Position using percentage/pixel bottom offset inside `.html5-video-player` with `z-index` below YouTube's settings popup and `pointer-events: none` so controls remain usable even if layout shifts. |
| AWS session (`captio` profile) expires while serving cached `completed` videos | S3 `ClientError`/`BotoCoreError` is caught in `main.py`, logged clearly, and returned as `503`, surfacing `Error al cargar (Reintentar)` in the extension so the user can refresh `aws login` and retry. |
| Firefox vs Chrome `chrome.storage.local` callback/promise differences | Wrap `chrome.storage.local.get` / `set` with safe callback handling (checking `chrome.runtime.lastError`) matching the existing `chrome.runtime.sendMessage` pattern in `App.tsx`, which works identically in Chrome and Firefox MV3. |

---

## What is **not** in this spec

- A dedicated `/content` or `/cues` endpoint or S3 presigned URL delivery.
- Automatic background polling while a video is in `processing`.
- User-configurable subtitle appearance (font size, color, background opacity, custom position).
- Automatic toggling of YouTube's native CC captions.
- Multi-language UI selection in the extension.
- Persistent offline caching of subtitle JSON files in browser storage.
- Automated test suites (`pytest`, Vitest, Playwright).

Each of these belongs in its own spec when it lands.
