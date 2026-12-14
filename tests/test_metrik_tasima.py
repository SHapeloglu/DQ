"""dq/metrik_tasima.py için testler (PostgreSQL yerine sahte bağlantı kullanılır)."""
import sqlite3
from unittest.mock import MagicMock

import pytest

from dq.metrik_tasima import tasi, _zaman


def _kaynak(tmp_path, satirlar):
    yol = tmp_path / "dq_metrics.db"
    c = sqlite3.connect(str(yol))
    c.execute("CREATE TABLE metrics (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, value REAL, run_at TEXT NOT NULL)")
    c.executemany("INSERT INTO metrics (name, value, run_at) VALUES (?, ?, ?)", satirlar)
    c.commit()
    c.close()
    return yol


def _pg(var_olanlar=()):
    """Hedefte `var_olanlar` (name, ts, value) kümesini bulan sahte psycopg2 bağlantısı."""
    cur = MagicMock()
    durum = {"son": None}

    def execute(sorgu, params=None):
        durum["son"] = params

    def fetchone():
        name, value, ts = durum["son"][0], durum["son"][2], durum["son"][1]
        return (1,) if (name, ts, value) in var_olanlar else None

    cur.execute.side_effect = execute
    cur.fetchone.side_effect = fetchone
    cur.__enter__ = lambda s: s
    cur.__exit__ = MagicMock(return_value=False)
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


SATIRLAR = [
    ("a", 1.0, "2026-12-01T00:00:00.123456+00:00"),
    ("a", 2.0, "2026-12-02T00:00:00+00:00"),
    ("b", None, "2026-12-03T10:00:00"),   # saat dilimi yok -> UTC kabul
]


def test_kuru_calisma_yazmaz(tmp_path):
    yol = _kaynak(tmp_path, SATIRLAR)
    conn, cur = _pg()
    sonuc = tasi(yol, conn, uygula=False)
    assert sonuc.kaynak_satir == 3
    assert sonuc.tasindi == 3
    assert sonuc.uygulandi is False
    cur.executemany.assert_not_called()
    conn.commit.assert_not_called()


def test_uygulama_tum_satirlari_yazar_ve_commit_eder(tmp_path):
    yol = _kaynak(tmp_path, SATIRLAR)
    conn, cur = _pg()
    sonuc = tasi(yol, conn, uygula=True)
    assert sonuc.tasindi == 3
    yazilan = cur.executemany.call_args[0][1]
    assert len(yazilan) == 3
    # Zaman damgası aware datetime (UTC) olarak yazılır
    assert all(s[2].tzinfo is not None for s in yazilan)
    conn.commit.assert_called_once()


def test_mevcut_satirlar_atlanir(tmp_path):
    yol = _kaynak(tmp_path, SATIRLAR)
    var = {("a", _zaman("2026-12-02T00:00:00+00:00"), 2.0)}
    conn, cur = _pg(var)
    sonuc = tasi(yol, conn, uygula=True)
    assert sonuc.zaten_var == 1
    assert sonuc.tasindi == 2
    assert len(cur.executemany.call_args[0][1]) == 2


def test_tekrar_calistirma_guvenli(tmp_path):
    """İkinci çalıştırmada hedefte her şey varsa hiçbir satır yazılmaz."""
    yol = _kaynak(tmp_path, SATIRLAR)
    var = {
        ("a", _zaman("2026-12-01T00:00:00.123456+00:00"), 1.0),
        ("a", _zaman("2026-12-02T00:00:00+00:00"), 2.0),
        ("b", _zaman("2026-12-03T10:00:00"), None),
    }
    conn, cur = _pg(var)
    sonuc = tasi(yol, conn, uygula=True)
    assert sonuc.zaten_var == 3
    assert sonuc.tasindi == 0
    cur.executemany.assert_not_called()


def test_kaynak_salt_okunur_acilir(tmp_path):
    yol = _kaynak(tmp_path, SATIRLAR)
    from dq.metrik_tasima import kaynak_satirlari
    # Kaynak okuyucunun açtığı bağlantıyla aynı URI'den yazma denemesi reddedilmeli.
    c = sqlite3.connect(f"file:{yol}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        c.execute("DELETE FROM metrics")
    c.close()
    # Okuyucu da gerçek satırları verir.
    assert len(list(kaynak_satirlari(yol))) == 3
