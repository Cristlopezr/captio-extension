from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from config import settings

_TRANSCRIPT_SK = "TRANSCRIPT"


def _get_table():
    dynamodb = boto3.resource("dynamodb")
    return dynamodb.Table(settings.dynamodb_table_name)


def _video_pk(video_id: str) -> str:
    return f"VIDEO#{video_id}"


def _subtitle_sk(language: str) -> str:
    return f"SUBTITLE#{language}"


def _normalize_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "video_id": item["video_id"],
        "language": item["language"],
        "status": item["status"],
        "s3_key": item.get("s3_key"),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }


def _normalize_transcript_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "video_id": item["video_id"],
        "detected_language": item["detected_language"],
        "s3_key": item.get("s3_key"),
        "whisper_model": item.get("whisper_model"),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }


def get_subtitle(video_id: str, language: str = "es") -> dict[str, Any] | None:
    table = _get_table()
    response = table.get_item(
        Key={"PK": _video_pk(video_id), "SK": _subtitle_sk(language)}
    )
    item = response.get("Item")
    if item is None:
        return None
    return _normalize_item(item)


def create_or_retry_subtitle(
    video_id: str,
    language: str = "es",
) -> tuple[dict[str, Any], bool]:
    """Create a new processing record or retry a failed one.

    Returns a tuple of (record, created_or_retried):
    - (record, True) when a new item is created or a failed item is reset to processing.
    - (record, False) when an existing processing/completed item is returned untouched.
    """
    table = _get_table()
    now = datetime.now(timezone.utc).isoformat()
    key = {"PK": _video_pk(video_id), "SK": _subtitle_sk(language)}
    new_item: dict[str, Any] = {
        **key,
        "entity_type": "SUBTITLE",
        "video_id": video_id,
        "language": language,
        "status": "processing",
        "s3_key": None,
        "created_at": now,
        "updated_at": now,
    }

    try:
        table.put_item(
            Item=new_item,
            ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)",
        )
        return _normalize_item(new_item), True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise

    try:
        response = table.update_item(
            Key=key,
            UpdateExpression="SET #st = :processing, updated_at = :now, s3_key = :s3_key",
            ConditionExpression="#st = :failed",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":processing": "processing",
                ":failed": "failed",
                ":now": now,
                ":s3_key": None,
            },
            ReturnValues="ALL_NEW",
        )
        return _normalize_item(response["Attributes"]), True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise

    existing = get_subtitle(video_id, language)
    if existing is None:
        raise RuntimeError(
            f"Subtitle record ({video_id}, {language}) disappeared during concurrent access"
        )
    return existing, False


def mark_subtitle_failed(
    video_id: str,
    language: str = "es",
) -> dict[str, Any] | None:
    """Mark an existing subtitle record as failed without altering created_at or s3_key."""
    table = _get_table()
    now = datetime.now(timezone.utc).isoformat()

    try:
        response = table.update_item(
            Key={"PK": _video_pk(video_id), "SK": _subtitle_sk(language)},
            UpdateExpression="SET #st = :failed, updated_at = :now",
            ConditionExpression="attribute_exists(PK) AND attribute_exists(SK)",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":failed": "failed",
                ":now": now,
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise

    return _normalize_item(response["Attributes"])


def mark_subtitle_completed(
    video_id: str,
    language: str,
    s3_key: str,
) -> dict[str, Any] | None:
    """Mark an existing subtitle record as completed with its S3 key, preserving created_at."""
    table = _get_table()
    now = datetime.now(timezone.utc).isoformat()

    try:
        response = table.update_item(
            Key={"PK": _video_pk(video_id), "SK": _subtitle_sk(language)},
            UpdateExpression="SET #st = :completed, s3_key = :s3_key, updated_at = :now",
            ConditionExpression="attribute_exists(PK) AND attribute_exists(SK)",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":completed": "completed",
                ":s3_key": s3_key,
                ":now": now,
            },
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise

    return _normalize_item(response["Attributes"])


def get_transcript(video_id: str) -> dict[str, Any] | None:
    """Fetch a cached transcript metadata record for a video."""
    table = _get_table()
    response = table.get_item(
        Key={"PK": _video_pk(video_id), "SK": _TRANSCRIPT_SK}
    )
    item = response.get("Item")
    if item is None:
        return None
    return _normalize_transcript_item(item)


def save_transcript(
    video_id: str,
    detected_language: str,
    s3_key: str,
    whisper_model: str,
) -> dict[str, Any]:
    """Upsert a transcript cache record, preserving created_at on overwrite."""
    table = _get_table()
    now = datetime.now(timezone.utc).isoformat()
    response = table.update_item(
        Key={"PK": _video_pk(video_id), "SK": _TRANSCRIPT_SK},
        UpdateExpression=(
            "SET entity_type = :entity_type, "
            "video_id = :video_id, "
            "detected_language = :detected_language, "
            "s3_key = :s3_key, "
            "whisper_model = :whisper_model, "
            "created_at = if_not_exists(created_at, :now), "
            "updated_at = :now"
        ),
        ExpressionAttributeValues={
            ":entity_type": "TRANSCRIPT",
            ":video_id": video_id,
            ":detected_language": detected_language,
            ":s3_key": s3_key,
            ":whisper_model": whisper_model,
            ":now": now,
        },
        ReturnValues="ALL_NEW",
    )
    return _normalize_transcript_item(response["Attributes"])
