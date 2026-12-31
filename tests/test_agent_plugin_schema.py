"""Tests for tools/agent_plugin_schema.py."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from tools.agent_plugin_schema import (
    validate_agent_plugin_bundle,
    validate_plugin_manifest,
    validate_plugin_manifest_file,
    validate_skills_only_mcp_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
VALID_PLUGIN = {
    "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
    "name": "selamy-agent-skills",
    "version": "0.82.3",
    "description": "Skills only.",
    "author": {"name": "Selamy Labs"},
    "license": "MIT",
    "keywords": ["skills", "agents"],
    "extensions": {"dev.selamy": {"note": "ok"}},
}
VALID_EMPTY_MCP = {
    "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
    "mcpServers": {},
}


def _write_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def test_repo_root_plugin_json_valid() -> None:
    assert validate_plugin_manifest_file(REPO_ROOT / "plugin.json") == []


def test_plugin_manifest_schema_constraints() -> None:
    assert validate_plugin_manifest(VALID_PLUGIN) == []

    bad_schema = dict(VALID_PLUGIN, **{"$schema": "https://example.invalid/wrong.json"})
    assert any("must equal" in e for e in validate_plugin_manifest(bad_schema))

    bad_name_empty = dict(VALID_PLUGIN, name="")
    assert any("minLength" in e for e in validate_plugin_manifest(bad_name_empty))

    bad_name_long = dict(VALID_PLUGIN, name="a" * 65)
    assert any("maxLength" in e for e in validate_plugin_manifest(bad_name_long))

    bad_name_pattern = dict(VALID_PLUGIN, name="Bad--Name")
    assert any("does not match pattern" in e for e in validate_plugin_manifest(bad_name_pattern))

    bad_name_newline = dict(VALID_PLUGIN, name="selamy-agent-skills\n")
    assert any("does not match pattern" in e for e in validate_plugin_manifest(bad_name_newline))

    bad_extra = dict(VALID_PLUGIN, mcpServers="./mcp-servers.json")
    assert any("unexpected property" in e for e in validate_plugin_manifest(bad_extra))

    bad_keywords = dict(VALID_PLUGIN, keywords="not-an-array")
    assert any("expected array" in e for e in validate_plugin_manifest(bad_keywords))

    bad_keyword_item = dict(VALID_PLUGIN, keywords=[123])
    assert any("expected string" in e for e in validate_plugin_manifest(bad_keyword_item))

    bad_extensions = dict(VALID_PLUGIN, extensions={"dev.selamy": "not-an-object"})
    assert any("expected object" in e for e in validate_plugin_manifest(bad_extensions))

    assert any("expected object" in e for e in validate_plugin_manifest(["not-a-dict"]))


def test_mcp_manifest_skills_only() -> None:
    assert validate_skills_only_mcp_manifest(VALID_EMPTY_MCP) == []

    non_empty = dict(VALID_EMPTY_MCP, mcpServers={"laneq": {"type": "stdio", "command": "uvx"}})
    assert any("skills-only" in e for e in validate_skills_only_mcp_manifest(non_empty))

    wrong_schema = dict(VALID_EMPTY_MCP, **{"$schema": "wrong"})
    assert any("must equal" in e for e in validate_skills_only_mcp_manifest(wrong_schema))


def test_validate_agent_plugin_bundle(tmp_path: Path) -> None:
    assert any("Missing bundle archive" in e for e in validate_agent_plugin_bundle(tmp_path / "missing.zip"))

    bad_zip = tmp_path / "bad.zip"
    bad_zip.write_text("not a zip", encoding="utf-8")
    assert any("Invalid zip archive" in e for e in validate_agent_plugin_bundle(bad_zip))

    valid_zip = _write_zip(
        tmp_path / "valid.zip",
        {
            "pkg/plugin.json": json.dumps(VALID_PLUGIN),
            "pkg/mcp.json": json.dumps(VALID_EMPTY_MCP),
            "pkg/skills/demo/SKILL.md": "---\nname: demo\ndescription: demo\n---\nBody\n",
        },
    )
    assert validate_agent_plugin_bundle(valid_zip) == []

    missing_parts = _write_zip(tmp_path / "empty.zip", {"pkg/README.md": "hi"})
    errs = validate_agent_plugin_bundle(missing_parts)
    assert any("missing root plugin.json" in e for e in errs)
    assert any("missing skills/*/SKILL.md" in e for e in errs)

    legacy_zip = _write_zip(
        tmp_path / "legacy.zip",
        {
            "pkg/plugin.json": "{broken",
            "pkg/mcp.json": "{broken",
            "pkg/.claude-plugin/plugin.json": "{}",
            "pkg/mcp-servers.json": "{}",
            "pkg/skills/demo/SKILL.md": "body",
        },
    )
    errs2 = validate_agent_plugin_bundle(legacy_zip)
    assert any("disallowed legacy/non-standard file: .claude-plugin/plugin.json" in e for e in errs2)
    assert any("disallowed legacy/non-standard file: mcp-servers.json" in e for e in errs2)
    assert any("bundle plugin.json failed to parse" in e for e in errs2)
    assert any("bundle mcp.json failed to parse" in e for e in errs2)

    dup_zip = tmp_path / "dup.zip"
    with zipfile.ZipFile(dup_zip, "w") as zf:
        zf.writestr("a/plugin.json", json.dumps(VALID_PLUGIN))
        zf.writestr("b/plugin.json", json.dumps(VALID_PLUGIN))
        zf.writestr("a/skills/demo/SKILL.md", "---\nname: demo\ndescription: demo\n---\nBody\n")
    assert any("duplicate relative entry: plugin.json" in e for e in validate_agent_plugin_bundle(dup_zip))
