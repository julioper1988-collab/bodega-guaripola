"""Módulo de noticias (preparación, Sección 14).

v1: calendario MANUAL (cargado por el usuario) + importación opcional de un JSON local.
No se generan ni se inventan noticias. Cada entrada se clasifica como dato confirmado,
rumor o interpretación, y conserva su fuente.
Los proveedores externos (calendario económico, RSS) se agregan implementando `NewsProvider`.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Protocol

KINDS = {"dato": "Dato confirmado", "rumor": "Rumor", "interpretacion": "Interpretación"}
IMPACTS = ("alto", "medio", "bajo")


class NewsProvider(Protocol):
    name: str

    def fetch(self) -> list[dict]: ...


class JsonFileProvider:
    """Lee una lista de eventos de un archivo JSON local editado por el usuario."""
    name = "archivo"

    def __init__(self, path: str):
        self.path = Path(path)

    def fetch(self) -> list[dict]:
        if not self.path.exists():
            return []
        items = json.loads(self.path.read_text(encoding="utf-8"))
        return [validate({**x, "source": x.get("source") or f"archivo {self.path.name}"}) for x in items]


def validate(x: dict) -> dict:
    t = int(x["time_utc"])
    if t > 10**11:
        t //= 1000
    if x.get("impact") not in IMPACTS:
        raise ValueError(f"impact debe ser {IMPACTS}")
    if x.get("kind") not in KINDS:
        raise ValueError(f"kind debe ser {tuple(KINDS)}")
    title = str(x.get("title", "")).strip()
    if not title:
        raise ValueError("title obligatorio")
    assets = [str(a).upper() for a in (x.get("assets") or ["*"])]
    return {"id": x.get("id") or str(uuid.uuid4()), "time_utc": t, "title": title[:200], "impact": x["impact"],
            "kind": x["kind"], "kind_label": KINDS[x["kind"]], "assets": assets,
            "source": str(x.get("source") or "manual")[:200], "url": str(x.get("url") or "")[:500]}


def applies(item: dict, symbol: str) -> bool:
    s = symbol.upper()
    return any(a == "*" or a in s for a in item["assets"])


class NewsService:
    def __init__(self, journal, providers: list | None = None, before_min: int = 30, after_min: int = 15,
                 clock=time.time):
        self.j = journal
        self.providers = providers or []
        self.before, self.after = before_min * 60, after_min * 60
        self.clock = clock

    def _manual(self) -> list[dict]:
        return (self.j.get_setting("news") or {}).get("items", [])

    def items(self) -> list[dict]:
        out = list(self._manual())
        for p in self.providers:
            try:
                out += p.fetch()
            except Exception as e:  # proveedor caído o archivo inválido: no inventar, solo informar
                out.append({"id": f"err-{p.name}", "time_utc": int(self.clock()), "title": f"Proveedor {p.name}: {e}",
                            "impact": "bajo", "kind": "dato", "kind_label": "Error de proveedor", "assets": [],
                            "source": p.name, "url": "", "error": True})
        return sorted(out, key=lambda x: x["time_utc"])

    def upcoming(self, symbol: str | None = None, hours: float = 48, past_hours: float = 6) -> list[dict]:
        now = self.clock()
        return [x for x in self.items() if now - past_hours * 3600 <= x["time_utc"] <= now + hours * 3600
                and (symbol is None or applies(x, symbol) or x.get("error"))]

    def add(self, x: dict) -> dict:
        item = validate({**x, "id": None})
        items = [i for i in self._manual() if i["time_utc"] > self.clock() - 30 * 86400] + [item]
        self.j.set_setting("news", {"items": items})
        return item

    def delete(self, nid: str) -> bool:
        items = self._manual()
        keep = [i for i in items if i["id"] != nid]
        self.j.set_setting("news", {"items": keep})
        return len(keep) != len(items)

    def active(self, symbol: str, now: float | None = None) -> list[dict]:
        """Eventos de impacto ALTO dentro de la ventana [-before, +after] respecto de ahora."""
        now = self.clock() if now is None else now
        return [x for x in self.items() if x["impact"] == "alto" and not x.get("error") and applies(x, symbol)
                and x["time_utc"] - self.before <= now <= x["time_utc"] + self.after]

    def warnings(self, symbol: str, now: float | None = None) -> list[str]:
        now = self.clock() if now is None else now
        out = []
        for x in self.active(symbol, now):
            m = round((x["time_utc"] - now) / 60)
            when = f"en {m} min" if m > 0 else f"hace {-m} min" if m < 0 else "ahora"
            out.append(f"Noticia de alto impacto {when}: {x['title']} ({x['kind_label']}, {x['source']})")
        return out
