from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    REDIS_URL: str = "redis://redis:6379/0"
    API_V1_PREFIX: str = "/v1"
    PROJECT_NAME: str = "Currency & Exchange Microservice"
    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]
    CORS_ORIGIN_REGEX: str = r"^https:\/\/.*\.vercel\.app$"
    # No route authenticates with cookies or HTTP auth, so credentialed
    # cross-origin requests grant nothing; off by default (SEC-04).
    CORS_ALLOW_CREDENTIALS: bool = False
    # Comma-separated IPs / CIDRs of the reverse proxies in front of this API
    # (e.g. "10.0.0.0/8,172.16.0.0/12" for a private network, or the proxy's
    # published egress ranges). Forwarded client-IP headers are honoured ONLY
    # when the direct socket peer is in this list; otherwise the peer is the
    # rate-limit identity (SEC-03). Empty by default: safe but coarse behind a
    # proxy, because every client then shares the proxy's bucket.
    TRUSTED_PROXIES: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )


settings = Settings()
