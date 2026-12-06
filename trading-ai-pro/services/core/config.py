from pydantic_settings import BaseSettings, SettingsConfigDict


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", env_prefix="CORE_")

    gateway_url: str = "http://127.0.0.1:8001"
    gateway_api_key: str = ""          # misma clave que GATEWAY_API_KEY del gateway
    demo_mode: bool = False            # datos FICTICIOS, siempre etiquetados como DEMO
    dashboard_token: str = ""          # temporal hasta Supabase Auth (Fase 9)
    symbols: str = "BTCUSDm"
    db_path: str = "data/signals.db"   # SQLite local (historial de señales); demo usa *_demo.db
    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def symbol_list(self) -> list[str]:
        return [s.strip() for s in self.symbols.split(",") if s.strip()]
