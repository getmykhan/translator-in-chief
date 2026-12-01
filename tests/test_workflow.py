"""The workflow kind: DAG shape in, shape out, plus the Airflow exporter."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from chieflib.cli import cmd_record, cmd_verify  # noqa: E402
from chieflib.core import ChiefError, load_config  # noqa: E402
from chieflib.kinds import workflow  # noqa: E402

STUB = {
    "airflow/__init__.py": "",
    "airflow/models.py": '''class DAG:
    def __init__(self, dag_id, schedule_interval=None, **kw):
        self.dag_id, self.schedule_interval, self.task_dict = dag_id, schedule_interval, {}

    def __enter__(self):
        DAG.current = self
        return self

    def __exit__(self, *a):
        DAG.current = None
''',
    "airflow/operators/__init__.py": "",
    "airflow/operators/python.py": '''from airflow.models import DAG


class PythonOperator:
    def __init__(self, task_id, retries=None, **kw):
        self.task_id, self.retries, self.upstream_task_ids = task_id, retries, set()
        DAG.current.task_dict[task_id] = self

    def __rshift__(self, other):
        other.upstream_task_ids.add(self.task_id)
        return other
''',
}
DAG_FILE = '''from airflow.models import DAG
from airflow.operators.python import PythonOperator

with DAG("nightly", schedule_interval="@daily") as dag:
    extract = PythonOperator(task_id="extract", retries=2)
    revenue = PythonOperator(task_id="revenue")
    extract >> revenue
'''
SHAPE = {"dags": {"nightly": {"schedule": "@daily", "tasks": {
    "extract": {"upstream": [], "retries": 2, "kind": "PythonOperator"},
    "revenue": {"upstream": ["extract"], "retries": 0, "kind": "PythonOperator"}}}}}


class Args:
    unit = "nightly"
    impl = None
    repeat = None


def printer(shape: dict) -> str:
    return f"import json\nprint('noise')\nprint(json.dumps({shape!r}))\n"


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        for rel, text in STUB.items():
            (self.repo / "stub" / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / "stub" / rel).write_text(text)
        (self.repo / "dags").mkdir()
        (self.repo / "dags/nightly.py").write_text(DAG_FILE)
        (self.repo / ".chief").mkdir()
        (self.repo / ".chief/config.json").write_text(json.dumps({"canonical": "python"}))
        self.cfg = load_config(self.repo)

    def tearDown(self):
        self.dir.cleanup()

    def unit(self, target_shape=SHAPE, tasks=None):
        (self.repo / "dest.py").write_text(printer(target_shape))
        udir = self.repo / ".chief/units/nightly"
        udir.mkdir(parents=True, exist_ok=True)
        u = {"kind": "workflow", "sources": ["dags/nightly.py"], "target": "dest.py",
             "shape": {"source": f"PYTHONPATH={self.repo / 'stub'} python3 {{chief}}/drivers/airflow_shape.py dags/nightly.py",
                       "target": "python3 dest.py --chief-shape"},
             "tasks": tasks if tasks is not None else {"extract": "extract_orders", "revenue": "daily_revenue"}}
        (udir / "unit.json").write_text(json.dumps(u))
        for n in set(u["tasks"].values()):
            (self.repo / ".chief/units" / n).mkdir(parents=True, exist_ok=True)
        return {**u, "name": "nightly"}

    def test_airflow_shape_exporter(self):
        out = subprocess.run([sys.executable, str(ROOT / "drivers/airflow_shape.py"), "dags/nightly.py"], cwd=self.repo,
                             env={"PYTHONPATH": str(self.repo / "stub"), "PATH": ""}, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]), SHAPE)

    def export(self, file: str) -> dict:
        out = subprocess.run([sys.executable, str(ROOT / "drivers/airflow_shape.py"), file], cwd=self.repo,
                             env={"PYTHONPATH": str(self.repo / "stub"), "PATH": ""}, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_null_schedule_exports_as_null(self):
        (self.repo / "dags/nul.py").write_text(
            "from airflow.models import DAG\nclass NullTimetable:\n    summary = 'None'\n"
            "with DAG('n') as dag:\n    pass\ndag.timetable = NullTimetable()\n")
        self.assertEqual(self.export("dags/nul.py")["dags"]["n"]["schedule"], None)

    def test_exporter_uses_the_dagbag_when_airflow_has_one(self):
        models = self.repo / "stub/airflow/models.py"
        text = models.read_text().replace("DAG.current = self\n", "DAG.current = self\n        DAG.seen[self.dag_id] = self\n")
        models.write_text(text
                          + "\nDAG.seen = {}\n\n\nclass DagBag:\n    def __init__(self, dag_folder, include_examples=True):\n"
                          "        import runpy\n        runpy.run_path(dag_folder)\n"
                          "        self.dags, self.import_errors = dict(DAG.seen), {}\n")
        (self.repo / "dags/hidden.py").write_text(
            "from airflow.models import DAG\nfrom airflow.operators.python import PythonOperator\n"
            "with DAG('hidden'):\n    PythonOperator(task_id='t')\n")
        self.assertEqual(list(self.export("dags/hidden.py")["dags"]), ["hidden"])

    def test_exporter_names_file_without_dags(self):
        (self.repo / "empty.py").write_text("x = 1\n")
        out = subprocess.run([sys.executable, str(ROOT / "drivers/airflow_shape.py"), "empty.py"], cwd=self.repo,
                             capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("empty.py", out.stderr)

    def test_workflow_round_trip_and_shape_drift(self):
        self.unit()
        self.assertEqual(cmd_record(self.repo, self.cfg, Args), 0)
        self.assertEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        drift = json.loads(json.dumps(SHAPE))
        drift["dags"]["nightly"]["tasks"]["revenue"]["upstream"] = []
        self.unit(drift)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertNotEqual(cmd_verify(self.repo, self.cfg, Args), 0)
        self.assertIn("workflow shape", buf.getvalue())
        self.assertIn("differs at: ok.dags.nightly.tasks.revenue.upstream", buf.getvalue())

    def test_bad_shape_command_names_unit_side_and_fix(self):
        u = self.unit()
        u["shape"]["source"] = "echo not-json"
        with self.assertRaises(ChiefError) as cm:
            workflow.run(self.repo, self.cfg, u, "source", [{"shape": True}])
        msg = str(cm.exception)
        for part in ("nightly", "source", "echo not-json", "last stdout line"):
            self.assertIn(part, msg)

    def test_unmapped_task_fails_coverage(self):
        u = self.unit(tasks={"extract": "extract_orders"})
        self.assertEqual(workflow.coverage(self.repo, self.cfg, u, []),
                         ['task nightly.revenue has no parity unit in "tasks"'])
        u = self.unit()
        for n in ("daily_revenue",):
            (self.repo / ".chief/units" / n).rmdir()
        self.assertEqual(workflow.coverage(self.repo, self.cfg, u, []),
                         ["task revenue maps to unit daily_revenue, which does not exist"])


if __name__ == "__main__":
    unittest.main()
