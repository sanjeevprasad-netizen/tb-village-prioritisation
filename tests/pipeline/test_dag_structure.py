"""Checks on the DAG itself: that it loads, and that its shape matches section 9.

These skip when Airflow is not installed, so the rest of the suite still runs in an environment
that only needs the analysis libraries.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

airflow = pytest.importorskip("airflow", reason="Airflow is not installed in this environment")

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The order section 9 specifies.
EXPECTED_ORDER = [
    "choose_load_mode",
    "extract_new_files",
    "validate_and_quarantine",
    "load_silver",
    "build_indicators",
    "score_villages",
    "detect_clusters_and_hotspots",
    "evaluate_run",
    "quality_gate",
    "publish_run_task",
    "record_run",
]


@pytest.fixture(scope="module")
def loaded_dag():
    os.environ.setdefault("AIRFLOW_HOME", "/tmp/airflow_test_home")
    os.environ["TB_PROJECT_ROOT"] = str(PROJECT_ROOT)
    from airflow.models.dagbag import DagBag

    bag = DagBag(dag_folder=str(PROJECT_ROOT / "dags"), include_examples=False)
    assert not bag.import_errors, f"the DAG did not import: {bag.import_errors}"
    assert "tb_village_pipeline" in bag.dags
    return bag.dags["tb_village_pipeline"]


def test_the_dag_file_imports_without_errors(loaded_dag):
    assert loaded_dag.dag_id == "tb_village_pipeline"


def test_the_tasks_run_in_the_order_the_specification_gives(loaded_dag):
    order: list[str] = []
    seen: set[str] = set()

    def walk(task):
        if task.task_id in seen:
            return
        seen.add(task.task_id)
        order.append(task.task_id)
        for downstream in sorted(task.downstream_list, key=lambda item: item.task_id):
            walk(downstream)

    for root in [task for task in loaded_dag.tasks if not task.upstream_list]:
        walk(root)

    assert order == EXPECTED_ORDER


def test_the_dag_has_every_task_and_no_others(loaded_dag):
    assert sorted(task.task_id for task in loaded_dag.tasks) == sorted(EXPECTED_ORDER)


def test_only_one_run_happens_at_a_time(loaded_dag):
    """Two runs writing silver and gold together would interleave."""
    assert loaded_dag.max_active_runs == 1


def test_the_schedule_is_monthly_and_does_not_backfill(loaded_dag):
    assert loaded_dag.catchup is False
    summary = getattr(loaded_dag.timetable, "summary", None) or str(loaded_dag.schedule_interval)
    assert "0 0 1 * *" in summary or "monthly" in summary.lower()


def test_each_task_is_retried_twice(loaded_dag):
    assert loaded_dag.default_args["retries"] == 2


def test_the_run_can_be_pointed_at_a_mode_and_a_month(loaded_dag):
    assert sorted(loaded_dag.params.keys()) == ["load_mode", "reporting_month"]


def test_the_run_is_recorded_even_when_a_task_fails(loaded_dag):
    """Without this the run would be left saying RUNNING for ever after a failure."""
    record_run = loaded_dag.get_task("record_run")
    assert str(record_run.trigger_rule) in ("all_done", "TriggerRule.ALL_DONE")


def test_the_gate_sits_between_evaluating_and_publishing(loaded_dag):
    """A run that fails a check must still write what it computed, and simply not be published."""
    gate = loaded_dag.get_task("quality_gate")
    upstream = {task.task_id for task in gate.upstream_list}
    downstream = {task.task_id for task in gate.downstream_list}
    assert upstream == {"evaluate_run"}
    assert downstream == {"publish_run_task"}
