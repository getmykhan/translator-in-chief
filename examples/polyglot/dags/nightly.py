"""Nightly pipeline: revenue rollup, then churn scoring."""
from datetime import datetime

from airflow import DAG
from airflow.operators.bash import BashOperator

with DAG(
    dag_id="nightly",
    schedule="@daily",
    start_date=datetime(2026, 1, 1),
    catchup=False,
) as dag:
    revenue = BashOperator(
        task_id="revenue",
        bash_command="python3 jobs/daily_revenue.py --in data/orders.csv --out data/daily",
        retries=2,
    )
    score = BashOperator(
        task_id="score",
        bash_command=(
            "PYTHONPATH=ml/churn python3 -c "
            "'import predict; print(predict.score(12, 4500, 2))'"
        ),
        retries=1,
    )
    revenue >> score
