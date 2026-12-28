from dataclasses import dataclass
import json
import logging
import time
from typing import Any, Protocol

from openai import APIStatusError, OpenAI, OpenAIError

from config import settings
from transcriber import TranscriptSegment

logger = logging.getLogger(__name__)

_MAX_CHUNK_RETRIES = 2
_INITIAL_RETRY_BACKOFF_SECONDS = 2.0
_translator: "SubtitleTranslator | None" = None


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


class TranslationValidationError(ValueError):
    """Raised when an LLM chunk response fails JSON or index/count validation."""


def _chunk_segments(
    segments: list[TranscriptSegment],
    chunk_size: int,
) -> list[list[TranscriptSegment]]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be at least 1")
    return [
        segments[start : start + chunk_size]
        for start in range(0, len(segments), chunk_size)
    ]


def _extract_previous_context(
    previous_translated_texts: list[str],
    max_lines: int,
) -> list[str]:
    if max_lines <= 0 or not previous_translated_texts:
        return []
    return previous_translated_texts[-max_lines:]


def _build_chunk_payload(
    chunk: list[TranscriptSegment],
    previous_context: list[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if previous_context:
        payload["context_previous_lines"] = previous_context
    payload["segments"] = [
        {"i": index, "text": segment.text}
        for index, segment in enumerate(chunk)
    ]
    return payload


def _parse_and_validate_chunk_response(
    raw_content: str,
    chunk: list[TranscriptSegment],
) -> list[str]:
    try:
        data = json.loads(raw_content)
    except json.JSONDecodeError as exc:
        raise TranslationValidationError(f"LLM returned invalid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise TranslationValidationError("LLM response must be a JSON object")

    raw_segments = data.get("segments")
    if not isinstance(raw_segments, list):
        raise TranslationValidationError("LLM response missing 'segments' list")

    expected_count = len(chunk)
    if len(raw_segments) != expected_count:
        raise TranslationValidationError(
            f"Expected {expected_count} segments, got {len(raw_segments)}"
        )

    translated_by_index: dict[int, str] = {}
    for entry in raw_segments:
        if not isinstance(entry, dict):
            raise TranslationValidationError("Each segment entry must be a JSON object")

        index = entry.get("i")
        if not isinstance(index, int) or isinstance(index, bool):
            raise TranslationValidationError(f"Invalid segment index: {index!r}")
        if index < 0 or index >= expected_count:
            raise TranslationValidationError(
                f"Segment index {index} out of range 0..{expected_count - 1}"
            )
        if index in translated_by_index:
            raise TranslationValidationError(f"Duplicate segment index: {index}")

        text = entry.get("text")
        if not isinstance(text, str):
            raise TranslationValidationError(
                f"Segment {index} text must be a string, got {type(text).__name__}"
            )
        cleaned = text.strip()
        if chunk[index].text.strip() and not cleaned:
            raise TranslationValidationError(
                f"Segment {index} returned empty text for non-empty input"
            )

        translated_by_index[index] = cleaned

    return [translated_by_index[index] for index in range(expected_count)]


def _build_system_prompt(source_language: str, target_language: str) -> str:
    return (
        f"You are a professional subtitle translator. Translate each subtitle segment "
        f"from '{source_language}' into natural, concise '{target_language}'. "
        "Input is a JSON object with a 'segments' array of {\"i\": int, \"text\": str} items, "
        "and optionally a 'context_previous_lines' array containing already-translated lines "
        "from the previous chunk for read-only continuity (do not include context lines in the output). "
        "Return ONLY a JSON object with a 'segments' array containing every input index 'i' "
        "exactly once with its translated 'text'. Do not merge, split, skip, or reorder segments."
    )


class OpenAICompatibleTranslator:
    """SubtitleTranslator backed by an OpenAI-compatible chat completions endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        chunk_size: int,
        context_lines: int,
        timeout_seconds: float,
    ) -> None:
        self._client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=0,
        )
        self._model = model
        self._chunk_size = chunk_size
        self._context_lines = context_lines

    def _translate_chunk(
        self,
        chunk: list[TranscriptSegment],
        previous_context: list[str],
        source_language: str,
        target_language: str,
        chunk_number: int,
        total_chunks: int,
    ) -> list[str]:
        system_prompt = _build_system_prompt(source_language, target_language)
        user_payload = json.dumps(
            _build_chunk_payload(chunk, previous_context),
            ensure_ascii=False,
        )

        for attempt in range(_MAX_CHUNK_RETRIES + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self._model,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                )
                raw_content = (
                    response.choices[0].message.content
                    if response.choices and response.choices[0].message
                    else None
                )
                if not raw_content:
                    raise TranslationValidationError("LLM returned empty response content")

                return _parse_and_validate_chunk_response(raw_content, chunk)
            except (OpenAIError, TranslationValidationError) as exc:
                response_detail = (
                    f" | response_body={exc.response.text}"
                    if isinstance(exc, APIStatusError)
                    else ""
                )
                if attempt >= _MAX_CHUNK_RETRIES:
                    logger.error(
                        "LLM translation failed on chunk %d/%d after %d attempts: %s%s",
                        chunk_number,
                        total_chunks,
                        attempt + 1,
                        exc,
                        response_detail,
                    )
                    raise

                backoff = _INITIAL_RETRY_BACKOFF_SECONDS * (2**attempt)
                logger.warning(
                    "LLM translation error on chunk %d/%d (attempt %d/%d): %s%s. "
                    "Retrying in %.1fs",
                    chunk_number,
                    total_chunks,
                    attempt + 1,
                    _MAX_CHUNK_RETRIES + 1,
                    exc,
                    response_detail,
                    backoff,
                )
                time.sleep(backoff)

        raise RuntimeError("Unreachable retry loop termination")

    def translate(
        self,
        segments: list[TranscriptSegment],
        source_language: str,
        target_language: str,
    ) -> list[SubtitleCue]:
        if not segments:
            return []

        chunks = _chunk_segments(segments, self._chunk_size)
        total_chunks = len(chunks)
        cues: list[SubtitleCue] = []
        previous_translated: list[str] = []

        for chunk_number, chunk in enumerate(chunks, start=1):
            previous_context = _extract_previous_context(
                previous_translated,
                self._context_lines,
            )
            logger.info(
                "Translating chunk %d/%d (%d segments, %d context lines) %s -> %s",
                chunk_number,
                total_chunks,
                len(chunk),
                len(previous_context),
                source_language,
                target_language,
            )
            translated_texts = self._translate_chunk(
                chunk=chunk,
                previous_context=previous_context,
                source_language=source_language,
                target_language=target_language,
                chunk_number=chunk_number,
                total_chunks=total_chunks,
            )
            cues.extend(
                SubtitleCue(
                    start=segment.start,
                    end=segment.end,
                    text=translated_text,
                )
                for segment, translated_text in zip(chunk, translated_texts, strict=True)
            )
            previous_translated = translated_texts

        return cues


def get_translator() -> SubtitleTranslator:
    """Return the shared SubtitleTranslator instance configured from settings."""
    global _translator
    if _translator is None:
        _translator = OpenAICompatibleTranslator(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            chunk_size=settings.llm_chunk_size,
            context_lines=settings.llm_context_lines,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    return _translator
