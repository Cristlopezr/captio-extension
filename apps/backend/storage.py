from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import boto3

from config import settings
from transcriber import TranscriptionResult, TranscriptSegment

if TYPE_CHECKING:
    from translator import SubtitleCue


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def build_subtitle_s3_key(video_id: str, language: str) -> str:
    """Return the deterministic S3 object key for a video's subtitle JSON."""
    return f"subtitles/{video_id}/{language}.json"


def build_transcript_s3_key(video_id: str) -> str:
    """Return the deterministic S3 object key for a video's transcript JSON."""
    return f"transcripts/{video_id}.json"


def upload_subtitles(
    video_id: str,
    language: str,
    cues: list[SubtitleCue],
) -> str:
    """Serialize subtitle cues to UTF-8 JSON and upload them to AWS S3."""
    s3_key = build_subtitle_s3_key(video_id, language)
    payload = [
        {
            "start": cue.start,
            "end": cue.end,
            "text": cue.text,
        }
        for cue in cues
    ]
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    s3_client = boto3.client("s3")
    s3_client.put_object(
        Bucket=settings.s3_bucket_name,
        Key=s3_key,
        Body=body,
        ContentType="application/json; charset=utf-8",
    )
    return s3_key


def download_subtitles(s3_key: str) -> list[dict[str, Any]]:
    """Download and parse the UTF-8 subtitle JSON cue array from AWS S3."""
    s3_client = boto3.client("s3")
    response = s3_client.get_object(
        Bucket=settings.s3_bucket_name,
        Key=s3_key,
    )
    raw_bytes = response["Body"].read()
    payload = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError(
            f"Expected subtitle JSON array at s3://{settings.s3_bucket_name}/{s3_key}"
        )
    return payload


def upload_transcript(video_id: str, result: TranscriptionResult) -> str:
    """Serialize a TranscriptionResult to UTF-8 JSON and upload it to AWS S3."""
    s3_key = build_transcript_s3_key(video_id)
    payload = {
        "language": result.language,
        "language_probability": result.language_probability,
        "duration": result.duration,
        "segments": [
            {
                "start": seg.start,
                "end": seg.end,
                "text": seg.text,
            }
            for seg in result.segments
        ],
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    s3_client = boto3.client("s3")
    s3_client.put_object(
        Bucket=settings.s3_bucket_name,
        Key=s3_key,
        Body=body,
        ContentType="application/json; charset=utf-8",
    )
    return s3_key


def download_transcript(s3_key: str) -> TranscriptionResult:
    """Download, parse, and validate a cached transcript JSON from AWS S3."""
    s3_client = boto3.client("s3")
    response = s3_client.get_object(
        Bucket=settings.s3_bucket_name,
        Key=s3_key,
    )
    raw_bytes = response["Body"].read()
    payload = json.loads(raw_bytes.decode("utf-8"))

    if not isinstance(payload, dict):
        raise ValueError(
            f"Expected transcript JSON object at s3://{settings.s3_bucket_name}/{s3_key}"
        )

    language = payload.get("language")
    language_probability = payload.get("language_probability")
    duration = payload.get("duration")
    raw_segments = payload.get("segments")

    if not isinstance(language, str) or not language.strip():
        raise ValueError(
            f"Invalid transcript 'language' at s3://{settings.s3_bucket_name}/{s3_key}"
        )
    if not _is_number(language_probability):
        raise ValueError(
            f"Invalid transcript 'language_probability' at s3://{settings.s3_bucket_name}/{s3_key}"
        )
    if not _is_number(duration):
        raise ValueError(
            f"Invalid transcript 'duration' at s3://{settings.s3_bucket_name}/{s3_key}"
        )
    if not isinstance(raw_segments, list) or not raw_segments:
        raise ValueError(
            f"Invalid or empty transcript 'segments' at s3://{settings.s3_bucket_name}/{s3_key}"
        )

    segments: list[TranscriptSegment] = []
    for index, seg in enumerate(raw_segments):
        if not isinstance(seg, dict):
            raise ValueError(
                f"Invalid transcript segment at index {index} in s3://{settings.s3_bucket_name}/{s3_key}"
            )
        start = seg.get("start")
        end = seg.get("end")
        text = seg.get("text")
        if not _is_number(start) or not _is_number(end) or not isinstance(text, str):
            raise ValueError(
                f"Malformed transcript segment fields at index {index} in s3://{settings.s3_bucket_name}/{s3_key}"
            )
        segments.append(
            TranscriptSegment(
                start=float(start),
                end=float(end),
                text=text,
            )
        )

    return TranscriptionResult(
        language=language,
        language_probability=float(language_probability),
        duration=float(duration),
        segments=segments,
    )
