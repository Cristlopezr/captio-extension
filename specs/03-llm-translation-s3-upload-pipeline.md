# SPEC 03 — Decoupled LLM Spanish translation, S3 upload, and DynamoDB completion

> **Status:** Implemented
> **Depends on:** SPEC 01, SPEC 02
> **Date:** 2026-12-28
> **Objective:** Extend the backend background pipeline to translate transcribed segments into Spanish in compact context-aware chunks through a decoupled OpenAI-compatible LLM provider (starting with Gemini), upload the resulting subtitle JSON to AWS S3, and mark the DynamoDB record as `completed` with its `s3_key`.

---

## Scope

**In:**

- Add the official `openai` Python SDK dependency to `apps/backend/pyproject.toml` and `apps/backend/uv.lock` (via Dockerized `uv add --no-sync openai`).
- Add required and optional S3 and LLM configuration settings with Pydantic `Field` validation to `apps/backend/config.py` and document them in `.env.example`:
  - Required: `s3_bucket_name: str = Field(min_length=1)` (`S3_BUCKET_NAME`), `llm_api_key: str = Field(min_length=1)` (`LLM_API_KEY`) so startup also fails if left empty in `.env`.
  - Optional with defaults: `llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"`, `llm_model: str = "gemini-3.5-flash-lite"`, `llm_chunk_size: int = Field(default=50, ge=1)`, `llm_context_lines: int = Field(default=3, ge=0)`, `llm_timeout_seconds: float = Field(default=60.0, gt=0)`.
- Create `apps/backend/translator.py` defining:
  - `SubtitleCue` dataclass (`start`, `end`, `text`).
  - `SubtitleTranslator` (`typing.Protocol`) as the decoupled translation interface consumed by `pipeline.py`.
  - `OpenAICompatibleTranslator` using the `openai` SDK pointed at `settings.llm_base_url`, translating segments into `target_language` (injected dynamically into the system prompt) in sequential chunks of `settings.llm_chunk_size` with compact index-only JSON (`[{"i": 0, "text": "..."}]`), passing the last `settings.llm_context_lines` **already translated** lines from the previous chunk as read-only context, enforcing structured JSON output, validating exact index/count correspondence, retrying a failed chunk up to 2 times on transient API/rate-limit/parse/validation errors, and reassembling cues with the original `start` and `end` timestamps.
  - A factory/singleton helper `get_translator() -> SubtitleTranslator`.
- Create `apps/backend/storage.py` using `boto3.client("s3")` to build the key `subtitles/{video_id}/{language}.json` and upload the final subtitle JSON (`ensure_ascii=False`, UTF-8, `ContentType="application/json; charset=utf-8"`) to the pre-existing `settings.s3_bucket_name` bucket.
- Add `mark_subtitle_completed(video_id: str, language: str, s3_key: str)` to `apps/backend/dynamodb.py` to atomically update `status = "completed"`, `s3_key = s3_key`, and `updated_at = <ISO-8601 UTC>` on an existing record without altering `created_at`.
- Update `apps/backend/pipeline.py` so `process_subtitle_job`:
  - Fails the job if transcription produces zero segments (`len(result.segments) == 0`).
  - Skips the LLM call and uses the transcribed segments directly when `result.language == language` and `result.language_probability >= 0.85`.
  - Otherwise translates segments via `get_translator()`.
  - Uploads the final subtitle JSON to S3 via `upload_subtitles(...)`.
  - Marks DynamoDB as `completed` with the returned `s3_key` via `mark_subtitle_completed(...)`.
  - Marks DynamoDB as `failed` on any unhandled error in transcription, translation (after chunk retries), S3 upload, or DynamoDB completion.

**Out of scope (for future specs):**

- Any changes to the HTTP API contract (`GET /subtitles/{video_id}`, `POST /subtitles`, `SubtitleResponse`) or exposing `s3_key` / presigned S3 URLs to clients.
- Any changes to the browser extension (`apps/extension`), including fetching subtitle JSON from S3 or rendering cues in the YouTube player.
- Automatic S3 bucket creation or AWS IAM/infrastructure provisioning.
- Additional non-OpenAI-compatible LLM SDKs or multi-provider routing factories (`LLM_PROVIDER`).
- Parallel/concurrent chunk translation requests (chunks are translated sequentially to preserve prior-chunk context and stay within free-tier rate limits).
- Caching intermediate transcripts, post-editing already-Spanish transcripts through the LLM, or fallback to untranslated text when a chunk fails.
- Automated test suites (`pytest`).

---

## Data model

This spec introduces no changes to the HTTP API contract (`apps/backend/schemas.py`) or DynamoDB table key schema from SPEC 01.

### Internal subtitle cue (`apps/backend/translator.py`)

```python
from dataclasses import dataclass
from typing import Protocol

from transcriber import TranscriptSegment


@dataclass(frozen=True)
class SubtitleCue:
    start: float
    end: float
    text: str


class SubtitleTranslator(Protocol):
    def translate(
        self,
        segments: list[TranscriptSegment],
        source_language: str,
        target_language: str,
    ) -> list[SubtitleCue]: ...
```

### Compact LLM chunk payload and response

To minimize token usage and prevent timestamp drift, timestamps are kept in Python and never sent to the LLM. Each chunk sends only relative indices and text, plus up to `llm_context_lines` read-only **already translated** lines from the previous chunk (omitted on the first chunk or when `llm_context_lines == 0`):

```json
{
  "context_previous_lines": [
    "Línea ya traducida 1 del bloque anterior",
    "Línea ya traducida 2 del bloque anterior"
  ],
  "segments": [
    { "i": 0, "text": "Hello everyone, welcome back." },
    { "i": 1, "text": "Today we are building a subtitle pipeline." }
  ]
}
```

Expected structured JSON response from the LLM (validated strictly against the input indices `0..len(chunk)-1`):

```json
{
  "segments": [
    { "i": 0, "text": "Hola a todos, bienvenidos de nuevo." },
    { "i": 1, "text": "Hoy vamos a construir un pipeline de subtítulos." }
  ]
}
```

### Final subtitle JSON in AWS S3

Object key: `subtitles/{video_id}/{language}.json`
Content-Type: `application/json; charset=utf-8`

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

### DynamoDB record after completion (`DYNAMODB_TABLE_NAME`)

```json
{
  "video_id": "40SLdQmvODM",
  "language": "es",
  "status": "completed",
  "s3_key": "subtitles/40SLdQmvODM/es.json",
  "created_at": "2026-12-28T20:00:00+00:00",
  "updated_at": "2026-12-28T20:01:42+00:00"
}
```

Conventions:

- `s3_key` is populated only when transitioning to `completed`; `created_at` is preserved and `updated_at` is updated to the current UTC ISO-8601 timestamp.
- `s3_key` remains internal to DynamoDB in this spec and is not added to `SubtitleResponse`.

---

## Implementation plan

1. **Add `openai` dependency and configuration:** Run `docker run --rm -v "${PWD}\apps\backend:/app" -w /app ghcr.io/astral-sh/uv:python3.11-bookworm-slim uv add --no-sync openai` to update `apps/backend/pyproject.toml` and `apps/backend/uv.lock`. Add `s3_bucket_name: str = Field(min_length=1)`, `llm_api_key: str = Field(min_length=1)`, `llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"`, `llm_model: str = "gemini-3.5-flash-lite"`, `llm_chunk_size: int = Field(default=50, ge=1)`, `llm_context_lines: int = Field(default=3, ge=0)`, and `llm_timeout_seconds: float = Field(default=60.0, gt=0)` to `Settings` in `apps/backend/config.py`, and document them in `.env.example`.
2. **DynamoDB completion helper:** Add `mark_subtitle_completed(video_id: str, language: str, s3_key: str) -> dict[str, Any] | None` in `apps/backend/dynamodb.py` using `table.update_item` with `ConditionExpression="attribute_exists(video_id) AND attribute_exists(#lang)"` to set `status = "completed"`, `s3_key = s3_key`, and `updated_at = now`.
3. **S3 storage module:** Create `apps/backend/storage.py` with `build_subtitle_s3_key(video_id: str, language: str) -> str` (`f"subtitles/{video_id}/{language}.json"`) and `upload_subtitles(video_id: str, language: str, cues: list[SubtitleCue]) -> str` that serializes cues as UTF-8 JSON (`json.dumps(..., ensure_ascii=False)`), uploads via `boto3.client("s3").put_object(...)` with `ContentType="application/json; charset=utf-8"`, and returns the `s3_key`.
4. **Decoupled LLM translator skeleton and chunking helpers:** Create `apps/backend/translator.py` with `SubtitleCue`, the `SubtitleTranslator` Protocol, chunk slicing, read-only extraction of the last `llm_context_lines` **already translated** lines from the previous chunk, and strict JSON response validation (ensuring exact count and exact index match `0..n-1` with non-empty string values where input was non-empty).
5. **OpenAI-compatible translator implementation:** Implement `OpenAICompatibleTranslator` and `get_translator()` in `apps/backend/translator.py` using `openai.OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url, timeout=settings.llm_timeout_seconds, max_retries=0)`. Call `chat.completions.create` with a concise subtitle translation system prompt parameterized dynamically by `target_language` (rather than hardcoding Spanish) and JSON response format (`response_format={"type": "json_object"}`), handle up to 2 retries per chunk with short exponential backoff on API/rate-limit/timeout/validation errors, and reassemble `SubtitleCue` objects preserving original `start`/`end` floats.
6. **Wire translation, S3 upload, and completion into pipeline:** Update `apps/backend/pipeline.py` so `process_subtitle_job` validates `result.segments` is non-empty, skips LLM when `result.language == language` and `result.language_probability >= 0.85`, translates via `get_translator()` otherwise, uploads cues via `upload_subtitles`, calls `mark_subtitle_completed` (raising `RuntimeError` if the record disappeared), and logs the completion summary (`video_id`, `language`, segment count, `s3_key`, and whether translation was skipped).

---

## Acceptance criteria

- [ ] `docker compose up --build` starts the backend cleanly when `S3_BUCKET_NAME` and `LLM_API_KEY` are set to non-empty values in `.env`, and fails fast at startup if either required variable is missing or empty, or if `LLM_CHUNK_SIZE < 1`, `LLM_CONTEXT_LINES < 0`, or `LLM_TIMEOUT_SECONDS <= 0`.
- [ ] `POST /subtitles` for a non-Spanish YouTube video (e.g., English) returns `202 Accepted`, downloads audio, transcribes on GPU, translates segments in compact chunks via Gemini's OpenAI-compatible endpoint, uploads the JSON to `s3://<S3_BUCKET_NAME>/subtitles/{video_id}/es.json`, and updates DynamoDB to `status: "completed"` with `s3_key: "subtitles/{video_id}/es.json"` and a newer `updated_at` (preserving `created_at`).
- [ ] The uploaded S3 object has `Content-Type: application/json; charset=utf-8`, valid UTF-8 Spanish characters (accents, `ñ`, `¿`, `¡` not escaped as `\uXXXX`), and is a JSON array whose length and `start`/`end` timestamps match the transcribed segments 1:1.
- [ ] `POST /subtitles` for a video detected as Spanish (`language == "es"` with `language_probability >= 0.85`) skips the LLM call (confirmed in container logs), uploads the transcribed segments to S3, and marks DynamoDB as `completed` with its `s3_key`.
- [ ] If a video produces zero transcribed segments, the pipeline logs the error, does not upload an empty file to S3, and marks the DynamoDB record as `status: "failed"`.
- [ ] If an LLM chunk call fails (e.g., invalid API key, rate limit, timeout, or invalid JSON/index mismatch), the translator retries that chunk up to 2 times and, if it still fails, aborts the job without uploading to S3 and marks the DynamoDB record as `status: "failed"`.
- [ ] If S3 upload fails (e.g., invalid bucket name or expired AWS credentials), the pipeline logs the traceback and marks the DynamoDB record as `status: "failed"`.
- [ ] `GET /subtitles/{video_id}?language=es` returns `200 OK` with `status: "completed"` using the unchanged SPEC 01 `SubtitleResponse` schema (without exposing `s3_key`).

---

## Decisions

- **Yes:** Use the official `openai` Python SDK pointed at Gemini's OpenAI-compatible endpoint (`https://generativelanguage.googleapis.com/v1beta/openai/`) with `gemini-3.5-flash-lite` as the default `LLM_MODEL`. It is faster (no reasoning enabled by default) and offers better free-tier rate limits for long videos, while any OpenAI-compatible provider (Gemini, OpenAI, Groq, OpenRouter, Ollama) can be swapped via `.env` without code changes.
- **No:** `httpx` raw HTTP client or the native `google-genai` SDK. Raw `httpx` duplicates client boilerplate; `google-genai` locks the first implementation to Gemini.
- **Yes:** Define a `SubtitleTranslator` Protocol alongside `OpenAICompatibleTranslator` in a flat `apps/backend/translator.py` module, and put S3 upload logic in a separate flat `apps/backend/storage.py`. Matches the flat-module convention of `apps/backend/` while keeping `pipeline.py` decoupled from the provider implementation.
- **No:** Creating a `translators/` subpackage or `LLM_PROVIDER` factory before a second non-OpenAI-compatible provider exists.
- **Yes:** Translate in sequential compact chunks (`LLM_CHUNK_SIZE=50`) sending only `{"i", "text"}` plus the last `LLM_CONTEXT_LINES=3` **already translated** lines from the previous chunk as read-only context, injecting `target_language` dynamically in the system prompt, and keeping `start`/`end` timestamps in Python. Reduces token cost, preserves tone/terminology continuity across chunk boundaries, prepares multi-language support, and eliminates timestamp corruption.
- **No:** Sending `start`/`end` timestamps to the LLM or translating chunks in parallel.
- **Yes:** Skip the LLM call when `faster-whisper` detects the target language (`result.language == language`) with `result.language_probability >= 0.85`, and mark the job as `failed` when transcription produces zero segments. Saves LLM quota on already-Spanish videos and prevents storing empty subtitle files.
- **No:** Always calling the LLM for Spanish videos or uploading `[]` as `completed`.
- **Yes:** Retry a failed chunk up to 2 times (handling both API/rate-limit errors and malformed/mismatched JSON output) and fail the entire job in DynamoDB if retries are exhausted. Gives resilience against transient Gemini free-tier errors without silently producing mixed-language subtitles.
- **No:** Falling back to untranslated source text for failed chunks.
- **Yes:** Require a pre-existing S3 bucket via `S3_BUCKET_NAME` and store files at `subtitles/{video_id}/{language}.json` with `ContentType="application/json; charset=utf-8"`. Matches `README.md` and the pre-existing-resource convention from SPEC 01.
- **No:** Auto-creating the S3 bucket or exposing `s3_key` / presigned URLs in the HTTP API in this spec; subtitle delivery to the extension belongs in SPEC 04.

---

## Risks

| Risk | Mitigation |
| --- | --- |
| Gemini free-tier rate limits (`429`) or transient timeouts on long videos with many chunks | Translate chunks sequentially, disable hidden SDK retries (`max_retries=0`) in favor of explicit per-chunk retry with backoff (up to 2 retries), and mark DynamoDB `failed` if exhausted so the user can retry later. |
| LLM drops, merges, or renumbers segments in a chunk response | Send compact integer indices `0..n-1` with JSON response mode and strictly validate that every expected index is present exactly once; trigger a chunk retry on any mismatch. |
| S3 upload succeeds but `mark_subtitle_completed` fails (e.g., transient AWS error), leaving an orphan S3 object | Log the full error and mark `failed` if possible; the S3 key `subtitles/{video_id}/{language}.json` is deterministic, so a subsequent retry cleanly overwrites the same object. |
| Missing S3 permissions (`s3:PutObject`) or non-existent bucket in the `captio` AWS profile | Document `S3_BUCKET_NAME` in `.env.example`; catch `boto3` errors in `pipeline.py`, log full details, and mark DynamoDB `failed`. |
| Very long videos causing the single-worker FIFO queue to stay busy for several minutes during sequential chunk translation | Acceptable for single-user local dev; configurable `LLM_CHUNK_SIZE` allows tuning fewer/larger chunks if needed. |

---

## What is **not** in this spec

- Exposing `s3_key`, presigned S3 URLs, or a subtitle download endpoint in FastAPI.
- Fetching subtitle JSON in `apps/extension` or rendering subtitle overlays on the YouTube player.
- Auto-creating AWS S3 buckets or managing AWS IAM policies.
- Non-OpenAI-compatible LLM SDK integrations or parallel chunk translation.
- Post-editing already-Spanish transcripts through the LLM or partial untranslated fallbacks.
- Automated test suites (`pytest`).

Each of these belongs in its own spec when it lands.
