"""The original and its port run from the same folder, so code that reads the working directory or a relative path
answers alike on both sides. A port's own folder reaches its driver command as {cwd}."""
from __future__ import annotations

import json
import shutil

from test_finalwave import Repo

from chieflib import core

WHERE = "import os\n\n\ndef where() -> str:\n    return os.getcwd()\n"
CWD_DRIVER = "import json, os, sys\nfor line in sys.stdin:\n    print(json.dumps({'ok': os.getcwd()}))\n"
CMD = "import os\nprint(os.getcwd())\n"


class SameFolderTest(Repo):
    canonical = "port"
    sources = ["py"]

    def test_port_runs_from_the_originals_folder(self):
        root, _ = self.repo({"py/a.py": WHERE, "dest/a.port": "port\n", "dest/drv.py": CWD_DRIVER},
                            languages={"port": {"ext": [".port"], "cwd": "dest", "driver": "python3 {cwd}/drv.py"}})
        d = core.unit_dir(root, "a")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({"source": "py/a.py", "target": "dest/a.port",
                                                 "api": {"where": {"args": []}}}))
        (d / "inputs.jsonl").write_text('{"fn": "where", "args": []}\n')
        for step in ("record", "verify"):
            out = self.chief(root, step, "a")
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


class SameFolderCommandTest(Repo):
    canonical = "python"
    sources = ["py"]

    def test_gate_fails_a_unit_that_runs_its_port_from_another_folder(self):
        root, _ = self.repo({"py/src.py": CMD, "dest/port.py": CMD})
        d = core.unit_dir(root, "job")
        d.mkdir(parents=True)
        (d / "unit.json").write_text(json.dumps({
            "kind": "command", "sources": ["py/src.py"], "target": "dest/port.py",
            "run": {"source": "python3 py/src.py", "target": "python3 port.py", "source_cwd": ".", "target_cwd": "dest"}}))
        (d / "inputs.jsonl").write_text(json.dumps({"args": [], "stdin": "", "files": {}, "env": {}}) + "\n")
        self.chief(root, "record", "job")
        out = self.chief(root, "gate")
        self.assertEqual(out.returncode, 1)
        fail = next((line for line in out.stdout.splitlines() if "target_cwd" in line), "")
        self.assertIn("job:", fail, out.stdout)
        self.assertIn("dest", fail)


class UpgradeTest(Repo):
    """Earlier releases' `chief init` copied the built-in commands into config.json; those copies must not pin a repo
    to a driver chief has since fixed."""
    canonical = "rust"

    def test_a_driver_copied_by_an_earlier_init_loads_as_todays(self):
        old = "cargo run --quiet --release --example chief_driver -- {unit}"
        _, cfg = self.repo({"py/a.py": "x = 1\n"}, languages={"rust": {"driver": old, "cwd": "dest"}})
        self.assertEqual(cfg["languages"]["rust"]["driver"], core.LANGUAGES["rust"]["driver"])
        self.assertEqual(cfg["languages"]["rust"]["cwd"], "dest")

    def test_a_driver_someone_wrote_stays_as_written(self):
        mine = "cargo run --manifest-path {cwd}/Cargo.toml --bin drv -- {unit}"
        _, cfg = self.repo({"py/a.py": "x = 1\n"}, languages={"rust": {"driver": mine, "cwd": "dest"}})
        self.assertEqual(cfg["languages"]["rust"]["driver"], mine)

    def test_init_writes_only_the_language_folder(self):
        root, _ = self.repo({"py/a.py": "x = 1\n"})
        shutil.rmtree(root / ".chief")
        out = self.chief(root, "init", "--canonical", "rust", "--canonical-dir", "crate", "--sources", "py")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads((root / ".chief" / "config.json").read_text())["languages"], {"rust": {"cwd": "crate"}})
