from functools import lru_cache

from pydantic import Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import sessionmaker


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    cors_origins: list[str] = []
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "medassist"
    postgres_user: str = "medassist"
    postgres_password: SecretStr = SecretStr("")
    minio_endpoint: str = "localhost:9000"
    minio_root_user: str = ""
    minio_root_password: SecretStr = SecretStr("")
    minio_secure: bool = False
    minio_bucket: str = "medassist-private"
    jwt_secret: SecretStr = SecretStr("")
    access_token_minutes: int = Field(default=30, ge=30, le=60)
    login_limit: int = Field(default=10, gt=0)
    upload_limit: int = Field(default=10, gt=0)
    search_limit: int = Field(default=60, gt=0)
    embeddings_url: HttpUrl | None = None
    embeddings_model: str = ""
    embeddings_api_key: SecretStr = SecretStr("")
    embeddings_timeout_seconds: float = Field(default=5, gt=0)
    qwen_enabled: bool = False
    qwen_url: HttpUrl | None = None
    qwen_model: str = ""
    qwen_api_key: SecretStr = SecretStr("")
    rate_window_seconds: int = Field(default=60, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def make_engine(settings: Settings) -> Engine:
    url = URL.create(
        "postgresql+psycopg", username=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        host=settings.postgres_host, port=settings.postgres_port, database=settings.postgres_db,
    )
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(settings: Settings) -> sessionmaker:
    return sessionmaker(make_engine(settings), expire_on_commit=False)
