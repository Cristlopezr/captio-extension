from contextlib import asynccontextmanager
import logging

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from dynamodb import create_or_retry_subtitle, get_subtitle
from pipeline import enqueue_subtitle_job, shutdown_pipeline
from schemas import SubtitleCreateRequest, SubtitleResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    shutdown_pipeline()


app = FastAPI(title="Captio Backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=settings.cors_origin_regex,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/subtitles/{video_id}", response_model=SubtitleResponse)
def get_subtitle_status(
    video_id: str,
    language: str = Query(default="es", min_length=2, max_length=10),
) -> SubtitleResponse:
    try:
        record = get_subtitle(video_id=video_id, language=language)
    except (ClientError, BotoCoreError) as exc:
        logger.exception(
            "DynamoDB error while fetching subtitles for %s (%s)",
            video_id,
            language,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DynamoDB service error",
        ) from exc

    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subtitles not found",
        )

    return SubtitleResponse(**record)


@app.post(
    "/subtitles",
    response_model=SubtitleResponse,
    responses={
        status.HTTP_200_OK: {
            "model": SubtitleResponse,
            "description": "Existing processing or completed record",
        },
        status.HTTP_202_ACCEPTED: {
            "model": SubtitleResponse,
            "description": "Subtitle generation accepted",
        },
    },
)
def request_subtitle_generation(
    payload: SubtitleCreateRequest,
    response: Response,
) -> SubtitleResponse:
    try:
        record, created_or_retried = create_or_retry_subtitle(
            video_id=payload.video_id,
            language=payload.language,
        )
    except (ClientError, BotoCoreError) as exc:
        logger.exception(
            "DynamoDB error while creating/retrying subtitles for %s (%s)",
            payload.video_id,
            payload.language,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DynamoDB service error",
        ) from exc

    if created_or_retried:
        enqueue_subtitle_job(
            video_id=payload.video_id,
            language=payload.language,
        )
        response.status_code = status.HTTP_202_ACCEPTED
    else:
        response.status_code = status.HTTP_200_OK
    return SubtitleResponse(**record)
