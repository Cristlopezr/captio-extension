from concurrent.futures import Future, ThreadPoolExecutor
import logging
from pathlib import Path
import tempfile

from audio import download_audio
from dynamodb import mark_subtitle_failed
from transcriber import transcribe_audio

logger = logging.getLogger(__name__)

_SAMPLE_SEGMENT_COUNT = 3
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


def process_subtitle_job(video_id: str, language: str) -> None:
    """Download YouTube audio and transcribe it on GPU, marking DynamoDB failed on error."""
    logger.info("Starting subtitle job for %s (%s)", video_id, language)
    try:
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
