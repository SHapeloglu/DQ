"""
dq_dwh_monitor_dag.py — dwhmonitor.monitor.dwh_health_log kontrolleri.

Kontroller dags/checks_dwh_monitor_db.toml içinde tanımlıdır ve yalnızca SELECT çalıştırır.
DAG varsayılan olarak duraklatılmış başlar; açılması ayrı bir karardır.
"""

from airflow import DAG
from airflow.utils.dates import days_ago
from dq.airflow import DQOperator

with DAG(
    dag_id="dq_dwh_monitor",
    description="dwh_health_log veri kalitesi kontrolleri (salt okuma)",
    schedule_interval="@daily",
    start_date=days_ago(1),
    catchup=False,
    tags=["dq", "dwh", "monitor"],
) as dag:

    check_dwh_health_log = DQOperator(
        task_id="check_dwh_health_log",
        config="/opt/airflow/dags/checks_dwh_monitor_db.toml",
        push_to_xcom=True,
        fail_on_error=False,  # ilk aşama: hata olsa da görev başarısız sayılmaz
    )
