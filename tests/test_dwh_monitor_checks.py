"""
dags/checks_dwh_monitor_db.toml dosyasının DQ tarafından okunabildiğini doğrular.

Veritabanına bağlanmaz; yalnızca TOML'un ayrıştırılmasını ve her kontrolün
bilinen bir assertion'a çevrilmesini kontrol eder.
"""

import tomllib
from pathlib import Path

import inspect

from dq.config import _parse_check
from dq.connectors import PostgresConnector

TOML_YOLU = Path(__file__).resolve().parent.parent / "dags" / "checks_dwh_monitor_db.toml"


def _yukle():
    with TOML_YOLU.open("rb") as f:
        return tomllib.load(f)


def test_kaynak_postgres_ve_sirlar_secret_olarak_tanimli():
    kaynak = _yukle()["source"]
    assert kaynak["type"] == "postgres"
    # Değer değil, değişken adı yazılmalı (CLAUDE.md kuralı).
    assert kaynak["user"] == "secret:DWH_MONITOR_DB_USER"
    assert kaynak["password"] == "secret:DWH_MONITOR_DB_PASSWORD"


def test_tum_kontroller_ayristirilir():
    checks = _yukle()["checks"]
    assert len(checks) == 4
    for raw in checks:
        ch = _parse_check(raw)
        assert ch.name == raw["name"]
        assert ch.query.lstrip().upper().startswith("SELECT")


def test_sorgular_yalnizca_select_icerir():
    # Kontroller veri değiştirmemeli.
    for raw in _yukle()["checks"]:
        sorgu = raw["query"].upper()
        for yasak in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE"):
            assert yasak not in sorgu, f"{raw['name']} içinde {yasak} var"


def test_kaynak_anahtarlari_postgres_baglayicisinin_parametreleri():
    # Neden: `table` gibi bağlayıcının kabul etmediği bir anahtar, Airflow'da
    # ilk çalıştırmada TypeError ile kontrolleri düşürür. Bu test bunu yakalar.
    kaynak = dict(_yukle()["source"])
    kaynak.pop("type")
    parametreler = set(inspect.signature(PostgresConnector.__init__).parameters) - {"self"}
    bilinmeyen = set(kaynak) - parametreler
    assert not bilinmeyen, f"PostgresConnector bu anahtarları kabul etmiyor: {sorted(bilinmeyen)}"
    eksik = parametreler - set(kaynak)
    assert not eksik, f"Kaynakta eksik parametreler: {sorted(eksik)}"
