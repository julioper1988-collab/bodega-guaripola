"""Auditoría (Fase 9): toda petición que modifica estado queda registrada (método, ruta, resultado, IP)."""
from __future__ import annotations

import sqlite3
import threading
import time


class AuditLog:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute("create table if not exists audit (time integer not null, method text not null, "
                            "path text not null, status integer not null, ip text not null)")

    def log(self, method: str, path: str, status: int, ip: str) -> None:
        with self.lock, self.db:
            self.db.execute("insert into audit values (?,?,?,?,?)", (int(time.time() * 1000), method, path[:300],
                                                                     status, ip[:64]))

    def list(self, limit: int = 200) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select time, method, path, status, ip from audit order by time desc limit ?",
                                   (limit,)).fetchall()
        return [dict(zip(("time", "method", "path", "status", "ip"), r)) for r in rows]
