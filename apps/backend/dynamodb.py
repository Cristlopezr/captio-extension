from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from config import settings


def _get_table():
    dynamodb = boto3.resource("dynamodb")
    return dynamodb.Table(settings.dynamodb_table_name)


def _normalize_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "video_id": item["video_id"],
        "language": item["language"],
        "status": item["status"],
        "s3_key": item.get("s3_key"),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }


def get_subtitle(video_id: str, language: str = "es") -> dict[str, Any] | None:
    table = _get_table()
    response = table.get_item(Key={"video_id": video_id, "language": language})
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
    new_item: dict[str, Any] = {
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
            ConditionExpression="attribute_not_exists(video_id) AND attribute_not_exists(#lang)",
            ExpressionAttributeNames={"#lang": "language"},
        )
        return new_item, True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise

    try:
        response = table.update_item(
            Key={"video_id": video_id, "language": language},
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
            Key={"video_id": video_id, "language": language},
            UpdateExpression="SET #st = :failed, updated_at = :now",
            ConditionExpression="attribute_exists(video_id) AND attribute_exists(#lang)",
            ExpressionAttributeNames={
                "#st": "status",
                "#lang": "language",
            },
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
            Key={"video_id": video_id, "language": language},
            UpdateExpression="SET #st = :completed, s3_key = :s3_key, updated_at = :now",
            ConditionExpression="attribute_exists(video_id) AND attribute_exists(#lang)",
            ExpressionAttributeNames={
                "#st": "status",
                "#lang": "language",
            },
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
