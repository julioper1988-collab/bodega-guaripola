"""Copia de seguridad en caliente de las bases SQLite (API de backup de SQLite: consistente con el servicio corriendo).

Uso: python scripts/backup.py [--dest backups] [--keep 30]
No copia .env (contiene secretos): respáldelo aparte y cifrado.
"""
import argparse
import sqlite3
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--dest", default=str(root / "backups"))
ap.add_argument("--keep", type=int, default=30, help="copias a conservar por base")
ap.add_argument("--data", default=str(root / "data"))
a = ap.parse_args()
dest = Path(a.dest)
dest.mkdir(parents=True, exist_ok=True)
stamp = time.strftime("%Y%m%d-%H%M%S")
dbs = sorted(Path(a.data).glob("*.db"))
if not dbs:
    print(f"No hay bases en {a.data}")
    sys.exit(0)
ok = True
for db in dbs:
    out = dest / f"{db.stem}-{stamp}.db"
    try:
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        dst = sqlite3.connect(out)
        src.backup(dst)
        chk = dst.execute("pragma integrity_check").fetchone()[0]
        dst.close()
        src.close()
        if chk != "ok":
            raise RuntimeError(f"integrity_check: {chk}")
        print(f"OK {db.name} -> {out.name} ({out.stat().st_size // 1024} KB)")
    except Exception as e:
        ok = False
        print(f"ERROR {db.name}: {e}", file=sys.stderr)
        continue
    old = sorted(dest.glob(f"{db.stem}-*.db"))[:-a.keep]
    for f in old:
        f.unlink()
sys.exit(0 if ok else 1)
