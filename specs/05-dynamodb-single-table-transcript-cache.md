# SPEC 05 — Single-table DynamoDB migration and S3 transcript caching

> **Status:** Implemented
> **Depends on:** SPEC 01, SPEC 02, SPEC 03
> **Date:** 2026-12-29
> **Objective:** Migrate the backend DynamoDB repository to a single-table `PK`/`SK` design and cache `faster-whisper` transcripts in AWS S3 so retries and subsequent translation jobs reuse the stored transcript without re-downloading audio or re-transcribing.

---

## Scope

**In:**

- Migrate `apps/backend/dynamodb.py` to a pre-existing single-table DynamoDB table with partition key `PK` (String) and sort key `SK` (String), configured via the existing `DYNAMODB_TABLE_NAME` environment variable:
  - Update all subtitle operations (`get_subtitle`, `create_or_retry_subtitle`, `mark_subtitle_failed`, `mark_subtitle_completed`) to use `PK = "VIDEO#{video_id}"` and `SK = "SUBTITLE#{language}"`, storing `entity_type = "SUBTITLE"`, `video_id`, `language`, `status`, `s3_key`, `created_at`, and `updated_at`.
  - Add transcript repository helpers (`get_transcript(video_id: str) -> dict[str, Any] | None` and `save_transcript(video_id: str, detected_language: str, s3_key: str, whisper_model: str) -> dict[str, Any]`) using `PK = "VIDEO#{video_id}"` and `SK = "TRANSCRIPT"`, storing `entity_type = "TRANSCRIPT"`, `video_id`, `detected_language`, `s3_key`, `whisper_model`, `created_at`, and `updated_at` (preserving `created_at` on overwrite).
- Extend `apps/backend/storage.py` with transcript S3 persistence helpers:
  - `build_transcript_s3_key(video_id: str) -> str` returning `transcripts/{video_id}.json`.
  - `upload_transcript(video_id: str, result: TranscriptionResult) -> str` serializing `{language, language_probability, duration, segments}` as UTF-8 JSON (`ensure_ascii=False`, `ContentType="application/json; charset=utf-8"`) to `settings.s3_bucket_name`.
  - `download_transcript(s3_key: str) -> TranscriptionResult` fetching, parsing, and validating the stored transcript JSON back into a `TranscriptionResult` (requiring non-empty `segments` and valid field types).
- Update `apps/backend/pipeline.py` (`process_subtitle_job`):
  - Before downloading audio or invoking `faster-whisper`, query DynamoDB via `get_transcript(video_id)`.
  - If a `TRANSCRIPT` record exists with a non-empty `s3_key`, download and parse it via `download_transcript(s3_key)` and proceed directly to the translation/skip-translation step, logging a cache hit.
  - If no `TRANSCRIPT` record exists, or if loading the cached transcript from S3 fails (missing `s3_key`, missing/unreadable S3 object, or corrupt/empty JSON), log a warning on fallback, download audio via `yt-dlp`, transcribe via `faster-whisper`, validate non-empty `segments`, upload the transcript JSON via `upload_transcript(...)`, and persist the `TRANSCRIPT` item via `save_transcript(...)`.
  - If `upload_transcript(...)` or `save_transcript(...)` fails, abort the job before invoking the LLM and mark the `SUBTITLE#{language}` record as `failed`.

**Out of scope (for future specs):**

- Automated data migration scripts from the previous `(video_id, language)` DynamoDB table to the new `(PK, SK)` table (clean cutover by pointing `DYNAMODB_TABLE_NAME` to the new pre-existing table).
- Any changes to the FastAPI HTTP API contract (`GET /subtitles/{video_id}`, `POST /subtitles`, `SubtitleResponse`), request payloads (no `force_retranscribe` flag), or `apps/extension`.
- Automatic DynamoDB table creation, GSI definitions, or AWS IAM provisioning.
- Dedicated `processing`/`failed` lifecycle states on the `TRANSCRIPT` DynamoDB item.
- Automatic cache invalidation when `WHISPER_MODEL_SIZE` or other Whisper settings change (`whisper_model` is stored for observability only).
- Automated test suites (`pytest`).

---

## Data model

This spec introduces no changes to `apps/backend/schemas.py` or `apps/extension/src/types/subtitles.ts`.

### DynamoDB single-table items (`DYNAMODB_TABLE_NAME`, keys `PK` and `SK`)

Subtitle item (`PK = "VIDEO#{video_id}"`, `SK = "SUBTITLE#{language}"`):

```json
{
  "PK": "VIDEO#40SLdQmvODM",
  "SK": "SUBTITLE#es",
  "entity_type": "SUBTITLE",
  "video_id": "40SLdQmvODM",
  "language": "es",
  "status": "completed",
  "s3_key": "subtitles/40SLdQmvODM/es.json",
  "created_at": "2026-12-29T18:00:00+00:00",
  "updated_at": "2026-12-29T18:01:42+00:00"
}
```

Transcript item (`PK = "VIDEO#{video_id}"`, `SK = "TRANSCRIPT"`):

```json
{
  "PK": "VIDEO#40SLdQmvODM",
  "SK": "TRANSCRIPT",
  "entity_type": "TRANSCRIPT",
  "video_id": "40SLdQmvODM",
  "detected_language": "en",
  "s3_key": "transcripts/40SLdQmvODM.json",
  "whisper_model": "small",
  "created_at": "2026-12-29T18:00:35+00:00",
  "updated_at": "2026-12-29T18:00:35+00:00"
}
```

### Transcript JSON in AWS S3

Object key: `transcripts/{video_id}.json`
Content-Type: `application/json; charset=utf-8`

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

Conventions:

- `PK` and `SK` are internal DynamoDB keys; `_normalize_item` in `apps/backend/dynamodb.py` continues returning `{video_id, language, status, s3_key, created_at, updated_at}` for subtitle records so `apps/backend/main.py` requires no response-mapping changes.
- `TRANSCRIPT` items are written only after transcription produces at least one segment and `upload_transcript` succeeds (cache-on-success, no `status` attribute).
- Float fields (`language_probability`, `duration`, segment `start`/`end`) live inside the S3 JSON object rather than DynamoDB, avoiding `boto3` `Decimal` conversions.
- `whisper_model` records `settings.whisper_model_size` at transcription time for observability without triggering automatic invalidation.

---

## Implementation plan

1. **Migrate subtitle DynamoDB operations to single-table `PK`/`SK`:** In `apps/backend/dynamodb.py`, add key builders (`_video_pk(video_id: str) -> str` returning `f"VIDEO#{video_id}"` and `_subtitle_sk(language: str) -> str` returning `f"SUBTITLE#{language}"`). Update `get_subtitle`, `create_or_retry_subtitle`, `mark_subtitle_failed`, and `mark_subtitle_completed` to query/put/update by `Key={"PK": ..., "SK": ...}`, write `"entity_type": "SUBTITLE"` alongside `video_id` and `language`, and replace condition expressions (`attribute_not_exists(PK) AND attribute_not_exists(SK)` on create, `attribute_exists(PK) AND attribute_exists(SK)` on mark completed/failed). Keep `_normalize_item` output unchanged.
2. **Add transcript DynamoDB helpers:** In `apps/backend/dynamodb.py`, add `_TRANSCRIPT_SK = "TRANSCRIPT"`, `get_transcript(video_id: str) -> dict[str, Any] | None`, and `save_transcript(video_id: str, detected_language: str, s3_key: str, whisper_model: str) -> dict[str, Any]`. Implement `save_transcript` with `table.update_item` using `created_at = if_not_exists(created_at, :now)` so first creation sets `created_at` and fallback overwrites preserve `created_at` while refreshing `detected_language`, `s3_key`, `whisper_model`, and `updated_at`.
3. **Add transcript S3 upload and download helpers:** In `apps/backend/storage.py`, add `build_transcript_s3_key(video_id: str) -> str` (`f"transcripts/{video_id}.json"`), `upload_transcript(video_id: str, result: TranscriptionResult) -> str`, and `download_transcript(s3_key: str) -> TranscriptionResult`. Validate in `download_transcript` that the JSON root is a `dict`, `language` is a non-empty `str`, `language_probability` and `duration` are numeric (`int`/`float` and not `bool`), and `segments` is a non-empty `list` of dicts with numeric `start`/`end` and `str` `text`, raising `ValueError` on any malformed payload.
4. **Wire transcript caching and fallback into the background pipeline:** In `apps/backend/pipeline.py`, extract a helper (e.g., `_get_or_create_transcript(video_id: str, language: str) -> TranscriptionResult`) called at the start of `process_subtitle_job`:
   - Call `get_transcript(video_id)`. If found with a non-empty `s3_key`, attempt `download_transcript(s3_key)` and return the cached `TranscriptionResult` (logging a cache hit).
   - If `s3_key` is missing/empty or `download_transcript` raises `(ClientError, BotoCoreError, UnicodeDecodeError, json.JSONDecodeError, ValueError)`, log a warning and fall back to fresh audio download and transcription.
   - On cache miss or fallback, download audio into `tempfile.TemporaryDirectory`, run `transcribe_audio`, validate `result.segments` is non-empty (raising `ValueError` if empty), upload via `upload_transcript(video_id, result)`, and save via `save_transcript(video_id=video_id, detected_language=result.language, s3_key=transcript_s3_key, whisper_model=settings.whisper_model_size)`. Let any S3/DynamoDB error propagate so the job fails before calling the LLM and marks `SUBTITLE#{language}` as `failed`.

---

## Acceptance criteria

- [ ] With `DYNAMODB_TABLE_NAME` pointed to the new single-table DynamoDB table (`PK` String, `SK` String), `POST /subtitles` for a new YouTube video returns `202 Accepted` and creates a `SUBTITLE#es` item with `PK = "VIDEO#{video_id}"`, `SK = "SUBTITLE#es"`, `entity_type = "SUBTITLE"`, `video_id`, `language`, `status = "processing"`, `s3_key = null`, `created_at`, and `updated_at`.
- [ ] When transcription completes on a cache miss, the backend uploads `s3://<S3_BUCKET_NAME>/transcripts/{video_id}.json` (`Content-Type: application/json; charset=utf-8`, unescaped UTF-8 characters, containing `language`, `language_probability`, `duration`, and `segments`) and writes the `TRANSCRIPT` DynamoDB item (`PK = "VIDEO#{video_id}"`, `SK = "TRANSCRIPT"`, `entity_type = "TRANSCRIPT"`, `video_id`, `detected_language`, `s3_key`, `whisper_model`, `created_at`, `updated_at`).
- [ ] If the LLM step fails (e.g., invalid `LLM_API_KEY`), the `TRANSCRIPT` item in DynamoDB and `transcripts/{video_id}.json` in S3 remain persisted while `SUBTITLE#es` is marked `status = "failed"`.
- [ ] Retrying `POST /subtitles` for that failed video after restoring `LLM_API_KEY` reuses the cached transcript from S3 without running `yt-dlp` or `faster-whisper` (confirmed in container logs), translates via LLM, uploads `subtitles/{video_id}/es.json`, and marks `SUBTITLE#es` as `status = "completed"`.
- [ ] Deleting or corrupting `transcripts/{video_id}.json` in S3 while the `TRANSCRIPT` item still exists in DynamoDB, and then triggering a retry (or another target language), logs a warning, falls back to downloading audio and re-transcribing, overwrites `transcripts/{video_id}.json`, updates `updated_at` (preserving `created_at`) on `TRANSCRIPT`, and completes the subtitle job.
- [ ] If uploading `transcripts/{video_id}.json` to S3 or writing `TRANSCRIPT` to DynamoDB fails, the job aborts without calling the LLM and marks `SUBTITLE#es` as `status = "failed"`.
- [ ] `GET /subtitles/{video_id}?language=es`, `POST /subtitles`, and the browser extension work without any contract or UI changes (`PK`, `SK`, and `entity_type` are not exposed in `SubtitleResponse`).

---

## Decisions

- **Yes:** Use `PK = "VIDEO#{video_id}"`, `SK = "TRANSCRIPT"`, and `SK = "SUBTITLE#{language}"` with `entity_type` (`"TRANSCRIPT"` / `"SUBTITLE"`) while retaining `video_id` and `language` as top-level attributes. Groups all records for a video in one partition, stays idiomatic for single-table DynamoDB, and keeps item attributes directly readable without parsing composite keys.
- **No:** Unprefixed `PK = "{video_id}"` or omitting `entity_type` / `video_id` / `language` attributes.
- **Yes:** Clean cutover by pointing `DYNAMODB_TABLE_NAME` to the new pre-existing single-table DynamoDB table without a migration script. Development data is disposable and avoids throwaway migration code.
- **No:** Building a one-off migration script or dual-reading from the old table.
- **Yes:** Persist the `TRANSCRIPT` DynamoDB item only after transcription and S3 upload succeed (cache-on-success, no `status` attribute). The pipeline uses a single-worker FIFO queue (`max_workers=1`), so concurrent transcription of the same video does not occur and a separate transcript state machine is unnecessary.
- **No:** Tracking `processing`/`failed` states on `TRANSCRIPT`.
- **Yes:** Store the full `{language, language_probability, duration, segments}` payload in `transcripts/{video_id}.json` in S3 and keep DynamoDB `TRANSCRIPT` attributes string-only (`PK`, `SK`, `entity_type`, `video_id`, `detected_language`, `s3_key`, `whisper_model`, `created_at`, `updated_at`). Keeps S3 self-contained for pipeline reconstruction and avoids `boto3` `Decimal` handling in DynamoDB.
- **No:** Storing only the segment array in S3 and storing `language_probability`/`duration` as `Decimal` in DynamoDB.
- **Yes:** Fall back automatically to re-downloading and re-transcribing (logging a warning and overwriting S3/DynamoDB) if a `TRANSCRIPT` item exists in DynamoDB but its S3 object is missing or corrupt. Self-heals out-of-sync S3/DynamoDB state without manual intervention.
- **No:** Failing the job permanently when the cached S3 transcript is missing.
- **Yes:** Fail the job immediately (without calling the LLM) if saving the transcript to S3 or DynamoDB fails right after transcription. Prevents wasting LLM quota when AWS storage/credentials are broken and the final subtitle upload would fail anyway.
- **No:** Best-effort transcript caching that continues to the LLM on AWS errors.
- **Yes:** Store `whisper_model` (`settings.whisper_model_size`) as an informational attribute on `TRANSCRIPT` without automatic invalidation, and keep the HTTP API and extension untouched.
- **No:** Adding `force_retranscribe` API flags or automatic model-based cache invalidation in this spec.

---

## Risks

| Risk | Mitigation |
| --- | --- |
| Existing `.env` still points `DYNAMODB_TABLE_NAME` to the old `(video_id, language)` table after deployment | Update `DYNAMODB_TABLE_NAME` in local `.env` to the new `(PK, SK)` table; DynamoDB will immediately return `ValidationException` (surfaced as `503` and logged) if pointed at the wrong key schema. |
| `upload_transcript` succeeds in S3, then `save_transcript` fails in DynamoDB, leaving an unreferenced S3 transcript | `transcripts/{video_id}.json` is deterministic, so the next run cleanly overwrites the same S3 object and creates the DynamoDB record. |
| `get_transcript` fails due to transient DynamoDB error during `process_subtitle_job` | Handled by the existing top-level `except Exception` in `pipeline.py`, which logs the traceback and attempts `mark_subtitle_failed`. |
| Changing `WHISPER_MODEL_SIZE` later (e.g., `small` to `medium`) still serves older cached transcripts | Recorded in `whisper_model` on `TRANSCRIPT` for visibility; manual deletion of the `TRANSCRIPT` item (or a future invalidation spec) triggers re-transcription. |

---

## What is **not** in this spec

- Data migration scripts from the old `(video_id, language)` DynamoDB table.
- HTTP API changes (`force_retranscribe` flag, transcript endpoints, or exposing `PK`/`SK`/`entity_type`) or browser extension changes.
- Automatic DynamoDB table creation or GSI definitions.
- Independent `processing`/`failed` states for `TRANSCRIPT` items.
- Automatic cache invalidation when `WHISPER_MODEL_SIZE` changes.
- Automated test suites (`pytest`).

Each of these belongs in its own spec when it lands.
