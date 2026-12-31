"""Single-source-of-truth checks and sync helpers for generated repository copies.

Facts live in one place and derived files are generated or stamped from them:
- Plugin version: the git semver tag (``vX.Y.Z``) decided by CI, or the
  untagged development sentinel ``0.0.0-dev`` on non-tagged commits.
- Package metadata (name, description, author, license): root ``plugin.json``.
- Skill names and descriptions: ``skills/*/SKILL.md`` frontmatter.
"""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from tools.naming import parse_frontmatter
from tools.privacy import findings_for_text
from tools.skill_pins import (
    COMMIT_SHA_RE,
    DEFAULT_REPO,
    LOCKFILE_NAME,
    TESTED_SCRIPT_SKILLS,
    ensure_materialized_skills,
    is_public_github_repo,
    load_lockfile,
    validate_lockfile_data,
)

DEV_VERSION = "0.0.0-dev"
SEMVER_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
VALID_VERSION_RE = re.compile(r"^(?:0\.0\.0-dev|\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)\Z")
APM_FIELD_LINE_RE_TEMPLATE = r"^({field}:\s*).+$"
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
_GH_BLOB_RE = re.compile(r"^https://github\.com/([^/]+/[^/]+)/blob/([0-9a-f]{40})/(.+)\Z")
_GH_COMMIT_RE = re.compile(r"^https://github\.com/([^/]+/[^/]+)/commit/([0-9a-f]{40})\Z")

CATALOG_BEGIN = "<!-- BEGIN GENERATED SKILLS CATALOG -->"
CATALOG_END = "<!-- END GENERATED SKILLS CATALOG -->"


def normalize_version(raw: str) -> str:
    """Normalize a tag or version string (strip optional leading 'v')."""
    value = raw.strip()
    if value.startswith("v") and SEMVER_TAG_RE.match(value):
        value = value[1:]
    if not VALID_VERSION_RE.fullmatch(value):
        raise ValueError(f"Invalid version {raw!r}; expected {DEV_VERSION!r} or semantic version (e.g. v0.83.0)")
    return value


def expected_repo_version(repo_root: Path) -> tuple[str | None, list[str]]:
    """Return expected manifest version for repo_root from git tags pointing at HEAD.

    Returns ``(None, [])`` for non-git fixture directories so callers still enforce
    pairwise consistency across manifests without requiring a git repository.
    """
    if not (repo_root / ".git").exists():
        return None, []
    proc = subprocess.run(
        ["git", "tag", "--points-at", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        return None, [f"Failed to read git tags at HEAD: {detail}"]

    semver_tags = sorted({tag.strip()[1:] for tag in proc.stdout.splitlines() if SEMVER_TAG_RE.match(tag.strip())})
    if len(semver_tags) > 1:
        return None, [f"Multiple conflicting semver tags point at HEAD: {', '.join(semver_tags)}"]
    if len(semver_tags) == 1:
        return semver_tags[0], []
    return DEV_VERSION, []


def _load_json_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, f"Failed to parse {path.name}: {exc}"
    if not isinstance(data, dict):
        return None, f"{path.name} root must be a JSON object"
    return data, None


def _load_yaml_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, f"Failed to parse {path.name}: {exc}"
    if not isinstance(data, dict):
        return None, f"{path.name} root must be a YAML mapping"
    return data, None


def _record_manifest_version(
    data: dict[str, Any] | None,
    load_err: str | None,
    label: str,
    versions: dict[str, str],
    errors: list[str],
) -> None:
    if load_err:
        errors.append(load_err)
        return
    if data is None:
        return
    val = data.get("version")
    if isinstance(val, str) and val.strip():
        versions[label] = val.strip()
    else:
        errors.append(f"{label} missing required string field 'version'")


def _collect_marketplace_plugin_versions(
    plugins: Any,
    versions: dict[str, str],
    errors: list[str],
    *,
    require_entry_version: bool,
) -> None:
    if not isinstance(plugins, list):
        return
    for idx, entry in enumerate(plugins):
        if not isinstance(entry, dict):
            continue
        ver = entry.get("version")
        if isinstance(ver, str) and ver.strip():
            versions[f".claude-plugin/marketplace.json (plugins[{idx}])"] = ver.strip()
        elif require_entry_version:
            errors.append(f".claude-plugin/marketplace.json plugins[{idx}] missing required string field 'version'")


def _collect_marketplace_versions(
    repo_root: Path,
    versions: dict[str, str],
    errors: list[str],
) -> None:
    mp_data, mp_err = _load_json_dict(repo_root / ".claude-plugin" / "marketplace.json")
    if mp_err:
        errors.append(mp_err)
        return
    if mp_data is None:
        return
    strict = (repo_root / "apm.yml").is_file() or (repo_root / ".git").exists()
    top_ver = mp_data.get("version")
    if isinstance(top_ver, str) and top_ver.strip():
        versions[".claude-plugin/marketplace.json (top-level)"] = top_ver.strip()
    elif strict:
        errors.append(".claude-plugin/marketplace.json missing required top-level string field 'version'")
    _collect_marketplace_plugin_versions(
        mp_data.get("plugins"),
        versions,
        errors,
        require_entry_version=strict,
    )


def _collect_manifest_versions(repo_root: Path) -> tuple[dict[str, str], list[str]]:
    versions: dict[str, str] = {}
    errors: list[str] = []

    plugin_data, plugin_err = _load_json_dict(repo_root / "plugin.json")
    _record_manifest_version(plugin_data, plugin_err, "plugin.json", versions, errors)

    apm_data, apm_err = _load_yaml_dict(repo_root / "apm.yml")
    _record_manifest_version(apm_data, apm_err, "apm.yml", versions, errors)

    _collect_marketplace_versions(repo_root, versions, errors)
    return versions, errors


def _resolve_target_version(repo_root: Path, expected_version: str | None) -> tuple[str | None, list[str]]:
    if expected_version is None:
        return expected_repo_version(repo_root)
    try:
        return normalize_version(expected_version), []
    except ValueError as exc:
        return None, [str(exc)]


def validate_version_sync(repo_root: Path, expected_version: str | None = None) -> list[str]:
    """Verify plugin.json, apm.yml, and marketplace.json share one version matching the tag or dev sentinel."""
    versions, errors = _collect_manifest_versions(repo_root)
    if not versions:
        return errors

    if len(set(versions.values())) > 1:
        summary = ", ".join(f"{src}={ver!r}" for src, ver in sorted(versions.items()))
        errors.append(f"Version mismatch across manifests (single version rule): {summary}")

    target, target_errors = _resolve_target_version(repo_root, expected_version)
    errors.extend(target_errors)
    if target is None:
        return errors

    for src, ver in sorted(versions.items()):
        if ver != target:
            errors.append(
                f"{src} version {ver!r} does not match expected version {target!r} "
                "(the git tag decides release versions; untagged commits must stay at "
                f"{DEV_VERSION!r})"
            )
    return errors


def _validate_apm_copy(plugin_data: dict[str, Any], repo_root: Path) -> list[str]:
    apm_data, apm_err = _load_yaml_dict(repo_root / "apm.yml")
    if apm_err:
        return [apm_err]
    if apm_data is None:
        return []

    errors: list[str] = []
    author_obj = plugin_data.get("author")
    expected_author = author_obj.get("name") if isinstance(author_obj, dict) else None
    comparisons = (
        ("name", plugin_data.get("name")),
        ("description", plugin_data.get("description")),
        ("author", expected_author),
        ("license", plugin_data.get("license")),
    )
    for field, expected in comparisons:
        if expected is not None and apm_data.get(field) != expected:
            errors.append(f"apm.yml {field} {apm_data.get(field)!r} differs from plugin.json {expected!r}")
    return errors


_PINNED_REF_RE = re.compile(r"^(?:v\d+\.\d+\.\d+|[0-9a-fA-F]{40})\Z")


def _plugin_name_at_git_ref(repo_root: Path, ref: str) -> str | None:
    if not (repo_root / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "show", f"{ref}:.claude-plugin/marketplace.json"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    try:
        mp = json.loads(proc.stdout)
    except Exception:
        return None
    plugins = mp.get("plugins") if isinstance(mp, dict) else None
    if isinstance(plugins, list) and len(plugins) == 1 and isinstance(plugins[0], dict):
        name = plugins[0].get("name")
        return name if isinstance(name, str) and name else None
    return None


def _check_marketplace_source_pin(
    extra_mkts: Any,
    mp_name: str,
    repo_root: Path,
    default_plugin_name: str,
) -> tuple[str, list[str]]:
    if not isinstance(extra_mkts, dict):
        return default_plugin_name, []
    if mp_name not in extra_mkts:
        return default_plugin_name, [f".claude/settings.json extraKnownMarketplaces missing {mp_name!r}"]
    entry = extra_mkts.get(mp_name)
    source = entry.get("source") if isinstance(entry, dict) else None
    if not isinstance(source, dict) or source.get("source") != "github":
        return default_plugin_name, []
    ref = source.get("ref")
    if not isinstance(ref, str) or not _PINNED_REF_RE.fullmatch(ref.strip()):
        return default_plugin_name, [
            f".claude/settings.json extraKnownMarketplaces.{mp_name}.source.ref must pin a semver tag or "
            "40-hex commit SHA (must not follow main)"
        ]
    pinned_name = _plugin_name_at_git_ref(repo_root, ref.strip())
    return pinned_name or default_plugin_name, []


def _validate_settings_plugin_id(repo_root: Path, plugin_name: Any, mp_name: Any) -> list[str]:
    settings_data, settings_err = _load_json_dict(repo_root / ".claude" / "settings.json")
    if settings_err:
        return [settings_err]
    if settings_data is None or not (isinstance(plugin_name, str) and isinstance(mp_name, str)):
        return []
    expected_plugin, errors = _check_marketplace_source_pin(
        settings_data.get("extraKnownMarketplaces"),
        mp_name,
        repo_root,
        plugin_name,
    )
    enabled = settings_data.get("enabledPlugins")
    expected_key = f"{expected_plugin}@{mp_name}"
    if not isinstance(enabled, dict):
        errors.append(".claude/settings.json missing mapping 'enabledPlugins'")
        return errors
    same_mp_keys = sorted(k for k in enabled if k.endswith(f"@{mp_name}"))
    if same_mp_keys != [expected_key] or enabled.get(expected_key) is not True:
        errors.append(
            f".claude/settings.json enabledPlugins entries {same_mp_keys!r} "
            f"must enable generated plugin id {expected_key!r}: true"
        )
    return errors


def _validate_marketplace_entries_description(
    plugins: Any,
    plugin_name: Any,
    plugin_desc: Any,
) -> list[str]:
    if not isinstance(plugins, list) or not isinstance(plugin_name, str) or plugin_desc is None:
        return []
    errors: list[str] = []
    for idx, entry in enumerate(plugins):
        if isinstance(entry, dict) and entry.get("name") == plugin_name and entry.get("description") != plugin_desc:
            errors.append(
                f".claude-plugin/marketplace.json plugins[{idx}].description "
                f"{entry.get('description')!r} differs from plugin.json description {plugin_desc!r}"
            )
    return errors


def _validate_marketplace_copy(plugin_data: dict[str, Any], repo_root: Path) -> list[str]:
    mp_data, mp_err = _load_json_dict(repo_root / ".claude-plugin" / "marketplace.json")
    if mp_err or mp_data is None:
        return [mp_err] if mp_err else []

    errors: list[str] = []
    author_obj = plugin_data.get("author")
    expected_owner = author_obj.get("name") if isinstance(author_obj, dict) else None
    owner_obj = mp_data.get("owner")
    if isinstance(owner_obj, dict) and expected_owner is not None and owner_obj.get("name") != expected_owner:
        errors.append(
            f".claude-plugin/marketplace.json owner.name {owner_obj.get('name')!r} "
            f"differs from plugin.json author.name {expected_owner!r}"
        )
    errors.extend(
        _validate_marketplace_entries_description(
            mp_data.get("plugins"),
            plugin_data.get("name"),
            plugin_data.get("description"),
        )
    )
    errors.extend(_validate_settings_plugin_id(repo_root, plugin_data.get("name"), mp_data.get("name")))
    return errors


def validate_manifest_copies(repo_root: Path) -> list[str]:
    """Verify derived manifest metadata matches root plugin.json."""
    plugin_data, plugin_err = _load_json_dict(repo_root / "plugin.json")
    if plugin_err or plugin_data is None:
        return [plugin_err] if plugin_err else []
    errors = _validate_apm_copy(plugin_data, repo_root)
    errors.extend(_validate_marketplace_copy(plugin_data, repo_root))
    return errors


def _escape_md_cell(text: str) -> str:
    return " ".join(text.split()).replace("|", r"\|")


def _format_source_cell(entry: dict[str, Any]) -> str:
    repo = entry.get("repo", DEFAULT_REPO)
    author = entry.get("author", "Selamy Labs")
    license_id = entry.get("license", "MIT")
    adapted = entry.get("adapted_from")
    if isinstance(adapted, dict) and adapted.get("repo") and adapted.get("url"):
        up_repo = adapted["repo"]
        up_url = adapted["url"]
        up_lic = adapted.get("license", license_id)
        return f"{author}, adapted from [{up_repo}]({up_url}) ({up_lic})"
    if repo == DEFAULT_REPO:
        return f"{author} ({license_id})"
    return f"[{repo}](https://github.com/{repo}) ({author}, {license_id})"


def _local_skill_kind(skill_dir: Path, name: str) -> str:
    scripts_dir = skill_dir / "scripts"
    has_scripts = scripts_dir.is_dir() and any(p.is_file() for p in scripts_dir.rglob("*"))
    has_tests = (skill_dir / "tests").is_dir() and any(p.is_file() for p in (skill_dir / "tests").rglob("*"))
    if has_scripts and (has_tests or name in TESTED_SCRIPT_SKILLS):
        return "wraps a tested script"
    return "written guide"


def _add_local_catalog_rows(repo_root: Path, rows_by_name: dict[str, dict[str, Any]]) -> int:
    skills_dir = repo_root / "skills"
    if not skills_dir.is_dir():
        return 0
    local_count = 0
    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        data = parse_frontmatter(skill_md.read_text(encoding="utf-8"), skill_md)
        name = str(data.get("name", "")).strip()
        if name in rows_by_name:
            continue
        rows_by_name[name] = {
            "name": name,
            "skill_cell": f"[`{name}`](skills/{name}/SKILL.md)",
            "description": _escape_md_cell(str(data.get("description", ""))),
            "source_cell": "Selamy Labs (MIT)",
            "commit_cell": "local",
            "kind": _local_skill_kind(skill_md.parent, name),
        }
        local_count += 1
    return local_count


def _collect_pinned_catalog_rows(repo_root: Path, lock_doc: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    lock_errors = validate_lockfile_data(lock_doc, privacy_check=findings_for_text)
    if lock_errors:
        raise RuntimeError("Invalid skills.lock.json:\n- " + "\n- ".join(lock_errors))
    rows_by_name: dict[str, dict[str, Any]] = {}
    for entry in lock_doc.get("skills", ()):
        repo = entry["repo"]
        if not is_public_github_repo(repo):
            raise RuntimeError("Refusing non-public skill source in catalog")
        commit = entry["commit"]
        path = entry["path"]
        name = entry["name"]
        rows_by_name[name] = {
            "name": name,
            "skill_cell": f"[`{name}`](https://github.com/{repo}/blob/{commit}/{path}/SKILL.md)",
            "description": _escape_md_cell(entry["description"]),
            "source_cell": _format_source_cell(entry),
            "commit_cell": f"[`{commit[:7]}`](https://github.com/{repo}/commit/{commit})",
            "kind": entry["kind"],
        }
    pinned_count = len(rows_by_name)
    local_count = _add_local_catalog_rows(repo_root, rows_by_name)
    return [rows_by_name[k] for k in sorted(rows_by_name)], pinned_count, local_count


def render_skills_catalog(repo_root: Path) -> str:
    """Render the generated skills catalog from skills.lock.json (table) or legacy skills/."""
    lock_doc = load_lockfile(repo_root)
    if lock_doc is not None:
        rows, pinned_count, local_count = _collect_pinned_catalog_rows(repo_root, lock_doc)
        tested = sum(1 for r in rows if r["kind"] == "wraps a tested script")
        guides = len(rows) - tested
        summary = (
            f"**{len(rows)} skills** ({pinned_count} pinned, {local_count} local on main; "
            f"{tested} wrap a tested script, {guides} written guides)."
        )
        lines = [
            CATALOG_BEGIN,
            summary,
            "",
            "| Skill | What it does and when to use it | Source | Commit | Kind |",
            "| --- | --- | --- | --- | --- |",
        ]
        for r in rows:
            lines.append(
                f"| {r['skill_cell']} | {r['description']} | {r['source_cell']} | {r['commit_cell']} | {r['kind']} |"
            )
        lines.append(CATALOG_END)
        return "\n".join(lines)

    skills_dir = repo_root / "skills"
    entries: list[tuple[str, str]] = []
    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        data = parse_frontmatter(skill_md.read_text(encoding="utf-8"), skill_md)
        name = str(data.get("name", "")).strip()
        description = " ".join(str(data.get("description", "")).split())
        entries.append((name, description))
    entries.sort(key=lambda item: item[0])
    lines = [CATALOG_BEGIN]
    for name, description in entries:
        lines.append(f"- `{name}`: {description}")
    lines.append(CATALOG_END)
    return "\n".join(lines)


def _check_url_get(url: str) -> str | None:
    get_req = urllib.request.Request(url, method="GET", headers={"User-Agent": "agent-skills-link-check"})
    try:
        with urllib.request.urlopen(get_req, timeout=20) as resp:  # noqa: S310 - validated https:// URL
            return None if 200 <= resp.status < 400 else f"HTTP {resp.status} for {url}"
    except Exception as exc:
        return f"Failed GET {url}: {exc}"


def _check_url_http(url: str) -> str | None:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "agent-skills-link-check"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - validated https:// URL
            return None if 200 <= resp.status < 400 else f"HTTP {resp.status} for {url}"
    except urllib.error.HTTPError as exc:
        if exc.code == 405:
            return _check_url_get(url)
        return f"HTTP {exc.code} for {url}"
    except Exception as exc:
        return f"Failed HEAD {url}: {exc}"


def _git_object_exists(repo_root: Path, obj_spec: str) -> bool:
    proc = subprocess.run(
        ["git", "cat-file", "-e", obj_spec],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _verify_git_blob_link(repo_root: Path, url: str, repo: str, commit: str, relpath: str) -> str | None:
    if not is_public_github_repo(repo):
        return "README link points to non-public repo"
    if (
        repo == DEFAULT_REPO
        and (repo_root / ".git").exists()
        and not _git_object_exists(repo_root, f"{commit}:{relpath}")
    ):
        return f"README link target missing in git object store: {url}"
    return None


def _verify_git_commit_link(repo_root: Path, url: str, repo: str, commit: str) -> str | None:
    if not is_public_github_repo(repo) or not COMMIT_SHA_RE.fullmatch(commit):
        return "README commit link invalid"
    if (
        repo == DEFAULT_REPO
        and (repo_root / ".git").exists()
        and not _git_object_exists(repo_root, f"{commit}^{{commit}}")
    ):
        return f"README commit link missing in git object store: {url}"
    return None


def _verify_git_link(repo_root: Path, url: str) -> str | None:
    blob_m = _GH_BLOB_RE.match(url)
    if blob_m:
        return _verify_git_blob_link(repo_root, url, *blob_m.groups())
    commit_m = _GH_COMMIT_RE.match(url)
    if commit_m:
        return _verify_git_commit_link(repo_root, url, *commit_m.groups())
    return None


def _check_single_readme_link(repo_root: Path, url: str) -> str | None:
    if url.startswith("https://"):
        return _verify_git_link(repo_root, url)
    if not (repo_root / url).resolve().is_file():
        return f"README local link does not exist: {url}"
    return None


def _collect_http_targets(urls: list[str]) -> list[str]:
    targets: list[str] = []
    seen: set[str] = set()
    sampled_blob_commits: set[tuple[str, str]] = set()
    for url in urls:
        if not url.startswith("https://"):
            continue
        blob_m = _GH_BLOB_RE.match(url)
        if blob_m:
            key = (blob_m.group(1), blob_m.group(2))
            if key in sampled_blob_commits:
                continue
            sampled_blob_commits.add(key)
        if url not in seen:
            seen.add(url)
            targets.append(url)
    return targets


def validate_readme_links(repo_root: Path, *, check_http: bool = False) -> list[str]:
    """Validate every link inside the generated README catalog block."""
    readme_path = repo_root / "README.md"
    if not readme_path.is_file():
        return []
    actual_block, marker_err = _extract_catalog_block(readme_path.read_text(encoding="utf-8"))
    if marker_err or not actual_block:
        return []
    urls = _MD_LINK_RE.findall(actual_block)
    errors = [err for url in urls if (err := _check_single_readme_link(repo_root, url))]
    if check_http:
        errors.extend(err for url in _collect_http_targets(urls) if (err := _check_url_http(url)))
    return errors


def _validate_pinned_descriptions_match_materialized(repo_root: Path) -> list[str]:
    lock_doc = load_lockfile(repo_root)
    if lock_doc is None:
        return []
    skills_dir = ensure_materialized_skills(repo_root)
    errors: list[str] = []
    for entry in lock_doc.get("skills", ()):
        name = entry["name"]
        skill_md = skills_dir / name / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"Materialized SKILL.md missing for pinned skill {name!r}")
            continue
        parsed = parse_frontmatter(skill_md.read_text(encoding="utf-8"), skill_md)
        actual_desc = " ".join(str(parsed.get("description", "")).split())
        locked_desc = " ".join(str(entry.get("description", "")).split())
        if actual_desc != locked_desc:
            errors.append(f"{LOCKFILE_NAME}:{name} description differs from pinned SKILL.md")
    return errors


def _extract_catalog_block(readme_text: str) -> tuple[str | None, str | None]:
    start = readme_text.find(CATALOG_BEGIN)
    end = readme_text.find(CATALOG_END)
    if start == -1 or end == -1 or end < start:
        return None, (
            "README.md missing generated skills catalog markers "
            f"({CATALOG_BEGIN!r} .. {CATALOG_END!r}); run `python scripts/sync_generated_copies.py --write`"
        )
    return readme_text[start : end + len(CATALOG_END)], None


def validate_readme_catalog(repo_root: Path, *, check_links: bool = False) -> list[str]:
    """Fail if the generated skills catalog in README.md differs from its sources."""
    readme_path = repo_root / "README.md"
    has_lock = (repo_root / LOCKFILE_NAME).is_file()
    skills_dir = repo_root / "skills"
    if not has_lock and not skills_dir.is_dir():
        return []
    if not readme_path.is_file():
        if (repo_root / "apm.yml").is_file() or (repo_root / ".git").exists():
            return ["README.md missing (expected generated skills catalog matching skills/*/SKILL.md)"]
        return []
    readme_text = readme_path.read_text(encoding="utf-8")
    actual_block, marker_err = _extract_catalog_block(readme_text)
    if marker_err:
        return [marker_err]
    try:
        expected_block = render_skills_catalog(repo_root)
    except RuntimeError as exc:
        return [str(exc)]
    errors: list[str] = []
    if actual_block != expected_block:
        actual_lines = (actual_block or "").splitlines()
        expected_lines = expected_block.splitlines()
        actual_set = set(actual_lines)
        expected_set = set(expected_lines)
        missing = sorted(expected_set - actual_set)[:5]
        extra = sorted(actual_set - expected_set)[:5]
        errors.append(
            "README.md generated skills catalog differs from skills/*/SKILL.md "
            f"(missing_sample={missing!r}, extra_sample={extra!r}); "
            "run `python scripts/sync_generated_copies.py --write`"
        )
    errors.extend(_validate_pinned_descriptions_match_materialized(repo_root))
    errors.extend(validate_readme_links(repo_root, check_http=check_links))
    return errors


def _replace_yaml_scalar(text: str, field: str, value: str) -> str:
    pattern = re.compile(APM_FIELD_LINE_RE_TEMPLATE.format(field=re.escape(field)), re.MULTILINE)
    escaped_val = yaml.safe_dump({field: value}, sort_keys=False).strip().split(":", 1)[1].strip()
    updated, count = pattern.subn(rf"\g<1>{escaped_val}", text, count=1)
    if count != 1:
        raise RuntimeError(f"Failed to update {field!r} in apm.yml")
    return updated


def stamp_version_manifests(repo_root: Path, version: str) -> None:
    """Write normalized version into plugin.json, apm.yml, and .claude-plugin/marketplace.json."""
    normalized = normalize_version(version)

    plugin_path = repo_root / "plugin.json"
    if plugin_path.is_file():
        plugin_data = json.loads(plugin_path.read_text(encoding="utf-8"))
        plugin_data["version"] = normalized
        plugin_path.write_text(json.dumps(plugin_data, indent=2) + "\n", encoding="utf-8")

    apm_path = repo_root / "apm.yml"
    if apm_path.is_file():
        apm_text = apm_path.read_text(encoding="utf-8")
        apm_path.write_text(_replace_yaml_scalar(apm_text, "version", normalized), encoding="utf-8")

    mp_path = repo_root / ".claude-plugin" / "marketplace.json"
    if mp_path.is_file():
        mp_data = json.loads(mp_path.read_text(encoding="utf-8"))
        mp_data["version"] = normalized
        for entry in mp_data.get("plugins", ()):
            if isinstance(entry, dict):
                entry["version"] = normalized
        mp_path.write_text(json.dumps(mp_data, indent=2) + "\n", encoding="utf-8")


def sync_readme_catalog(repo_root: Path) -> None:
    """Rewrite the generated skills catalog block in README.md from skills/*/SKILL.md."""
    readme_path = repo_root / "README.md"
    readme_text = readme_path.read_text(encoding="utf-8")
    start = readme_text.find(CATALOG_BEGIN)
    end = readme_text.find(CATALOG_END)
    if start == -1 or end == -1 or end < start:
        raise RuntimeError(f"README.md missing generated catalog markers ({CATALOG_BEGIN!r} .. {CATALOG_END!r})")
    rendered = render_skills_catalog(repo_root)
    updated = readme_text[:start] + rendered + readme_text[end + len(CATALOG_END) :]
    readme_path.write_text(updated, encoding="utf-8")


def _sync_apm_metadata(repo_root: Path, plugin_data: dict[str, Any]) -> None:
    apm_path = repo_root / "apm.yml"
    if not apm_path.is_file():
        return
    apm_text = apm_path.read_text(encoding="utf-8")
    author_obj = plugin_data.get("author")
    author_name = author_obj.get("name") if isinstance(author_obj, dict) else None
    for field, val in (
        ("name", plugin_data.get("name")),
        ("description", plugin_data.get("description")),
        ("author", author_name),
        ("license", plugin_data.get("license")),
    ):
        if isinstance(val, str):
            apm_text = _replace_yaml_scalar(apm_text, field, val)
    apm_path.write_text(apm_text, encoding="utf-8")


def _sync_marketplace_metadata(repo_root: Path, plugin_data: dict[str, Any]) -> None:
    mp_path = repo_root / ".claude-plugin" / "marketplace.json"
    if not mp_path.is_file():
        return
    mp_data = json.loads(mp_path.read_text(encoding="utf-8"))
    author_obj = plugin_data.get("author")
    if isinstance(author_obj, dict) and isinstance(author_obj.get("name"), str):
        mp_data["owner"] = {"name": author_obj["name"]}
    for entry in mp_data.get("plugins", ()):
        if isinstance(entry, dict) and entry.get("name") == plugin_data.get("name"):
            if isinstance(plugin_data.get("description"), str):
                entry["description"] = plugin_data["description"]
    mp_path.write_text(json.dumps(mp_data, indent=2) + "\n", encoding="utf-8")


def sync_generated_copies(repo_root: Path, version: str | None = None) -> None:
    """Regenerate README catalog and sync manifest copies from their sources of truth."""
    if (repo_root / "README.md").is_file() and (
        (repo_root / LOCKFILE_NAME).is_file() or (repo_root / "skills").is_dir()
    ):
        sync_readme_catalog(repo_root)

    plugin_data, plugin_err = _load_json_dict(repo_root / "plugin.json")
    if plugin_err or plugin_data is None:
        raise RuntimeError(plugin_err or "Missing plugin.json")

    target_version = version
    if target_version is None:
        inferred, tag_errs = expected_repo_version(repo_root)
        if tag_errs:
            raise RuntimeError("; ".join(tag_errs))
        target_version = inferred or str(plugin_data.get("version", DEV_VERSION))

    _sync_apm_metadata(repo_root, plugin_data)
    _sync_marketplace_metadata(repo_root, plugin_data)
    stamp_version_manifests(repo_root, target_version)


DUPLICATED_SCRIPT_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "skills/orchestrate-agy/scripts/verify_dispatch.sh",
        "skills/orchestrate-claude/scripts/verify_dispatch.sh",
        "skills/orchestrate-codex/scripts/verify_dispatch.sh",
        "skills/orchestrate-gemini/scripts/verify_dispatch.sh",
    ),
)


def _check_duplicated_group(repo_root: Path, group: tuple[str, ...]) -> list[str]:
    existing = [repo_root / rel for rel in group if (repo_root / rel).is_file()]
    if len(existing) < 2:
        return []
    canonical_path = existing[0]
    canonical_bytes = canonical_path.read_bytes()
    return [
        f"Duplicated skill script {candidate.relative_to(repo_root)} differs from "
        f"{canonical_path.relative_to(repo_root)}"
        for candidate in existing[1:]
        if candidate.read_bytes() != canonical_bytes
    ]


def validate_duplicated_skill_scripts(repo_root: Path) -> list[str]:
    """Fail if intentionally duplicated skill helper scripts drift from one another."""
    skills_root = ensure_materialized_skills(repo_root).parent
    errors: list[str] = []
    for group in DUPLICATED_SCRIPT_GROUPS:
        errors.extend(_check_duplicated_group(skills_root, group))
    return errors


def validate_generated_copies(
    repo_root: Path,
    expected_version: str | None = None,
    *,
    check_links: bool = False,
) -> list[str]:
    """Validate every generated/derived copy in repo_root against its source of truth."""
    errors = validate_version_sync(repo_root, expected_version=expected_version)
    errors.extend(validate_manifest_copies(repo_root))
    errors.extend(validate_readme_catalog(repo_root, check_links=check_links))
    errors.extend(validate_duplicated_skill_scripts(repo_root))
    return errors
