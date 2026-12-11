"""A deliberately small Airflow 3.4 ETL: CSV -> pandas -> Netezza."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.sdk import dag, task
from simple_etl_lib import extract, load_sales, transform

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_CSV = EXAMPLE_ROOT / "data" / "sales.csv"
WORK_DIR = EXAMPLE_ROOT / "data" / "work"


@dag(
    dag_id="simple_sales_etl",
    description="Minimal CSV -> pandas -> Netezza ETL",
    schedule="@daily",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "data-engineering",
        "retries": 1,
        "retry_delay": timedelta(minutes=2),
    },
    tags=["example", "etl", "pandas", "netezza"],
    doc_md=__doc__,
)
def simple_sales_etl() -> None:
    @task
    def extract_sales() -> str:
        return str(extract(SOURCE_CSV, WORK_DIR))

    @task
    def transform_sales(extracted_csv: str) -> str:
        return str(transform(Path(extracted_csv), WORK_DIR))

    @task
    def load_to_netezza(clean_csv: str) -> int:
        return load_sales(Path(clean_csv))

    extracted = extract_sales()
    clean = transform_sales(extracted)
    load_to_netezza(clean)


simple_sales_etl()
