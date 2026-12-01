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


class MigrateSkillTest(unittest.TestCase):
    def test_skill_links_resolve(self):
        skill = ROOT / "skills/chief-migrate/SKILL.md"
        self.assertTrue(skill.exists())
        fm = frontmatter(skill)
        self.assertEqual(fm["name"], "chief-migrate")
        self.assertTrue(fm["description"].startswith("Use when"))
        guides = ROOT / "skills/chief-translate/references/frameworks"
        names = ["web", "databases", "dataframes", "airflow", "ml-inference"]
        translate = (ROOT / "skills/chief-translate/SKILL.md").read_text()
        for n in names:
            self.assertTrue((guides / f"{n}.md").exists(), n)
            self.assertIn(f"references/frameworks/{n}.md", translate)
        self.assertIn("drivers/README.md", (ROOT / "skills/chief-setup/SKILL.md").read_text())


class DriverTemplateTest(unittest.TestCase):
    def test_go_template_matches_fixture(self):
        guide = (ROOT / "skills/chief-translate/references/drivers/go.md").read_text()
        block = re.search(r"```go\n(.*?)\n```", guide, re.S).group(1)
        fixture = (ROOT / "tests/docker/fixtures/go/canon/cmd/chief_driver/main.go").read_text()
        self.assertEqual(block, fixture.rstrip("\n"))

    def test_c_template_matches_fixture(self):
        guide = (ROOT / "skills/chief-translate/references/drivers/c.md").read_text()
        block = re.search(r"```c\n(.*?)\n```", guide, re.S).group(1)
        fixture = (ROOT / "tests/docker/fixtures/c/chief_driver.c").read_text()
        self.assertEqual(block, fixture.rstrip("\n"))

    def test_haskell_template_matches_fixture(self):
        guide = (ROOT / "skills/chief-translate/references/drivers/haskell.md").read_text()
        block = re.search(r"```haskell\n(.*?)\n```", guide, re.S).group(1)
        fixture = (ROOT / "tests/docker/fixtures/haskell/canon/app/ChiefDriver.hs").read_text()
        self.assertEqual(block, fixture.rstrip("\n"))

    def test_swift_template_matches_fixture(self):
        guide = (ROOT / "skills/chief-translate/references/drivers/swift.md").read_text()
        block = re.search(r"```swift\n(.*?)\n```", guide, re.S).group(1)
        fixture = (ROOT / "tests/docker/fixtures/swift/canon/Sources/chief-driver/main.swift").read_text()
        self.assertEqual(block, fixture.rstrip("\n"))


class ManifestTest(unittest.TestCase):
    def test_names_and_versions_agree(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual([p["name"] for p in market["plugins"]], [plugin["name"]])
        self.assertNotIn("version", market["plugins"][0], "version lives in plugin.json only")
        chief_version = re.search(r'__version__ = "([^"]+)"', (ROOT / "chieflib/core.py").read_text()).group(1)
        self.assertEqual(plugin["version"], chief_version)
        self.assertIn(f"## [{chief_version}]", (ROOT / "CHANGELOG.md").read_text())

    def test_version_matches_changelog(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        top = re.search(r"^## \[(\d[^\]]*)\]", (ROOT / "CHANGELOG.md").read_text(), re.M).group(1)
        self.assertEqual(plugin["version"], top)

    def test_hooks_call_the_bundled_cli(self):
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "PostToolUse", "Stop"})
        for event in hooks.values():
            for group in event:
                for hook in group["hooks"]:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/bin/chief", hook["command"])


if __name__ == "__main__":
    unittest.main()
