from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import boto3

from config import settings

if TYPE_CHECKING:
    from translator import SubtitleCue


def build_subtitle_s3_key(video_id: str, language: str) -> str:
    """Return the deterministic S3 object key for a video's subtitle JSON."""
    return f"subtitles/{video_id}/{language}.json"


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
