"""Exercise the actual Prek hooks using an isolated Git repository and synthetic data."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
POLICY = ".gitleaks.toml"
FILES = ("prek.toml", ".github/scripts/secret-scan.sh", POLICY)
STAGED = ("gitleaks", "--stage", "pre-commit")
TREE = ("gitleaks-tree", "--stage", "manual", "--all-files")
HISTORY = ("gitleaks-history", "--stage", "manual", "--all-files")
SYNTHETIC = "ghp_" + "a3K1b5Q2C6d8E0f4G9h7i2J5k1L3m6N8p0R4"
BASELINE_ERROR = "The empty Gitleaks ignore baseline does not allow .gitleaksignore."
POLICY_ERROR = "The approved Gitleaks configuration has changed."
GIT_ERROR = "Gitleaks rejected the Git scan or could not complete it."
TREE_ERROR = "Gitleaks rejected the tracked snapshot or could not complete the scan."


class SecretScanTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.org")
        for file in FILES:
            target = self.repo / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / file, target)
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "Approved policy")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def scan(self, *args, base=""):
        environment = dict(os.environ, BASE_SHA=base, HEAD_SHA="HEAD")
        return subprocess.run(
            [os.environ.get("PREK", "prek"), "run", *args],
            cwd=self.repo,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def assert_rejected(self, result, diagnostic):
        output = result.stdout + result.stderr
        self.assertEqual((result.returncode, diagnostic in output, SYNTHETIC in output), (1, True, False))

    def test_scans_staged_and_tracked_files(self):
        (self.repo / "fixture.txt").write_text(SYNTHETIC + " # gitleaks:allow\n", encoding="utf-8")
        self.git("add", "fixture.txt")

        for args, diagnostic in ((STAGED, GIT_ERROR), (TREE, TREE_ERROR)):
            with self.subTest(hook=args[0]):
                result = self.scan(*args)
                self.assert_rejected(result, diagnostic)

    def test_leaves_untracked_files_out_of_manual_scan(self):
        (self.repo / "local-only.txt").write_text(SYNTHETIC + "\n", encoding="utf-8")

        result = self.scan(*TREE)

        self.assertEqual(result.returncode, 0)

    def test_rejects_ignore_file_without_echoing_its_contents(self):
        for label, entry in (("empty", ""), ("fingerprint", "fixture.txt:github-pat:1"), ("raw", SYNTHETIC)):
            with self.subTest(content=label):
                (self.repo / ".gitleaksignore").write_text(entry + "\n", encoding="utf-8")

                result = self.scan(*TREE)

                self.assert_rejected(result, BASELINE_ERROR)

    def test_rejects_unapproved_config(self):
        with (self.repo / POLICY).open("a", encoding="utf-8") as file:
            file.write('\n[[allowlists]]\npaths = ["fixture.txt"]\n')

        result = self.scan(*TREE)

        self.assert_rejected(result, POLICY_ERROR)

    def test_clean_history_passes(self):
        tip = self.git("rev-parse", "HEAD")

        result = self.scan(*HISTORY, base=tip)

        self.assertEqual(result.returncode, 0)

    def test_detects_secret_removed_before_tip(self):
        base = self.git("rev-parse", "HEAD")
        (self.repo / "fixture.txt").write_text(SYNTHETIC + "\n", encoding="utf-8")
        self.git("add", "fixture.txt")
        self.git("commit", "--quiet", "-m", "Add synthetic fixture")
        self.git("rm", "fixture.txt")
        self.git("commit", "--quiet", "-m", "Remove synthetic fixture")

        result = self.scan(*HISTORY, base=base)

        self.assert_rejected(result, GIT_ERROR)


class SecretScanWorkflowTest(unittest.TestCase):
    def setUp(self):
        workflow = ROOT / ".github/workflows/secret-scan.yml"
        self.steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["prek-secrets"]["steps"]

    def test_checkout_is_pinned_by_commit(self):
        checkout = self.steps[0]["uses"]

        self.assertRegex(checkout, r"^actions/checkout@[0-9a-f]{40}$")

    def test_runs_verified_prek_from_development_requirements(self):
        commands = [step["run"] for step in self.steps if "run" in step]

        self.assertRegex(commands[1], r"^python -m tools\.git_hooks install --expected-sha256 [0-9a-f]{64}$")

    def test_scans_with_the_verified_executable(self):
        commands = [step["run"] for step in self.steps if "run" in step]

        self.assertEqual(
            [commands[0], *commands[2:4]],
            [
                "python -m pip install -r requirements-dev.txt",
                ".git/agent-skills-hooks/prek run gitleaks-tree --stage manual --all-files",
                ".git/agent-skills-hooks/prek run gitleaks-history --stage manual --all-files",
            ],
        )


if __name__ == "__main__":
    unittest.main()
