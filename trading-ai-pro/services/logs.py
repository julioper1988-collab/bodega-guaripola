"""Logs con rotación (Fase 9). Se configura solo al arrancar el servicio (no al importar en tests)."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

FMT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(name: str, log_dir: str | None = None, max_mb: int = 10, backups: int = 10) -> None:
    root = logging.getLogger()
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter(FMT))
        root.addHandler(sh)
    d = Path(log_dir or os.environ.get("LOG_DIR", "logs"))
    path = d / f"{name}.log"
    if any(isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == path.resolve() for h in root.handlers):
        return
    d.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(path, maxBytes=max_mb * 1024 * 1024, backupCount=backups, encoding="utf-8")
    fh.setFormatter(logging.Formatter(FMT))
    root.addHandler(fh)
