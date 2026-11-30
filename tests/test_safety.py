import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / ".agents/skills/skills-cleaner"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))
from cleaner import archive, display, html_report
from inventory import discover, duplicates
from usage import profile


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project"
        self.personal = self.root / "personal"
        self.codex = self.root / "codex"
        self.skills = self.project / ".agents" / "skills"
        self.skills.mkdir(parents=True)

    def skill(self, root, name):
        folder = root / name
        folder.mkdir(parents=True)
        path = folder / "SKILL.md"
        path.write_text(f"---\nname: {name}\ndescription: Test skill\n---\nSame test instructions.\n")
        return path

    def inventory(self):
        return discover(self.project, self.personal, self.codex)

    def test_inventory_and_exact_match(self):
        for name in ("alpha", "beta"):
            self.skill(self.skills, name)
        groups = duplicates(self.inventory(), .7)["identical_instructions"]
        self.assertEqual({s["name"] for s in groups[0]}, {"alpha", "beta"})

    def test_scan_stays_within_project(self):
        outside = self.skill(self.root / "other", "unrelated")
        (self.skills / "linked").symlink_to(outside.parent, target_is_directory=True)
        direct = self.skills / "direct"
        direct.mkdir()
        (direct / "SKILL.md").symlink_to(outside)
        self.assertEqual(self.inventory(), [])

    def test_linked_skills_root_is_skipped(self):
        alternate = self.root / "other"
        self.skill(alternate, "sample")
        self.skills.rmdir()
        self.skills.symlink_to(alternate, target_is_directory=True)
        self.assertEqual(self.inventory(), [])

    def test_nonregular_and_oversized_files_are_skipped(self):
        for name in ("large", "pipe"):
            (self.skills / name).mkdir()
        (self.skills / "large/SKILL.md").write_bytes(b" " * (256 * 1024 + 1))
        os.mkfifo(self.skills / "pipe/SKILL.md")
        self.assertEqual(self.inventory(), [])

    def test_archive_requires_confirmation_and_returns_recoverable_directory(self):
        file = self.skill(self.skills, "local")
        candidates = self.inventory()
        self.assertIn("preview", archive(candidates, file, False))
        self.assertTrue(file.exists())
        result = archive(candidates, file, True)
        self.assertFalse(file.exists())
        self.assertTrue((Path(result["archived"]) / "SKILL.md").is_file())
        Path(result["archived"]).rename(file.parent)
        self.assertTrue(file.exists())

    def test_archive_refuses_redirected_target(self):
        file = self.skill(self.skills, "local")
        other = self.root / "elsewhere"
        other.mkdir()
        self.skills.with_name("skills-disabled").symlink_to(other, target_is_directory=True)
        with self.assertRaises(OSError):
            archive(self.inventory(), file, True)
        self.assertTrue(file.is_file())
        self.assertEqual(list(other.iterdir()), [])

    def test_report_is_private_escaped_and_exclusive(self):
        report = self.root / "report.html"
        html_report(report, "Test", [], ["Skill"], [["Example <one> & two"]])
        self.assertIn("Example &lt;one&gt; &amp; two", report.read_text())
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            html_report(report, "Other", [], [], [])
        self.assertTrue(display("one\ntwo").isprintable())

    def test_installer_parity_and_conflicts(self):
        args = ["sh", str(REPO / "Installa-Skills-Cleaner.command"), "--directory", str(self.skills)]
        for _ in range(2):
            subprocess.run(args, check=True, capture_output=True)
        installed = self.skills / "skills-cleaner"
        sources = {f.relative_to(SKILL) for f in SKILL.rglob("*") if f.is_file() and "__pycache__" not in f.parts}
        self.assertEqual(sources, {f.relative_to(installed) for f in installed.rglob("*") if f.is_file()})
        for path in sources:
            self.assertEqual((installed / path).read_bytes(), (SKILL / path).read_bytes())
        (installed / "extra").write_text("custom")
        self.assertNotEqual(subprocess.run(args, capture_output=True).returncode, 0)
        self.assertEqual((installed / "extra").read_text(), "custom")

    def test_profile_returns_only_read_metadata(self):
        self.codex.mkdir()
        path = self.skills / "sample/SKILL.md"
        db = self.codex / "thread_history_1.sqlite"
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE thread_items(thread_id TEXT,item_id TEXT,item_type TEXT,item_json TEXT,created_at_ms INTEGER)")
            action = {"cwd": str(self.project), "status": "completed", "exitCode": 0,
                      "commandActions": [{"type": "read", "path": str(path)}], "aggregatedOutput": "fixture-private-text"}
            for ident, code in [("ok", 0), ("failed", 1)]:
                action["exitCode"] = code
                conn.execute("INSERT INTO thread_items VALUES(?,?,?,?,?)",
                             ("test", ident, "commandExecution", json.dumps(action), 1000))
        result = profile(self.codex, [], "all")
        self.assertEqual(result["usage"][0]["reads"], 1)
        self.assertNotIn("fixture-private-text", json.dumps(result))
