"""Unit tests for tools.naming — skill name and frontmatter validation."""

from __future__ import annotations

import itertools
import subprocess
from pathlib import Path

import pytest
import yaml

from tools.naming import (
    NAME_RE,
    SKILL_RE,
    find_stray_skill_files,
    is_canonical_skill_relpath,
    parse_frontmatter,
    validate_all_skills,
    validate_skill,
)


def _skill(text: str, dirname: str = "my-skill") -> tuple[str, Path]:
    return text, Path(f"skills/{dirname}/SKILL.md")


class TestNameRegex:
    def test_kebab_case_valid(self) -> None:
        assert NAME_RE.fullmatch("my-cool-skill")
        assert NAME_RE.fullmatch("a")
        assert NAME_RE.fullmatch("data-connector-building")

    def test_uppercase_rejected(self) -> None:
        assert NAME_RE.fullmatch("MySkill") is None

    def test_underscore_rejected(self) -> None:
        assert NAME_RE.fullmatch("my_skill") is None

    def test_leading_digit_rejected(self) -> None:
        assert NAME_RE.fullmatch("1skill") is None

    def test_empty_rejected(self) -> None:
        assert NAME_RE.fullmatch("") is None

    def test_trailing_hyphen_rejected(self) -> None:
        assert NAME_RE.fullmatch("skill-") is None


class TestParseFrontmatter:
    def test_valid_frontmatter(self) -> None:
        text = "---\nname: my-skill\ndescription: A test skill\n---\nBody."
        data = parse_frontmatter(text, Path("test"))
        assert data["name"] == "my-skill"
        assert data["description"] == "A test skill"

    def test_blank_lines_in_frontmatter(self) -> None:
        text = "---\nname: my-skill\n\ndescription: A test skill\n---\nBody."
        data = parse_frontmatter(text, Path("test"))
        assert data["name"] == "my-skill"
        assert data["description"] == "A test skill"

    def test_metadata_mapping_is_valid(self) -> None:
        text = "---\nname: my-skill\ndescription: A test skill\nmetadata:\n  author: test\n---\nBody."
        data = parse_frontmatter(text, Path("test"))
        assert data["metadata"] == {"author": "test"}

    def test_missing_frontmatter_raises(self) -> None:
        with pytest.raises(ValueError, match="missing YAML frontmatter"):
            parse_frontmatter("no frontmatter here", Path("test"))

    def test_malformed_line_raises(self) -> None:
        with pytest.raises(ValueError, match="malformed frontmatter"):
            parse_frontmatter("---\nbadline\n---\nbody", Path("test"))

    def test_missing_body_raises(self) -> None:
        with pytest.raises(ValueError, match="missing skill body"):
            parse_frontmatter("---\nname: my-skill\ndescription: A test skill\n---\n", Path("test"))

    def test_duplicate_key_raises(self) -> None:
        text = "---\nname: my-skill\nname: other\ndescription: A test skill\n---\nBody."
        with pytest.raises(ValueError, match="duplicate frontmatter key"):
            parse_frontmatter(text, Path("test"))

    def test_unsupported_key_raises(self) -> None:
        text = "---\nname: my-skill\ndescription: A test skill\nlicense: MIT\n---\nBody."
        with pytest.raises(ValueError, match="unsupported frontmatter key"):
            parse_frontmatter(text, Path("test"))

    def test_empty_value_raises(self) -> None:
        text = "---\nname: my-skill\ndescription:\n---\nBody."
        with pytest.raises(ValueError, match="empty frontmatter value"):
            parse_frontmatter(text, Path("test"))

    def test_metadata_indentation_required(self) -> None:
        text = "---\nname: my-skill\ndescription: A test skill\n  author: test\n---\nBody."
        with pytest.raises(ValueError, match="malformed frontmatter indentation"):
            parse_frontmatter(text, Path("test"))

    def test_metadata_duplicate_key_raises(self) -> None:
        text = "---\nname: my-skill\ndescription: A test skill\nmetadata:\n  author: test\n  author: other\n---\nBody."
        with pytest.raises(ValueError, match="duplicate metadata key"):
            parse_frontmatter(text, Path("test"))

    def test_unquoted_colon_in_description_rejected_by_strict_yaml(self) -> None:
        text = "---\nname: my-skill\ndescription: Use when testing: strict YAML rejects unquoted colons.\n---\nBody."
        with pytest.raises(ValueError, match="not valid strict YAML"):
            parse_frontmatter(text, Path("test"))
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert any("not valid strict YAML" in err for err in errors)

    def test_quoted_colon_in_description_accepted(self) -> None:
        text = '---\nname: my-skill\ndescription: "Use when testing: quoted colons parse cleanly."\n---\nBody.'
        data = parse_frontmatter(text, Path("test"))
        assert data["description"] == "Use when testing: quoted colons parse cleanly."

    def test_trailing_quote_inside_unquoted_description_preserved(self) -> None:
        text = '---\nname: my-skill\ndescription: Ask "where is the source?"\n---\nBody.'
        data = parse_frontmatter(text, Path("test"))
        assert data["description"] == 'Ask "where is the source?"'

    def test_empty_frontmatter_rejected_as_non_mapping(self) -> None:
        text = "---\n\n---\nBody."
        with pytest.raises(ValueError, match="must parse as a YAML mapping"):
            parse_frontmatter(text, Path("test"))


class TestValidateSkill:
    def test_valid_skill(self) -> None:
        text = "---\nname: my-skill\ndescription: Does a thing\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert errors == []

    def test_missing_name(self) -> None:
        text = "---\ndescription: Does a thing\n---\nBody."
        errors = validate_skill(text, Path("skills/x/SKILL.md"), set())
        assert any("missing name" in e for e in errors)

    def test_missing_description(self) -> None:
        text = "---\nname: my-skill\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert any("missing description" in e for e in errors)

    def test_selamy_prefix_rejected(self) -> None:
        text = "---\nname: selamy-tool\ndescription: Bad prefix\n---\nBody."
        errors = validate_skill(text, Path("skills/selamy-tool/SKILL.md"), set())
        assert any("vendor/tool/noise prefix" in e for e in errors)

    def test_claude_prefix_rejected(self) -> None:
        text = "---\nname: claude-helper\ndescription: Bad prefix\n---\nBody."
        errors = validate_skill(text, Path("skills/claude-helper/SKILL.md"), set())
        assert any("vendor/tool/noise prefix" in e for e in errors)

    def test_ai_prefix_rejected(self) -> None:
        text = "---\nname: ai-thing\ndescription: Bad prefix\n---\nBody."
        errors = validate_skill(text, Path("skills/ai-thing/SKILL.md"), set())
        assert any("vendor/tool/noise prefix" in e for e in errors)

    def test_reserved_term_rejected(self) -> None:
        text = "---\nname: agent\ndescription: Too generic\n---\nBody."
        errors = validate_skill(text, Path("skills/agent/SKILL.md"), set())
        assert any("too generic" in e for e in errors)

    def test_duplicate_name_rejected(self) -> None:
        text = "---\nname: my-skill\ndescription: Dup\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), {"my-skill"})
        assert any("duplicate" in e for e in errors)

    def test_name_dir_mismatch_rejected(self) -> None:
        text = "---\nname: wrong-name\ndescription: Mismatch\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert any("must match directory" in e for e in errors)

    def test_oversized_description_rejected(self) -> None:
        long_desc = " ".join(["word"] * 50)
        text = f"---\nname: my-skill\ndescription: {long_desc}\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert any("concise" in e for e in errors)

    def test_xml_in_description_rejected(self) -> None:
        text = "---\nname: my-skill\ndescription: Use <inject>evil</inject> here\n---\nBody."
        errors = validate_skill(text, Path("skills/my-skill/SKILL.md"), set())
        assert any("XML/HTML" in e for e in errors)

    def test_missing_frontmatter(self) -> None:
        text = "No frontmatter at all."
        errors = validate_skill(text, Path("skills/bad/SKILL.md"), set())
        assert any("missing YAML frontmatter" in e for e in errors)


class TestValidateAllSkills:
    def test_validates_real_skills(self, repo_root: Path) -> None:
        errors, count = validate_all_skills(repo_root)
        assert count > 0
        assert errors == []

    def test_all_real_skills_parse_with_strict_yaml(self, repo_root: Path) -> None:
        skill_files = sorted((repo_root / "skills").glob("*/SKILL.md"))
        assert skill_files
        failures: list[str] = []
        for skill_file in skill_files:
            match = SKILL_RE.match(skill_file.read_text(encoding="utf-8"))
            if not match:
                failures.append(f"{skill_file.parent.name}: missing frontmatter")
                continue
            try:
                parsed = yaml.safe_load(match.group("frontmatter"))
            except yaml.YAMLError as exc:
                failures.append(f"{skill_file.parent.name}: {exc}")
                continue
            if not isinstance(parsed, dict):
                failures.append(f"{skill_file.parent.name}: frontmatter is not a YAML mapping")
        assert failures == []

    def test_empty_dir_reports_no_skills(self, tmp_path: Path) -> None:
        (tmp_path / "skills").mkdir()
        errors, count = validate_all_skills(tmp_path)
        assert count == 0
        assert any("no skills found" in e for e in errors)

    def test_naming_edge_branches(self, tmp_path: Path) -> None:
        from tools.naming import (
            _add_frontmatter_entry,
            _add_metadata_entry,
            _split_frontmatter_entry,
        )

        with pytest.raises(ValueError, match="invalid frontmatter key"):
            _split_frontmatter_entry("invalid key: val", Path("test"), "frontmatter")

        data: dict[str, object] = {}
        with pytest.raises(ValueError, match="empty metadata value"):
            _add_metadata_entry(data, "key:   ", Path("test"))

        data_scalar: dict[str, object] = {"metadata": "not-dict"}
        with pytest.raises(ValueError, match="metadata must be a mapping"):
            _add_metadata_entry(data_scalar, "key: val", Path("test"))

        with pytest.raises(ValueError, match="metadata must be a mapping"):
            _add_frontmatter_entry({}, "metadata: scalar-val", Path("test"))

        with pytest.raises(ValueError, match="malformed frontmatter indentation"):
            parse_frontmatter("---\n name: bad\ndescription: d\n---\nBody.", Path("test"))

        errs = validate_skill(
            "---\nname: Bad_Name\ndescription: d\n---\nBody.",
            Path("skills/Bad_Name/SKILL.md"),
            set(),
        )
        assert any("lowercase descriptive kebab-case" in e for e in errs)

        skill_dir = tmp_path / "skills" / "corrupt-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("not valid frontmatter", encoding="utf-8")
        all_errs, count = validate_all_skills(tmp_path)
        assert count == 1
        assert any("missing YAML frontmatter" in e for e in all_errs)


def _canonical_path_cases() -> list[tuple[str, bool]]:
    roots = ("skills", "tests", "docs", "examples")
    subdirs = ("alpha-skill", "nested/deep", "")
    filenames = ("SKILL.md", "skill.md", "Skill.md", "fixture.md")
    cases = [
        (
            f"{root}/{subdir}/{filename}" if subdir else f"{root}/{filename}",
            root == "skills" and bool(subdir) and "/" not in subdir and filename == "SKILL.md",
        )
        for root, subdir, filename in itertools.product(roots, subdirs, filenames)
    ]
    cases.append(("SKILL.md", False))
    return cases


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _write_files(root: Path, *rel_paths: str) -> None:
    for rel in rel_paths:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("content\n", encoding="utf-8")


class TestStraySkillFiles:
    @pytest.mark.parametrize(("rel_posix", "expected"), _canonical_path_cases())
    def test_property_canonical_skill_relpath_classification(self, rel_posix: str, expected: bool) -> None:
        # Arrange / Act
        result = is_canonical_skill_relpath(rel_posix)
        # Assert
        assert result is expected

    @pytest.mark.parametrize(
        "stray_rel",
        [
            "tests/fixtures/bad-example/SKILL.md",
            "tests/fixtures/bad-example/skill.md",
            "docs/examples/Skill.md",
            "tests/fixtures/dist/bad-example/SKILL.md",
            "node_modules/pkg/SKILL.md",
            ".venv/lib/SKILL.md",
            "pkg/__pycache__/SKILL.md",
            ".pytest_cache/SKILL.md",
            "docs/caf\u00e9/SKILL.md",
            "SKILL.md",
            "skills/SKILL.md",
            "skills/good-skill/nested/SKILL.md",
            "skills/wrong-case/skill.md",
        ],
    )
    def test_validate_all_skills_rejects_stray_skill_file(self, tmp_path: Path, stray_rel: str) -> None:
        # Arrange
        valid_dir = tmp_path / "skills" / "good-skill"
        valid_dir.mkdir(parents=True)
        (valid_dir / "SKILL.md").write_text(
            "---\nname: good-skill\ndescription: Valid test skill.\n---\nBody.\n",
            encoding="utf-8",
        )
        stray_file = tmp_path / stray_rel
        stray_file.parent.mkdir(parents=True, exist_ok=True)
        stray_file.write_text("---\nname: bad\ndescription: Bad example.\n---\nBody.\n", encoding="utf-8")
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "add", "--force", ".")

        # Act
        errors, _count = validate_all_skills(tmp_path)

        # Assert
        assert any(stray_rel in err and "stray skill file" in err for err in errors)

    def test_find_stray_skill_files_ignores_tracked_files_that_are_not_stray(self, tmp_path: Path) -> None:
        # Arrange
        _write_files(tmp_path, "skills/good-skill/SKILL.md", "tests/fixtures/bad-example/fixture.md")
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "add", "--force", ".")

        # Act
        stray = find_stray_skill_files(tmp_path)

        # Assert
        assert stray == []

    @pytest.mark.parametrize("untracked_rel", ["venv/lib/SKILL.md", ".venv/lib/SKILL.md", "node_modules/pkg/SKILL.md"])
    def test_find_stray_skill_files_ignores_untracked_file(self, tmp_path: Path, untracked_rel: str) -> None:
        # Arrange
        _git(tmp_path, "init", "-q")
        _write_files(tmp_path, untracked_rel)

        # Act
        stray = find_stray_skill_files(tmp_path)

        # Assert
        assert stray == []

    def test_validate_all_skills_fails_when_git_cannot_list_files(self, tmp_path: Path) -> None:
        # Arrange: a .git file that points nowhere makes git fail wherever tmp_path lies.
        (tmp_path / ".git").write_text("gitdir: missing\n", encoding="utf-8")

        # Act
        errors, _count = validate_all_skills(tmp_path)

        # Assert
        assert any("cannot list tracked files" in err for err in errors)
