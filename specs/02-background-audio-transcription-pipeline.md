# SPEC 02 — Background YouTube audio download and GPU transcription pipeline

> **Status:** Implemented
> **Depends on:** SPEC 01
> **Date:** 2026-12-28
> **Objective:** Execute YouTube audio download with `yt-dlp` and GPU speech transcription with `faster-whisper` asynchronously in a dedicated single-worker queue when `POST /subtitles` accepts a job, logging the transcription summary and marking the DynamoDB record as `failed` on any error.

---

## Scope

**In:**

- Add optional `faster-whisper` configuration settings with defaults in `apps/backend/config.py` (`whisper_model_size="small"`, `whisper_device="cuda"`, `whisper_compute_type="float16"`, `whisper_vad_filter=True`) and expose optional environment variable passthrough in `docker-compose.yml` and `.env.example`.
- Add `mark_subtitle_failed(video_id, language)` in `apps/backend/dynamodb.py` to update only `status` to `"failed"` and `updated_at` to the current UTC ISO-8601 timestamp without altering the SPEC 01 DynamoDB schema.
- Create `apps/backend/audio.py` to download the best available audio track (`format="bestaudio/best"`, no `ffmpeg` post-processing) for a YouTube `video_id` into a caller-provided temporary directory using `yt_dlp`.
- Create `apps/backend/transcriber.py` with a lazy-loaded singleton `WhisperModel` initialized on first use and a transcription function returning structured timestamped segments (`start`, `end`, `text`) plus detected language metadata, using `vad_filter`.
- Create `apps/backend/pipeline.py` owning a dedicated `ThreadPoolExecutor(max_workers=1)` (in-memory FIFO queue) that downloads audio into a `tempfile.TemporaryDirectory`, transcribes it on GPU, always deletes the temporary directory in `finally` (via context manager), logs a structured transcription summary on success while keeping DynamoDB in `processing`, and marks the DynamoDB record as `failed` on any exception.
- Update `apps/backend/main.py` to enqueue the background job from `POST /subtitles` only when `created_or_retried` is `True` (`202 Accepted`), and register a FastAPI `lifespan` handler to shut down the executor cleanly on application stop.

**Out of scope (for future specs):**

- LLM translation to Spanish and pluggable LLM provider abstraction.
- Uploading subtitle JSON files to AWS S3 or transitioning DynamoDB records to `status: "completed"`.
- Changes to `apps/extension` (HTTP contract and `SubtitleResponse` remain unchanged from SPEC 01).
- Persisting transcription JSON files or audio files to disk after a job finishes.
- Installing `ffmpeg` in `apps/backend/Dockerfile` or transcoding audio before transcription.
- Storing an `error_message` attribute in DynamoDB.
- Distributed task queues (Redis/Celery), job recovery after container restarts, video duration limits, or YouTube cookie/auth management.
- Automated test suites (`pytest`).

---

## Data model

This spec introduces no changes to the DynamoDB schema or HTTP API contract from SPEC 01. The backend uses two internal Python dataclasses in `apps/backend/transcriber.py` to represent transcription output in memory:

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptionResult:
    language: str
    language_probability: float
    duration: float
    segments: list[TranscriptSegment]
```

Conventions:

- `start` and `end`: timestamps in seconds (`float`), matching the cue format defined in `README.md`.
- `text`: trimmed segment text (`str`) produced by `faster-whisper` in the video's original spoken language.
- On error, `mark_subtitle_failed` updates only `status = "failed"` and `updated_at = <ISO-8601 UTC>` in DynamoDB; `created_at` and `s3_key` are preserved untouched.

---

## Implementation plan

1. **Whisper configuration:** Add `whisper_model_size: str = "small"`, `whisper_device: str = "cuda"`, `whisper_compute_type: str = "float16"`, and `whisper_vad_filter: bool = True` to `Settings` in `apps/backend/config.py`. Add optional passthrough defaults in `docker-compose.yml` and document them in `.env.example`.
2. **DynamoDB failure helper:** Add `mark_subtitle_failed(video_id: str, language: str = "es") -> dict[str, Any] | None` in `apps/backend/dynamodb.py` using `table.update_item` with `ConditionExpression="attribute_exists(video_id) AND attribute_exists(#lang)"` to set `status = "failed"` and `updated_at = now`.
3. **YouTube audio downloader:** Create `apps/backend/audio.py` with `download_audio(video_id: str, output_dir: Path) -> Path` using `yt_dlp.YoutubeDL` (`format: "bestaudio/best"`, `outtmpl: str(output_dir / "%(id)s.%(ext)s")`, `noplaylist: True`, `quiet: True`, `no_warnings: True`). Validate that the downloaded file exists before returning its `Path`.
4. **GPU transcriber module:** Create `apps/backend/transcriber.py` defining `TranscriptSegment`, `TranscriptionResult`, a lazy-loaded module-level `WhisperModel` singleton (`_get_model()`), and `transcribe_audio(audio_path: Path) -> TranscriptionResult` that iterates the generator into a list of `TranscriptSegment` items with `vad_filter=settings.whisper_vad_filter`.
5. **Background pipeline and FIFO executor:** Create `apps/backend/pipeline.py` with a dedicated `ThreadPoolExecutor(max_workers=1)`, `enqueue_subtitle_job(video_id: str, language: str)`, `shutdown_pipeline()`, and `process_subtitle_job(video_id: str, language: str)`. Inside `process_subtitle_job`, use `tempfile.TemporaryDirectory(prefix=f"captio-{video_id}-")` so temporary audio is always deleted, run `download_audio` then `transcribe_audio`, and log detected language, duration, segment count, and a sample of the first segments. Catch all exceptions, log the full traceback, and call `mark_subtitle_failed(video_id, language)` inside a guarded `try/except` block.
6. **Wire pipeline into FastAPI:** Update `apps/backend/main.py` to add a `lifespan` context manager that calls `shutdown_pipeline()` on shutdown, configure `logging` if needed so pipeline logs appear in container stdout, and call `enqueue_subtitle_job(payload.video_id, payload.language)` inside `POST /subtitles` only when `created_or_retried` is `True`.

---

## Acceptance criteria

- [ ] `docker compose up --build` starts the backend cleanly with the existing `.env` file (without requiring `WHISPER_*` variables to be set manually).
- [ ] `POST /subtitles` with a valid YouTube `video_id` returns `202 Accepted` immediately without waiting for audio download or transcription to finish.
- [ ] Container logs show the job starting, downloading audio via `yt-dlp`, loading the `faster-whisper` model (`small`, `cuda`, `float16`) on first execution, and logging the transcription summary (detected language, duration, segment count, and sample segments).
- [ ] After a successful transcription, `GET /subtitles/{video_id}?language=es` still returns `status: "processing"` (not `completed`) and no temporary audio files remain in `/tmp`.
- [ ] A second `POST /subtitles` for a different valid `video_id` reuses the already-loaded `WhisperModel` singleton without reloading it, and if two `202` jobs are submitted back-to-back they execute sequentially (FIFO) on the GPU.
- [ ] A duplicate `POST /subtitles` for a `video_id` already in `processing` or `completed` returns `200 OK` and does not enqueue a duplicate background job.
- [ ] `POST /subtitles` with an invalid or unavailable YouTube `video_id` returns `202 Accepted`, logs the error traceback in the background worker, removes any temporary directory, and updates the DynamoDB record to `status: "failed"` with a newer `updated_at` and unchanged `created_at`.
- [ ] After a record is marked `failed`, sending `POST /subtitles` again returns `202 Accepted`, resets the record to `status: "processing"`, and re-enqueues the background job.

---

## Decisions

- **Yes:** Use a dedicated `ThreadPoolExecutor(max_workers=1)` in `apps/backend/pipeline.py` instead of FastAPI `BackgroundTasks`. Guarantees FIFO serialization on a single NVIDIA GPU (avoiding VRAM OOM from concurrent transcriptions) without consuming FastAPI's default request threadpool.
- **No:** FastAPI `BackgroundTasks` or an external broker (Redis/Celery). `BackgroundTasks` shares FastAPI's threadpool and does not serialize jobs on its own; Celery/Redis is premature for single-node local GPU development.
- **Yes:** Lazy-load `WhisperModel` as an in-memory singleton with defaults `small`, `cuda`, `float16`, and `vad_filter=True`, all overridable via environment variables in `config.py`. Keeps container startup fast, avoids reloading weights per video, and reduces Whisper hallucinations on silent/musical segments.
- **No:** Pre-loading the model at FastAPI startup or reloading per job.
- **Yes:** Download audio with `yt-dlp` (`format="bestaudio/best"`) into `tempfile.TemporaryDirectory` without installing `ffmpeg`, relying on `faster-whisper`'s bundled PyAV decoder, and always clean up in `finally`/context manager.
- **No:** Installing `ffmpeg` in `Dockerfile` or persisting downloaded audio files on disk.
- **Yes:** On successful transcription, log a structured summary and keep DynamoDB in `status: "processing"` until LLM translation and S3 upload are implemented in future specs.
- **No:** Marking DynamoDB as `completed` with `s3_key: null` or writing local JSON files.
- **Yes:** On error, update only `status = "failed"` and `updated_at` in DynamoDB, keeping SPEC 01's schema and `SubtitleResponse` unchanged while logging the full traceback in the backend.
- **No:** Adding an `error_message` column to DynamoDB or modifying `apps/extension`.
- **Yes:** Organize backend code into flat modules (`audio.py`, `transcriber.py`, `pipeline.py`) matching the existing module style in `apps/backend/`.

---

## Risks

| Risk | Mitigation |
| --- | --- |
| Container restart or `uvicorn --reload` kills an in-flight job, leaving the DynamoDB record stuck in `processing` | Documented as a known limitation of the in-memory executor; job recovery/heartbeat belongs in a future spec. Avoid editing backend files while a transcription job is running in dev. |
| YouTube bot checks or format changes breaking `yt-dlp` downloads | Catch all `yt-dlp` exceptions in `pipeline.py`, log full details, and mark DynamoDB as `failed` so the user can retry later; keep `yt-dlp` updated via `uv`. |
| First-run model download from Hugging Face taking longer than expected | `docker-compose.yml` already mounts the persistent `huggingface-cache` volume at `/root/.cache/huggingface`, so weights are downloaded once and cached across restarts. |
| Audio stream container not decodable by PyAV without `ffmpeg` | `yt-dlp` `bestaudio/best` typically delivers WebM/Opus or M4A/AAC which PyAV decodes natively; if a video fails, the exception is caught and marked `failed`, and `ffmpeg` can be revisited if needed. |
| AWS session expiry while a long job is running prevents marking `failed` in DynamoDB | Wrap `mark_subtitle_failed` inside its own `try/except` in `pipeline.py` so the failure is logged clearly and the single worker thread stays healthy for future jobs. |

---

## What is **not** in this spec

- LLM translation of transcribed segments into Spanish.
- Uploading subtitle JSON files to AWS S3 and marking DynamoDB records as `completed`.
- Any changes to the browser extension (`apps/extension`).
- Saving audio or transcript JSON files persistently on disk.
- Installing `ffmpeg` in the backend Docker image.
- Adding an `error_message` attribute to DynamoDB or exposing error strings in the API.
- External job queues (Redis/Celery), crash recovery for stuck `processing` jobs, video duration limits, or YouTube cookie handling.
- Automated test suites (`pytest`).

Each of these belongs in its own spec when it lands.
