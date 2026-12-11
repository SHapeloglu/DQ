"""
dags/ altındaki Airflow DAG dosyalarının import edilebildiğini doğrular.

Sunucuda Airflow kurulu değil; bu yüzden `airflow` modülleri sahte (stub) olarak yüklenir.
Amaç: `dq.airflow` veya DAG kodundaki bir değişiklik DAG'ları kırarsa testte yakalamak.
Gerçek Airflow ile çalıştırma bu testin kapsamı dışında.
"""

import sys
import tomllib
import types
from pathlib import Path

import pytest

DAGS_DIR = Path(__file__).resolve().parent.parent / "dags"
SCHEDULED_DAG = "dq_scheduled_profiling_dag.py"
DQ_DAG_DOSYALARI = [
    "dq_mysql_dag.py",
    "dq_postgres_dag.py",
    "dq_oracle_dag.py",
    "dq_mongo_dag.py",
    "dq_dwh_monitor_dag.py",
]
TUM_DAGLAR = DQ_DAG_DOSYALARI + [SCHEDULED_DAG]

# Oluşturulan tüm sahte operatör örnekleri (task_id ve kwargs'ları okumak için).
_OLUSTURULAN_GOREVLER: list = []


class _SahteBaseOperator:
    """Sahte operatör: kwargs'ı saklar, `>>` ile zincirlemeye izin verir."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        _OLUSTURULAN_GOREVLER.append(self)

    def __rshift__(self, other):
        return other


class _SahteDAG:
    """Sahte DAG: `with DAG(...) as dag:` kalıbını destekler."""

    def __init__(self, **kwargs):
        self.dag_id = kwargs.get("dag_id")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def airflow_stub(monkeypatch):
    paket = types.ModuleType("airflow")
    paket.DAG = _SahteDAG

    modeller = types.ModuleType("airflow.models")
    modeller.BaseOperator = _SahteBaseOperator

    operators = types.ModuleType("airflow.operators")
    operators_python = types.ModuleType("airflow.operators.python")
    operators_python.PythonOperator = _SahteBaseOperator

    araclar = types.ModuleType("airflow.utils")
    tarihler = types.ModuleType("airflow.utils.dates")
    tarihler.days_ago = lambda n: None
    dekor = types.ModuleType("airflow.utils.decorators")
    dekor.apply_defaults = lambda fn: fn

    for ad, modul in [
        ("airflow", paket),
        ("airflow.models", modeller),
        ("airflow.operators", operators),
        ("airflow.operators.python", operators_python),
        ("airflow.utils", araclar),
        ("airflow.utils.dates", tarihler),
        ("airflow.utils.decorators", dekor),
    ]:
        monkeypatch.setitem(sys.modules, ad, modul)

    # Önbellekteki dq.airflow, bu sahte paketlere bağlı kalmasın.
    sys.modules.pop("dq.airflow", None)
    _OLUSTURULAN_GOREVLER.clear()
    yield
    sys.modules.pop("dq.airflow", None)
    _OLUSTURULAN_GOREVLER.clear()


def _dag_yukle(ad: str, tmp_path: Path) -> dict:
    """DAG dosyasını çalıştırır ve modül ad alanını döndürür.

    Zamanlanmış profilleme DAG'ı import sırasında `/opt/airflow/dags/...` yolundan
    TOML okur. Test ortamında bu yol yok; bu yüzden gerçek TOML'un bir kopyası
    tmp_path'e yazılır ve kaynakta yol bu kopyayla değiştirilir.
    """
    yol = DAGS_DIR / ad
    kaynak = yol.read_text(encoding="utf-8")

    if ad == SCHEDULED_DAG:
        hedef = tmp_path / "scheduled_profiling.toml"
        hedef.write_text((DAGS_DIR / "scheduled_profiling.toml").read_text(encoding="utf-8"), encoding="utf-8")
        eski = 'Path("/opt/airflow/dags/scheduled_profiling.toml")'
        # Yol değişirse test sessizce yanlış şeyi doğrulamasın diye eşleşme kontrol edilir.
        assert kaynak.count(eski) == 1, "CONFIG_PATH satırı beklenenden farklı"
        kaynak = kaynak.replace(eski, f"Path({str(hedef)!r})")

    ad_alani = {"__name__": f"dag_test_{ad}", "__file__": str(yol)}
    exec(compile(kaynak, str(yol), "exec"), ad_alani)
    return ad_alani


@pytest.mark.parametrize("ad", TUM_DAGLAR)
def test_dag_import_eder(airflow_stub, tmp_path, ad):
    ns = _dag_yukle(ad, tmp_path)
    assert ns["dag"].dag_id, f"{ad} içinde dag_id yok"


@pytest.mark.parametrize("ad", DQ_DAG_DOSYALARI)
def test_dq_dag_gercek_dqoperator_kullanir(airflow_stub, tmp_path, ad):
    # Neden: DAG'lar `dq_operator` gibi eski bir modülden import etmemeli.
    # Kullanılan sınıf, dq.airflow içindeki gerçek DQOperator olmalı.
    ns = _dag_yukle(ad, tmp_path)
    from dq.airflow import DQOperator

    assert ns["DQOperator"] is DQOperator
    dq_gorevleri = [g for g in _OLUSTURULAN_GOREVLER if isinstance(g, DQOperator)]
    assert dq_gorevleri, f"{ad} içinde hiç DQOperator görevi oluşturulmadı"


def test_profiling_dag_aktif_kaynak_kadar_gorev_uretir(airflow_stub, tmp_path):
    # Neden: enabled = false olan kaynaklar görev olarak eklenmemeli.
    with (DAGS_DIR / "scheduled_profiling.toml").open("rb") as f:
        cfg = tomllib.load(f)
    beklenen = {
        f"profile_source_{s['source_id']}"
        for s in cfg["sources"]
        if s.get("enabled", True)
    }

    _dag_yukle(SCHEDULED_DAG, tmp_path)
    uretilen = {
        g.kwargs["task_id"]
        for g in _OLUSTURULAN_GOREVLER
        if str(g.kwargs.get("task_id", "")).startswith("profile_source_")
    }
    assert uretilen == beklenen
