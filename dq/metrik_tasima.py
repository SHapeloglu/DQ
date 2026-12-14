"""
metrik_tasima.py — SQLite metrik geçmişini PostgreSQL (dwh_health_log.dq_metrics) tablosuna kopyalar.

Güvenli tasarım:
- Varsayılan KURU ÇALIŞMA: yalnız kaç satır taşınacağını sayar, hiçbir şey yazmaz.
- Yazma yalnız `uygula=True` ile yapılır.
- Idempotent: aynı (name, run_at, value) satırı hedefte zaten varsa atlanır; betik tekrar çalıştırılabilir.
- SQLite kaynağı salt okunur açılır (mode=ro).
- DSN ve parola bu dosyada okunmaz/yazılmaz; çağıran DSN'i verir.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

BATCH = 500


@dataclass
class TasimaSonucu:
    kaynak_satir: int
    zaten_var: int
    tasindi: int
    uygulandi: bool


def _zaman(deger: str) -> datetime:
    """SQLite'taki ISO metnini TIMESTAMPTZ için aware datetime'a çevirir. Saat dilimi yoksa UTC kabul edilir."""
    dt = datetime.fromisoformat(deger)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def kaynak_satirlari(sqlite_yolu: str | Path):
    """SQLite metrics tablosunu salt okunur açıp (id, name, value, run_at) satırlarını verir."""
    uri = f"file:{Path(sqlite_yolu)}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        for satir in conn.execute("SELECT id, name, value, run_at FROM metrics ORDER BY id"):
            yield satir
    finally:
        conn.close()


def _hedefte_var_mi_sorgusu() -> str:
    return (
        "SELECT 1 FROM dwh_health_log.dq_metrics "
        "WHERE name = %s AND run_at = %s AND value IS NOT DISTINCT FROM %s LIMIT 1"
    )


def tasi(sqlite_yolu: str | Path, pg_conn, uygula: bool = False) -> TasimaSonucu:
    """
    SQLite geçmişini PostgreSQL'e taşır.
    `pg_conn` açık bir psycopg2 bağlantısıdır; şema ve tablo önceden var olmalıdır (MetricStore(backend="postgres") oluşturur).
    `uygula=False` ise hiçbir satır yazılmaz; yalnız sayımlar döner.
    """
    kaynak = 0
    var = 0
    tasinan = 0
    bekleyen: list[tuple] = []

    def _yaz(parti):
        nonlocal tasinan
        if not parti or not uygula:
            return
        with pg_conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO dwh_health_log.dq_metrics (name, value, run_at) VALUES (%s, %s, %s)",
                parti,
            )
        tasinan += len(parti)

    with pg_conn.cursor() as cur:
        for _id, name, value, run_at in kaynak_satirlari(sqlite_yolu):
            kaynak += 1
            ts = _zaman(run_at)
            cur.execute(_hedefte_var_mi_sorgusu(), (name, ts, value))
            if cur.fetchone():
                var += 1
                continue
            bekleyen.append((name, value, ts))
            if len(bekleyen) >= BATCH:
                _yaz(bekleyen)
                bekleyen = []
    _yaz(bekleyen)
    if uygula:
        pg_conn.commit()

    # Kuru çalıştırmada "taşınacak" sayısı = kaynak - zaten var.
    tasinacak = tasinan if uygula else kaynak - var
    return TasimaSonucu(kaynak_satir=kaynak, zaten_var=var, tasindi=tasinacak, uygulandi=uygula)
