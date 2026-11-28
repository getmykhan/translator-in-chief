"""Repo consistency: skill frontmatter follows the Agent Skills spec, manifests agree, one version everywhere."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def frontmatter(path: Path) -> dict:
    text = path.read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        raise AssertionError(f"{path}: no frontmatter")
    out = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


class SkillsTest(unittest.TestCase):
    def test_every_skill_meets_the_spec(self):
        skills = sorted((ROOT / "skills").glob("*/SKILL.md"))
        self.assertGreaterEqual(len(skills), 4)
        for path in skills:
            with self.subTest(skill=path.parent.name):
                fm = frontmatter(path)
                self.assertEqual(fm.get("name"), path.parent.name, "name must match the folder")
                self.assertRegex(fm["name"], NAME)
                self.assertLessEqual(len(fm["name"]), 64)
                self.assertTrue(fm["name"].startswith("chief-"), "prefix avoids collisions in flat skill installs")
                self.assertTrue(fm.get("description", "").startswith("Use when"))
                self.assertLessEqual(len(fm["description"]), 1024)
                self.assertLess(len(path.read_text().splitlines()), 500)

    def test_relative_links_resolve(self):
        for path in (ROOT / "skills").rglob("*.md"):
            for target in re.findall(r"\]\((?!https?:|#)([^)]+)\)", path.read_text()):
                with self.subTest(file=str(path.relative_to(ROOT)), link=target):
                    self.assertTrue((path.parent / target).exists())


class ManifestTest(unittest.TestCase):
    def test_names_and_versions_agree(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual([p["name"] for p in market["plugins"]], [plugin["name"]])
        self.assertNotIn("version", market["plugins"][0], "version lives in plugin.json only")
        chief_version = re.search(r'__version__ = "([^"]+)"', (ROOT / "bin/chief").read_text()).group(1)
        self.assertEqual(plugin["version"], chief_version)
        self.assertIn(f"## [{chief_version}]", (ROOT / "CHANGELOG.md").read_text())

    def test_hooks_call_the_bundled_cli(self):
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "PostToolUse", "Stop"})
        for event in hooks.values():
            for group in event:
                for hook in group["hooks"]:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/bin/chief", hook["command"])


if __name__ == "__main__":
    unittest.main()
