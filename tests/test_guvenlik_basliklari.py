"""Güvenlik başlıkları, hata detayı gizleme ve /import hata URL kodlaması testleri (2026-12-17)."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture
def istemci():
    return TestClient(app, follow_redirects=False, raise_server_exceptions=False)


def test_temel_guvenlik_basliklari_var(istemci, monkeypatch):
    monkeypatch.delenv("DQ_COOKIE_SECURE", raising=False)
    r = istemci.get("/login")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in r.headers["Permissions-Policy"]


def test_hsts_yalniz_https_kurulumunda(istemci, monkeypatch):
    monkeypatch.delenv("DQ_COOKIE_SECURE", raising=False)
    assert "Strict-Transport-Security" not in istemci.get("/login").headers
    monkeypatch.setenv("DQ_COOKIE_SECURE", "1")
    assert "max-age=" in istemci.get("/login").headers["Strict-Transport-Security"]


def test_profil_disa_aktarma_hata_detayi_sizdirmaz(istemci, monkeypatch):
    def bozuk_baglanti():
        raise RuntimeError("GIZLI-ICERIK-SQL-HATASI")

    import database
    monkeypatch.setattr(database, "get_conn", bozuk_baglanti)
    r = istemci.get("/api/profile-export/1?format=csv")
    assert r.status_code == 500
    assert "GIZLI-ICERIK" not in r.text
    assert "Dışa aktarma" in r.json()["detail"]


def test_import_hata_url_kodlu(istemci):
    # Geçersiz TOML: parse hatası metni boşluk ve özel karakter içerir; yönlendirme URL'si bunları kodlamalı.
    dosya = {"file": ("bozuk.toml", b"a = = [ & \n", "application/octet-stream")}
    r = istemci.post("/import", files=dosya)
    assert r.status_code == 303
    konum = r.headers["location"]
    assert konum.startswith("/import?error=")
    assert " " not in konum
    assert "\n" not in konum
