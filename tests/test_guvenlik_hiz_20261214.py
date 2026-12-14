"""
Güvenlik ve hız analizi (2026-12-14) düzeltmeleri:
- wizard.html: sunucudan gelen değerler kaçışlanır (saklı XSS)
- bağlantılar havuza iade edilir (conn.close() havuzu boşaltıyordu)
- /api/results ve /odata/Results sayfalama sınırı
- kaynak formundaki tablo adı kaydedilir ve doğrulanır
"""
import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import auth
from main import app

KOK = Path(__file__).parent.parent
istemci = TestClient(app, follow_redirects=False)


def _conn_mock(fetchall=None):
    cur = MagicMock()
    cur.fetchall.return_value = fetchall or []
    cur.fetchone.return_value = None
    cur.__enter__ = lambda s: s
    cur.__exit__ = MagicMock(return_value=False)
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


# ── wizard.html XSS ──────────────────────────────────────────────────────────

class TestWizardKacis:
    def setup_method(self):
        self.html = (KOK / "templates" / "wizard.html").read_text(encoding="utf-8")

    def test_kacis_yardimcilari_tanimli(self):
        assert "function esc(" in self.html
        assert "function escAttr(" in self.html
        assert self.html.count("function showPiiBanner") == 1

    @pytest.mark.parametrize("kalip", [
        r"selectColumn\('\$\{c\}'\)",                  # tırnaklı onclick argümanı
        r"\$\{c\}</button>",                            # kaçışsız düğme metni
        r"\$\{c\.column_name\}</b>",                    # PII bandı
        r"'\$\{s\.column\}'",                           # öneri onclick argümanı
        r"\$\{s\.title\}",
        r"\$\{s\.reason\}",
    ])
    def test_kacissiz_kalip_kalmadi(self, kalip):
        assert not re.search(kalip, self.html), kalip


# ── Bağlantı havuzu ──────────────────────────────────────────────────────────

class TestBaglantiHavuzu:
    def test_havuza_iade_edilir(self, monkeypatch):
        iade = MagicMock()
        monkeypatch.setattr("database.release_conn", iade)
        conn = MagicMock()
        auth._baglanti_birak(conn)
        iade.assert_called_once_with(conn)
        conn.close.assert_not_called()

    def test_havuz_hatasinda_baglanti_kapatilir(self, monkeypatch):
        monkeypatch.setattr("database.release_conn", MagicMock(side_effect=RuntimeError("havuz yok")))
        conn = MagicMock()
        auth._baglanti_birak(conn)
        conn.close.assert_called_once()

    def test_kaynakta_conn_close_kalmadi(self):
        for dosya in ("auth.py", "main_extensions.py", "dq/scoring.py", "routers/api.py"):
            metin = (KOK / dosya).read_text(encoding="utf-8")
            satirlar = [s for s in metin.splitlines() if s.strip() == "conn.close()"]
            # auth.py'deki tek istisna: _baglanti_birak içindeki yedek kapatma
            izinli = 1 if dosya == "auth.py" else 0
            assert len(satirlar) == izinli, (dosya, satirlar)


# ── Sayfalama sınırı ─────────────────────────────────────────────────────────

class TestSayfalamaSiniri:
    @pytest.mark.parametrize("yol", [
        "/api/results?limit=999999",
        "/api/results?limit=0",
        "/odata/Results?top=999999",
        "/odata/Results?skip=-1",
    ])
    def test_sinir_disi_deger_422(self, yol):
        assert istemci.get(yol).status_code == 422

    def test_varsayilan_calisir(self, monkeypatch):
        conn, _ = _conn_mock()
        monkeypatch.setattr("routers.api.get_conn", lambda: conn)
        monkeypatch.setattr("routers.api.release_conn", lambda c: None)
        assert istemci.get("/api/results").status_code == 200
        assert istemci.get("/odata/Results?top=5000").status_code == 200


# ── Kaynak formu: tablo adı ──────────────────────────────────────────────────

class TestKaynakTabloAdi:
    def _gonder(self, monkeypatch, tablolar):
        conn, cur = _conn_mock()
        monkeypatch.setattr("routers.sources.get_conn", lambda: conn)
        monkeypatch.setattr("routers.sources.release_conn", lambda c: None)
        monkeypatch.setattr("routers.sources.encrypt_config_password", lambda c: c)
        veri = {"name": "k", "type": "mysql", "host": "h", "port": "3306",
                "database": "d", "user": "u", "password": "p", "table": tablolar}
        yanit = istemci.post("/sources/new", data=veri)
        return yanit, cur

    def test_ilk_dolu_tablo_alani_kaydedilir(self, monkeypatch):
        # Formda aynı adlı iki alan olabilir; boş olan dolu olanı ezmemeli.
        yanit, cur = self._gonder(monkeypatch, ["", "orders"])
        assert yanit.status_code == 303
        config = json.loads(cur.execute.call_args[0][1][2])
        assert config["table"] == "orders"

    def test_tablo_bos_ise_config_e_yazilmaz(self, monkeypatch):
        yanit, cur = self._gonder(monkeypatch, ["", ""])
        assert yanit.status_code == 303
        assert "table" not in json.loads(cur.execute.call_args[0][1][2])

    @pytest.mark.parametrize("kotu", ["a b", "x;DROP TABLE y", "t'--", "a.b.c", "1abc"])
    def test_gecersiz_tablo_adi_400(self, monkeypatch, kotu):
        yanit, cur = self._gonder(monkeypatch, [kotu])
        assert yanit.status_code == 400
        cur.execute.assert_not_called()
