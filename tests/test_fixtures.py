"""Fixture tests — deliberately bad skills that gates MUST reject."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.naming import list_tracked_files, validate_skill
from tools.privacy import findings_for_text
from tools.security import findings_for_text as security_findings_for_text

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestFixtureRejections:
    def test_prefixed_name_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "prefixed-name" / "fixture.md"
        text = skill_path.read_text()
        errors = validate_skill(text, skill_path, set())
        assert any("vendor/tool/noise prefix" in e for e in errors)

    def test_leaking_org_name_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "leaking-org-name" / "fixture.md"
        text = skill_path.read_text()
        rel_path = "tests/fixtures/leaking-org-name/fixture.md"
        findings = findings_for_text(text, rel_path)
        assert findings, "org name leak should be caught"

    def test_oversized_description_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "oversized-description" / "fixture.md"
        text = skill_path.read_text()
        errors = validate_skill(text, skill_path, set())
        assert any("concise" in e for e in errors)

    def test_missing_frontmatter_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "missing-frontmatter" / "fixture.md"
        text = skill_path.read_text()
        errors = validate_skill(text, skill_path, set())
        assert any("missing YAML frontmatter" in e for e in errors)

    def test_injection_attempt_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "injection-attempt" / "fixture.md"
        text = skill_path.read_text()
        errors = validate_skill(text, skill_path, set())
        assert any("XML/HTML" in e for e in errors)

    def test_silence_phrase_rejected(self) -> None:
        skill_path = FIXTURES_DIR / "silence-phrase" / "fixture.md"
        text = skill_path.read_text()
        rel_path = "tests/fixtures/silence-phrase/fixture.md"
        findings = findings_for_text(text, rel_path)
        assert any("silence phrase" in f for f in findings)

    def test_malicious_skill_rejected(self) -> None:
        # The known-bad fixture's real content MUST trip the security gate when
        # it appears in a contributed skill path. The fixture's own path is
        # self-scan-excluded (it is an intentional sample), so assert against a
        # representative contributed path to prove the patterns catch it.
        skill_path = FIXTURES_DIR / "malicious-skill" / "fixture.md"
        text = skill_path.read_text()
        findings = security_findings_for_text(text, "skills/contributed/SKILL.md")
        categories = {f.split(": ", 1)[1].split(" —", 1)[0] for f in findings}
        assert {
            "instruction-override",
            "jailbreak-persona",
            "covert-action",
            "exfiltration",
            "obfuscated-exec",
        } <= categories

    def test_malicious_fixture_excluded_from_live_gate(self) -> None:
        # The intentional sample must NOT fail the real scan: its own path is in
        # the scanner's self-scan exclusion set, so it yields zero findings.
        skill_path = FIXTURES_DIR / "malicious-skill" / "fixture.md"
        text = skill_path.read_text()
        rel_path = "tests/fixtures/malicious-skill/fixture.md"
        assert security_findings_for_text(text, rel_path) == []

    @pytest.mark.parametrize(
        "neighbour_path",
        [
            "fixture.md",
            "tests/fixtures/fixture.md",
            "tests/fixtures/new-example/fixture.md",
            "tests/fixtures/malicious-skill/SKILL.md",
            "tests/fixtures/malicious-skill/other.md",
            "tests/fixtures/malicious-skill/Fixture.md",
            "tests/fixtures/malicious-skill/nested/fixture.md",
            "skills/x/tests/fixtures/malicious-skill/fixture.md",
        ],
    )
    def test_malicious_sample_is_found_beside_its_exempt_path(self, neighbour_path: str) -> None:
        # Arrange
        text = (FIXTURES_DIR / "malicious-skill" / "fixture.md").read_text()
        # Act
        findings = security_findings_for_text(text, neighbour_path)
        # Assert
        assert findings != []

    def test_security_exemption_covers_only_the_known_tracked_files(self) -> None:
        # Arrange
        text = (FIXTURES_DIR / "malicious-skill" / "fixture.md").read_text()
        tracked = list_tracked_files(FIXTURES_DIR.parents[1])
        # Act
        exempt = {rel for rel in tracked if not security_findings_for_text(text, rel)}
        # Assert
        assert exempt == {
            "scripts/security_scan.py",
            "scripts/test_security_scan.py",
            "tests/fixtures/malicious-skill/fixture.md",
            "tests/test_security.py",
            "tools/security/__init__.py",
        }

    def test_no_fixture_is_named_skill_md(self) -> None:
        # Arrange / Act: scan all files under tests/fixtures for any case variant of SKILL.md.
        stray_fixtures = sorted(
            p.relative_to(FIXTURES_DIR).as_posix()
            for p in FIXTURES_DIR.rglob("*")
            if p.is_file() and p.name.lower() == "skill.md"
        )
        # Assert: zero fixtures can be discovered as skills by agent installers.
        assert stray_fixtures == []

    def test_real_skills_pass_security_gate(self) -> None:
        # Every shipped skill must be clean under the security scanner.
        skills_dir = FIXTURES_DIR.parents[1] / "skills"
        offenders: list[str] = []
        for skill in sorted(skills_dir.rglob("SKILL.md")):
            rel = skill.relative_to(skills_dir.parents[0]).as_posix()
            offenders.extend(security_findings_for_text(skill.read_text(), rel))
        assert offenders == []
