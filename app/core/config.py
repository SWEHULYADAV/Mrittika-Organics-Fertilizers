from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Mrittika Organics"
    app_env: str = "development"
    app_debug: bool = False
    secret_key: str = "development-only-change-me"
    database_url: str = "sqlite:///./organic.db"
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_pool_timeout: int = 30
    database_ssl_require: bool = True
    public_base_url: str = "http://localhost:8000"
    default_locale: str = "en"
    supported_locales: str = "en,kn,te"
    allowed_hosts: str = "localhost,127.0.0.1,testserver"
    session_https_only: bool = False
    session_idle_seconds: int = 28_800
    session_absolute_seconds: int = 86_400
    trust_proxy_headers: bool = False
    ai_assistant_enabled: bool = False
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_model: str = ""
    local_demo_mode: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = "Mrittika Organics"
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    # Brevo HTTPS API (api-key from SMTP & API -> API Keys). Preferred on hosts
    # that block outbound SMTP ports (e.g. Render free); when set, OTP mail
    # goes over HTTPS instead of SMTP.
    brevo_api_key: str = ""
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    google_oauth_redirect_uri: str = ""
    microsoft_oauth_client_id: str = ""
    microsoft_oauth_client_secret: str = ""
    microsoft_oauth_redirect_uri: str = ""
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "product-media"
    mfa_encryption_key: str = ""
    first_run_admin_email: str = "admin"
    first_run_admin_password: str = "admin#pass"
    # One-time production bootstrap (for hosts without shell access, e.g. free
    # tiers): when set AND no admin exists yet, the app creates this super_admin
    # once at startup, then never touches it again. Remove both vars afterwards.
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    # One-time password RECOVERY (forgotten password, no shell): when "true" and
    # both BOOTSTRAP_ADMIN_* above are set, the matching admin's password is
    # reset on next boot. Delete/blank this var right after logging in.
    bootstrap_admin_reset: str = ""
    media_dir: Path = Path("./var/media")
    max_upload_bytes: int = 5 * 1024 * 1024
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    @field_validator("app_env")
    @classmethod
    def validate_env(cls, value: str) -> str:
        allowed = {"development", "test", "production"}
        if value not in allowed:
            raise ValueError(f"APP_ENV must be one of {sorted(allowed)}")
        return value

    @model_validator(mode="after")
    def production_safety(self) -> Settings:
        if self.app_env == "production":
            if self.app_debug:
                raise ValueError("APP_DEBUG must be disabled in production (it leaks stack traces and source)")
            if self.secret_key in {"development-only-change-me", "change-me"} or len(self.secret_key) < 32:
                raise ValueError("A strong SECRET_KEY is required in production")
            if self.database_url.startswith("sqlite"):
                raise ValueError("Production requires PostgreSQL")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("Production PUBLIC_BASE_URL must use HTTPS")
            if not self.session_https_only:
                raise ValueError("SESSION_HTTPS_ONLY must be enabled in production")
            if self.local_demo_mode:
                raise ValueError("LOCAL_DEMO_MODE must be disabled in production")
            if self.allowed_hosts.strip() == "localhost,127.0.0.1,testserver":
                raise ValueError(
                    "ALLOWED_HOSTS must list your real domain(s) in production "
                    "(the default rejects every public request)"
                )
        return self

    @field_validator("session_idle_seconds", "session_absolute_seconds")
    @classmethod
    def validate_session_lifetime(cls, value: int) -> int:
        if value < 300 or value > 2_592_000:
            raise ValueError("Session lifetime must be between 5 minutes and 30 days")
        return value

    @field_validator("database_pool_size", "database_max_overflow", "database_pool_timeout")
    @classmethod
    def validate_database_pool(cls, value: int) -> int:
        if value < 0 or value > 100:
            raise ValueError("Database pool settings must be between 0 and 100")
        return value

    @model_validator(mode="after")
    def validate_session_windows(self) -> Settings:
        if self.session_absolute_seconds < self.session_idle_seconds:
            raise ValueError("SESSION_ABSOLUTE_SECONDS must be at least SESSION_IDLE_SECONDS")
        return self

    @model_validator(mode="after")
    def validate_provider_configuration(self) -> Settings:
        if self.smtp_use_ssl and self.smtp_use_tls:
            raise ValueError("Enable only one of SMTP_USE_SSL or SMTP_USE_TLS")
        if self.smtp_port < 1 or self.smtp_port > 65_535:
            raise ValueError("SMTP_PORT is invalid")
        if self.supabase_url and not self.supabase_url.startswith("https://"):
            raise ValueError("SUPABASE_URL must use HTTPS")
        return self

    @property
    def locales(self) -> tuple[str, ...]:
        return tuple(x.strip() for x in self.supported_locales.split(",") if x.strip())

    @property
    def hosts(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @property
    def expose_api_docs(self) -> bool:
        return self.app_env != "production"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    return settings
