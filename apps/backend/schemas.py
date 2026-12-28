from typing import Literal

from pydantic import BaseModel, Field

SubtitleStatus = Literal["processing", "completed", "failed"]


class SubtitleCreateRequest(BaseModel):
    video_id: str = Field(min_length=1, max_length=64)
    language: str = Field(default="es", min_length=2, max_length=10)


class SubtitleCueSchema(BaseModel):
    start: float
    end: float
    text: str


class SubtitleResponse(BaseModel):
    video_id: str
    language: str
    status: SubtitleStatus
    created_at: str
    updated_at: str
    cues: list[SubtitleCueSchema] | None = None
