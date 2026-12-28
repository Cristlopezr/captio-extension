from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    dynamodb_table_name: str
    cors_origin_regex: str
    s3_bucket_name: str = Field(min_length=1)
    llm_api_key: str = Field(min_length=1)
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_chunk_size: int = Field(default=50, ge=1)
    llm_context_lines: int = Field(default=3, ge=0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    whisper_model_size: str = "small"
    whisper_device: str = "cuda"
    whisper_compute_type: str = "float16"
    whisper_vad_filter: bool = True


settings = Settings()
