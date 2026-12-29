from concurrent.futures import Future, ThreadPoolExecutor
import json
import logging
from pathlib import Path
import tempfile

from botocore.exceptions import BotoCoreError, ClientError

from audio import download_audio
from config import settings
from dynamodb import (
    get_transcript,
    mark_subtitle_completed,
    mark_subtitle_failed,
    save_transcript,
)
from storage import download_transcript, upload_subtitles, upload_transcript
from transcriber import TranscriptionResult, transcribe_audio
from translator import SubtitleCue, get_translator

logger = logging.getLogger(__name__)

_SAMPLE_SEGMENT_COUNT = 3
_SKIP_TRANSLATION_MIN_PROBABILITY = 0.85
_executor: ThreadPoolExecutor | None = None


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="subtitle-worker",
        )
    return _executor


def enqueue_subtitle_job(video_id: str, language: str) -> Future[None]:
    """Submit a subtitle job to the single-worker FIFO GPU queue."""
    executor = _get_executor()
    logger.info("Enqueued subtitle job for %s (%s)", video_id, language)
    return executor.submit(process_subtitle_job, video_id, language)


def shutdown_pipeline() -> None:
    """Shut down the background worker executor."""
    global _executor
    if _executor is not None:
        logger.info("Shutting down subtitle pipeline executor")
        _executor.shutdown(wait=False, cancel_futures=True)
        _executor = None


def _get_or_create_transcript(video_id: str, language: str) -> TranscriptionResult:
    """Return a cached S3 transcript when available, or transcribe and cache it."""
    cached = get_transcript(video_id)
    if cached is not None:
        cached_s3_key = cached.get("s3_key")
        if isinstance(cached_s3_key, str) and cached_s3_key.strip():
            try:
                result = download_transcript(cached_s3_key)
                logger.info(
                    "Transcript cache hit for %s (%s): s3_key=%s, detected_language=%s "
                    "(p=%.2f), duration=%.2fs, segments=%d",
                    video_id,
                    language,
                    cached_s3_key,
                    result.language,
                    result.language_probability,
                    result.duration,
                    len(result.segments),
                )
                return result
            except (
                ClientError,
                BotoCoreError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                ValueError,
            ) as exc:
                logger.warning(
                    "Failed to load cached transcript for %s (%s) from %s (%s); "
                    "falling back to fresh transcription",
                    video_id,
                    language,
                    cached_s3_key,
                    exc,
                )
        else:
            logger.warning(
                "Cached transcript record for %s (%s) has missing or empty s3_key; "
                "falling back to fresh transcription",
                video_id,
                language,
            )

    with tempfile.TemporaryDirectory(prefix=f"captio-{video_id}-") as tmp_dir:
        logger.info("Downloading audio for %s", video_id)
        audio_path = download_audio(video_id, Path(tmp_dir))
        logger.info("Downloaded audio for %s (%s)", video_id, audio_path.name)

        result = transcribe_audio(audio_path)

    sample = [
        f"[{seg.start:.2f}s-{seg.end:.2f}s] {seg.text}"
        for seg in result.segments[:_SAMPLE_SEGMENT_COUNT]
    ]
    logger.info(
        "Completed transcription for %s (%s): detected_language=%s (p=%.2f), "
        "duration=%.2fs, segments=%d, sample=%s",
        video_id,
        language,
        result.language,
        result.language_probability,
        result.duration,
        len(result.segments),
        sample,
    )

    if not result.segments:
        raise ValueError(
            f"Transcription produced zero segments for {video_id} ({language})"
        )

    transcript_s3_key = upload_transcript(video_id=video_id, result=result)
    save_transcript(
        video_id=video_id,
        detected_language=result.language,
        s3_key=transcript_s3_key,
        whisper_model=settings.whisper_model_size,
    )
    logger.info(
        "Saved transcript cache for %s (%s): s3_key=%s, whisper_model=%s",
        video_id,
        language,
        transcript_s3_key,
        settings.whisper_model_size,
    )
    return result


def process_subtitle_job(video_id: str, language: str) -> None:
    """Download, transcribe, translate, upload to S3, and update DynamoDB status."""
    logger.info("Starting subtitle job for %s (%s)", video_id, language)
    try:
        result = _get_or_create_transcript(video_id, language)

        translation_skipped = (
            result.language == language
            and result.language_probability >= _SKIP_TRANSLATION_MIN_PROBABILITY
        )
        if translation_skipped:
            logger.info(
                "Skipping LLM translation for %s (%s): detected_language=%s (p=%.2f)",
                video_id,
                language,
                result.language,
                result.language_probability,
            )
            cues = [
                SubtitleCue(start=seg.start, end=seg.end, text=seg.text)
                for seg in result.segments
            ]
        else:
            translator = get_translator()
            cues = translator.translate(
                segments=result.segments,
                source_language=result.language,
                target_language=language,
            )

        s3_key = upload_subtitles(video_id=video_id, language=language, cues=cues)
        completed = mark_subtitle_completed(
            video_id=video_id,
            language=language,
            s3_key=s3_key,
        )
        if completed is None:
            raise RuntimeError(
                f"Could not mark {video_id} ({language}) as completed: "
                "DynamoDB record not found"
            )

        logger.info(
            "Completed subtitle job for %s (%s): segments=%d, s3_key=%s, "
            "translation_skipped=%s",
            video_id,
            language,
            len(cues),
            s3_key,
            translation_skipped,
        )
    except Exception:
        logger.exception("Subtitle pipeline failed for %s (%s)", video_id, language)
        try:
            updated = mark_subtitle_failed(video_id=video_id, language=language)
            if updated is None:
                logger.warning(
                    "Could not mark %s (%s) as failed: DynamoDB record not found",
                    video_id,
                    language,
                )
            else:
                logger.info("Marked DynamoDB record %s (%s) as failed", video_id, language)
        except Exception:
            logger.exception(
                "Failed to update DynamoDB status to failed for %s (%s)",
                video_id,
                language,
            )
