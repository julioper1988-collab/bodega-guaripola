TIMEFRAME_SECONDS: dict[str, int] = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


def tf_seconds(tf: str) -> int:
    try:
        return TIMEFRAME_SECONDS[tf]
    except KeyError:
        raise ValueError(f"Temporalidad no soportada: {tf}") from None


def mt5_constant(mt5, tf: str) -> int:
    tf_seconds(tf)
    return getattr(mt5, f"TIMEFRAME_{tf}")
