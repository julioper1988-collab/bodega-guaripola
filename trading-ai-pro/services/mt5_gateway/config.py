from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore",
                                      env_parse_none_str="")  # vacío en .env = no definido

    # Terminal MT5. Si login/password/server están vacíos se usa la sesión ya abierta en el terminal.
    mt5_path: str | None = None
    mt5_login: int | None = None
    mt5_password: str | None = None
    mt5_server: str | None = None
    mt5_timeout_ms: int = 10_000

    symbols: str = "BTCUSDm"

    # Hora del servidor del bróker = UTC + offset. None => autodetectar con tick fresco.
    server_utc_offset_hours: float | None = None

    stale_tick_seconds: float = 30.0
    poll_interval_ms: int = 250
    reconnect_max_backoff_s: float = 30.0
    max_spread_points: float | None = None

    gateway_api_key: str | None = None
    host: str = "127.0.0.1"
    port: int = 8001

    @property
    def symbol_list(self) -> list[str]:
        return [s.strip() for s in self.symbols.split(",") if s.strip()]
