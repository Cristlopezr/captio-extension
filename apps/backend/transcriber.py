from dataclasses import dataclass
import logging
from pathlib import Path

from faster_whisper import WhisperModel

from config import settings

logger = logging.getLogger(__name__)

_model: WhisperModel | None = None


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


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        logger.info(
            "Loading faster-whisper model (size=%s, device=%s, compute_type=%s)",
            settings.whisper_model_size,
            settings.whisper_device,
            settings.whisper_compute_type,
        )
        _model = WhisperModel(
            settings.whisper_model_size,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
        )
    return _model


def transcribe_audio(audio_path: Path) -> TranscriptionResult:
    """Transcribe an audio file using the shared faster-whisper GPU model."""
    model = _get_model()
    raw_segments, info = model.transcribe(
        str(audio_path),
        vad_filter=settings.whisper_vad_filter,
    )

    segments: list[TranscriptSegment] = []
    for seg in raw_segments:
        text = seg.text.strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start=float(seg.start),
                end=float(seg.end),
                text=text,
            )
        )

    return TranscriptionResult(
        language=info.language,
        language_probability=float(info.language_probability),
        duration=float(info.duration),
        segments=segments,
    )
