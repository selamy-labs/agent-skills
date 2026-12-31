"""Public re-export of the single stdlib-only Agent Plugins 1.0.0 validator and privacy scanner.

The canonical implementation lives in ``scripts/build_apm_bundle.py`` so the
privileged release job stays strictly stdlib-only while CI and unit tests
exercise the exact same validation logic.
"""

from __future__ import annotations

from scripts.build_apm_bundle import (
    MCP_SCHEMA_PATH,
    PLUGIN_SCHEMA_PATH,
    PRIVATE_TERMS_ENV,
    RELEASE_BUNDLE_CMD_TEMPLATE,
    RELEASE_TAG_EXPRESSION,
    SCHEMA_DIR,
    VERIFY_BUNDLE_VERSION,
    canonical_bundle_command,
    scan_bundle_archive_privacy,
    scan_unpacked_bundle_dir,
    validate_agent_plugin_bundle,
    validate_plugin_manifest,
    validate_plugin_manifest_file,
    validate_skills_only_mcp_manifest,
)

__all__ = [
    "MCP_SCHEMA_PATH",
    "PLUGIN_SCHEMA_PATH",
    "PRIVATE_TERMS_ENV",
    "RELEASE_BUNDLE_CMD_TEMPLATE",
    "RELEASE_TAG_EXPRESSION",
    "SCHEMA_DIR",
    "VERIFY_BUNDLE_VERSION",
    "canonical_bundle_command",
    "scan_bundle_archive_privacy",
    "scan_unpacked_bundle_dir",
    "validate_agent_plugin_bundle",
    "validate_plugin_manifest",
    "validate_plugin_manifest_file",
    "validate_skills_only_mcp_manifest",
]
