from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    BOT_TOKEN: str
    ADMIN_IDS: str = ""
    NEWS_CHANNEL_ID: int = 0
    BACKUP_CHANNEL_ID: int = 0
    DATABASE_URL: str = "sqlite+aiosqlite:///./salam_war.db"
    REDIS_URL: str = "redis://localhost:6379/0"
    STARTING_COINS: int = 1000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def admin_ids_list(self) -> list[int]:
        return [int(x.strip()) for x in self.ADMIN_IDS.split(",") if x.strip()]


settings = Settings()