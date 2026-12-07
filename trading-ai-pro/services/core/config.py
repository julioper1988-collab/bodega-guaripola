from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", env_prefix="CORE_",
                                      env_parse_none_str="", populate_by_name=True)

    gateway_url: str = "http://127.0.0.1:8001"
    gateway_api_key: str = ""          # misma clave que GATEWAY_API_KEY del gateway
    demo_mode: bool = False            # datos FICTICIOS, siempre etiquetados como DEMO
    dashboard_token: str = ""          # temporal hasta Supabase Auth (Fase 9)
    symbols: str = "BTCUSDm"
    db_path: str = "data/signals.db"   # SQLite local (historial de señales); demo usa *_demo.db
    # IA (opcional). Sin clave: resumen automático sin IA.
    openai_api_key: str | None = Field(default=None, validation_alias=AliasChoices("OPENAI_API_KEY", "CORE_OPENAI_API_KEY"))
    openai_model: str | None = Field(default=None, validation_alias=AliasChoices("OPENAI_MODEL", "CORE_OPENAI_MODEL"))
    openai_base_url: str = "https://api.openai.com/v1"
    ai_min_interval_s: int = 300
    ai_max_calls_per_day: int = 100
    # Alertas (Fase 8). Secretos solo en .env.
    telegram_bot_token: str | None = Field(default=None, validation_alias=AliasChoices("TELEGRAM_BOT_TOKEN", "CORE_TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str | None = Field(default=None, validation_alias=AliasChoices("TELEGRAM_CHAT_ID", "CORE_TELEGRAM_CHAT_ID"))
    vapid_subject: str = "mailto:admin@example.invalid"   # contacto para Web Push (poner uno real)
    watcher_enabled: bool = True
    # Noticias (preparación): archivo JSON opcional + calendario manual
    news_file: str = "data/news_calendar.json"
    news_before_min: int = 30
    news_after_min: int = 15
    env: str = Field("dev", pattern="^(dev|test|prod)$")   # separación de entornos (Fase 9)
    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def symbol_list(self) -> list[str]:
        return [s.strip() for s in self.symbols.split(",") if s.strip()]
