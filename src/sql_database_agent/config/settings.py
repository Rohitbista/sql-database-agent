from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # must use the asyncpg driver prefix
    database_url: str
    api_key_encryption_key: str  # Fernet key, used later for API keys and DB passwords

    # --- auth ---
    jwt_secret_key: str = Field(min_length=32)  # e.g. `python -c "import secrets; print(secrets.token_urlsafe(48))"`
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    verification_token_ttl_hours: int = 24
    verification_resend_cooldown_seconds: int = 60
    password_reset_token_ttl_minutes: int = 30

    # --- email (Brevo). Leave brevo_api_key empty in dev: tokens are logged instead ---
    brevo_api_key: str = ""
    brevo_sender_email: str = ""
    brevo_sender_name: str = "SQL Database Agent"

    # --- frontend links used inside emails ---
    frontend_base_url: str = ""   # e.g. https://user.github.io
    frontend_path: str = ""       # e.g. "repo" (optional)
    cors_origins: list[str] = []  # JSON in .env: ["http://localhost:5173"]

    # --- saved databases ---
    # False (default) blocks hosts that resolve to private/loopback/link-local IPs (SSRF protection).
    # Set True in local dev if you want to connect to a database on localhost / your LAN.
    allow_private_db_hosts: bool = False

settings = Settings()