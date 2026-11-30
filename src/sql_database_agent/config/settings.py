from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # must use the asyncpg driver prefix
    database_url: str
    api_key_encryption_key: str  # Fernet key, used later for API keys and DB passwords


settings = Settings()