"""Application configuration loaded from environment variables / .env."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PositiveInt, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_POSTGRES_URL = "postgresql://autoclipper:autoclipper@127.0.0.1:5432/autoclipper"


class Settings(BaseSettings):
    """Runtime settings for Auto-Clipper."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    cors_allow_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,http://10.7.0.1:3000,"
        "http://localhost:3001,http://127.0.0.1:3001,http://10.7.0.1:3001,"
        "http://localhost:3011,http://127.0.0.1:3011,http://10.7.0.1:3011,"
        "http://localhost:3012,http://127.0.0.1:3012,http://10.7.0.1:3012"
    )
    data_dir: Path = Path("data")
    jobs_dir: Path = Path("jobs")
    database_url: str = DEFAULT_POSTGRES_URL
    static_dir: Path = Path("static")

    # StorageAdapter configuration (local filesystem or Cloudflare R2 S3-compatible)
    storage_backend: Literal["local", "r2"] = "local"
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = ""
    r2_endpoint_url: str = ""
    output_retention_hours: int = 72
    r2_force_ipv4: bool = True
    r2_connect_timeout_sec: int = 5
    r2_read_timeout_sec: int = 60
    r2_min_part_size_bytes: int = 5 * 1024 * 1024
    media_playback_grant_ttl_sec: PositiveInt = 900
    media_download_grant_ttl_sec: PositiveInt = 300
    media_grant_secret: str = ""

    # PostgreSQL connection pool & multi-worker job lease configuration
    db_pool_min: int = 1
    db_pool_max: int = 10
    job_lease_ttl_sec: int = 120
    job_lease_heartbeat_sec: int = 30
    embedded_worker: bool = True
    worker_poll_interval_sec: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1.0
    sse_poll_interval_sec: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 0.5

    # ComputeAdapter configuration (local host or E2B Sandbox 1 Job = 1 Sandbox)
    compute_backend: Literal["local", "e2b"] = "local"
    e2b_api_key: str = ""
    e2b_template_id: str = "auto-clipper-worker"
    e2b_sandbox_timeout_sec: int = 900
    max_active_sandboxes: int = 18
    fetcher_execution_mode: Literal["auto", "sandbox", "vps"] = "auto"

    ytdlp_cookies_path: Path | None = None
    ytdlp_proxy: str = ""
    probe_timeout_sec: int = 25
    ingestor_timeout_sec: int = 180
    min_source_duration_sec: float = 10.0
    max_source_duration_sec: float = 10800.0
    transcriber_timeout_sec: int = 300
    gemini_llm_model: str = "gemini-flash-latest"
    curator_llm_chain: str = ""
    curator_attempt_timeout_sec: float = 25.0
    curator_retries_per_target: int = 1
    curator_max_clips: int = 5
    curator_min_clip_sec: float = 30.0
    curator_max_clip_sec: float = 75.0
    curator_max_prompt_chars: int = 250000
    curator_angle_preset: str = "auto_viral"
    curator_output_language: str = "auto"
    curator_custom_brief: str = ""
    curator_timeout_sec: int = 120
    openai_compat_api_key: str = ""
    openai_compat_base_url: str = ""
    openai_compat_model: str = ""
    clip_buffer_sec: float = 5.0
    clip_max_height: int = 1080
    clip_fetcher_timeout_sec: int = 300
    reframer_scene_threshold: float = 0.32
    reframer_min_shot_sec: float = 2.0
    reframer_deadzone: float = 0.06
    renderer_output_width: int = 720
    renderer_output_height: int = 1280
    renderer_crf: int = 23
    renderer_preset: str = "veryfast"
    renderer_threads: int = 2
    renderer_words_per_caption: int = 4
    renderer_fonts_dir: str = ""
    renderer_timeout_sec: int = 600

    # External AI / Cloud API keys
    deepgram_api_key: str = ""
    gemini_api_key: str = ""
    modal_token_id: str = ""
    modal_token_secret: str = ""

    credit_analysis_per_minute: PositiveInt = 7
    credit_render_720p: PositiveInt = 3
    credit_render_1080p: PositiveInt = 4

    @field_validator("credit_analysis_per_minute", "credit_render_720p", "credit_render_1080p", mode="before")
    @classmethod
    def validate_credit_rate(cls, value: object) -> int:
        if type(value) is int:
            return value
        if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
            return int(value)
        raise ValueError("Credit rate must be a positive integer")

    # First-party authentication & Google OAuth (PKCE)
    auth_session_ttl_days: int = 14
    auth_cookie_name: str = "kizoven_session"
    auth_hint_cookie_name: str = "kizoven_auth_hint"
    auth_cookie_domain: str = ""
    auth_cookie_secure: bool = False
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_app_base_url: str = "http://localhost:3011"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_oauth_redirect_uri: str = ""

    @field_validator("media_playback_grant_ttl_sec")
    @classmethod
    def validate_playback_grant_ttl(cls, ttl: int) -> int:
        if ttl < 2:
            raise ValueError("Playback grants must allow renewal before expiration")
        return ttl


def get_settings() -> Settings:
    """Return a fresh Settings instance from the current environment."""
    return Settings()
