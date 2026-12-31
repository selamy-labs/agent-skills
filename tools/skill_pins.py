"""Pin lockfile schema, verification, generation, and materialization for skills.

Uses Python standard library only so both CI checks and the privileged release
job (which runs without installing third-party packages) can load, verify, and
materialize pinned skills from full 40-character commit hashes and per-file
SHA-256 content hashes.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

LOCKFILE_NAME = "skills.lock.json"
DEFAULT_REPO = "selamy-labs/agent-skills"
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")
SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
RESTRICTED_REPO_RE = re.compile(
    r"(^git@|ssh://|file://|(^|/)internal[-_]|[-_]internal(/|$)|(^|/)\.\.(/|$))",
    re.IGNORECASE,
)
LEGACY_SKILL_SYMLINKS = frozenset({"skills/portfolio-delivery-control/references/state-contract.md"})
VALID_KINDS = frozenset({"wraps a tested script", "written guide"})
TESTED_SCRIPT_SKILLS = frozenset(
    {
        "bazel-ephemeral-sandbox",
        "orchestrate-agy",
        "orchestrate-claude",
        "orchestrate-codex",
        "orchestrate-gemini",
        "portfolio-delivery-control",
    }
)
_FRONTMATTER_RE = re.compile(r"^---\n(?P<frontmatter>.*?)\n---\n(?P<body>.*)$", re.DOTALL)
_ATTRIBUTION_HEADER_RE = re.compile(r"^##\s+(?P<repo>[^\s(]+)\s+\((?P<license>[^)]+)\)\s*$")
_ATTRIBUTION_SOURCE_RE = re.compile(r"^Source:\s+(?P<url>https://\S+)\s*$")
_ATTRIBUTION_ITEM_RE = re.compile(r"^-\s+`(?P<name>[^`]+)`\s+[—-]\s+from upstream(?:'s)?\s+(?P<rest>.+)$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def aggregate_files_sha256(files_map: dict[str, str]) -> str:
    """Compute deterministic aggregate SHA-256 over a mapping of relpath -> file sha256."""
    lines = [f"{files_map[rel]}  {rel}\n" for rel in sorted(files_map)]
    return sha256_bytes("".join(lines).encode("utf-8"))


def is_public_github_repo(repo: str) -> bool:
    """Return True if repo is a clean public GitHub owner/repo slug."""
    if not isinstance(repo, str) or not GITHUB_REPO_RE.fullmatch(repo):
        return False
    return RESTRICTED_REPO_RE.search(repo) is None


def _is_ignored_artifact(path: Path) -> bool:
    return "__pycache__" in path.parts or ".pytest_cache" in path.parts or path.suffix in (".pyc", ".pyo")


def _is_clean_relpath(relpath: str) -> bool:
    if not isinstance(relpath, str) or not relpath or relpath.startswith("/") or "\\" in relpath:
        return False
    parts = Path(relpath).parts
    return bool(parts) and ".." not in parts and "." not in parts


def _hash_skill_path(path: Path, skill_dir: Path, name: str, files_map: dict[str, str]) -> None:
    if _is_ignored_artifact(path):
        return
    rel = path.relative_to(skill_dir).as_posix()
    repo_rel = f"skills/{name}/{rel}"
    if path.is_symlink():
        if repo_rel not in LEGACY_SKILL_SYMLINKS:
            raise ValueError(f"disallowed symlink in skills/: {repo_rel}")
        return
    if path.is_file():
        files_map[rel] = sha256_bytes(path.read_bytes())


def collect_skill_dir_hashes(
    skill_dir: Path,
    *,
    skill_name: str | None = None,
) -> tuple[dict[str, str], str]:
    """Hash every regular file in skill_dir; reject disallowed symlinks."""
    name = skill_name or skill_dir.name
    files_map: dict[str, str] = {}
    for path in sorted(skill_dir.rglob("*")):
        _hash_skill_path(path, skill_dir, name, files_map)
    return files_map, aggregate_files_sha256(files_map)


def entry_files_to_map(files_raw: Any) -> dict[str, str]:
    """Convert a validated lockfile entry 'files' list to {path: sha256}."""
    if not isinstance(files_raw, list):
        raise ValueError("lockfile entry 'files' must be a list of {path, sha256} objects")
    result: dict[str, str] = {}
    for item in files_raw:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("path"), str)
            or not isinstance(item.get("sha256"), str)
        ):
            raise ValueError("lockfile entry 'files' item must have string 'path' and 'sha256'")
        result[item["path"]] = item["sha256"]
    return result


def _check_nonempty_str_fields(obj: dict[str, Any], fields: tuple[str, ...], prefix: str) -> list[str]:
    return [
        f"{prefix}.{key} must be a non-empty string"
        for key in fields
        if not isinstance(obj.get(key), str) or not obj[key].strip()
    ]


def _validate_adapted_from(
    adapted: Any,
    label: str,
    privacy_check: Callable[[str, str], list[str]] | None,
) -> list[str]:
    if adapted is None:
        return []
    if not isinstance(adapted, dict):
        return [f"{label}.adapted_from must be an object or null"]
    errors: list[str] = []
    if not isinstance(adapted.get("repo"), str) or not is_public_github_repo(adapted["repo"]):
        errors.append(f"{label}.adapted_from.repo must be a public GitHub owner/repo")
    if not isinstance(adapted.get("url"), str) or not adapted["url"].startswith("https://"):
        errors.append(f"{label}.adapted_from.url must start with 'https://'")
    errors.extend(_check_nonempty_str_fields(adapted, ("license", "upstream_skill"), f"{label}.adapted_from"))
    if privacy_check is not None:
        errors.extend(privacy_check(json.dumps(adapted, sort_keys=True), f"{label}.adapted_from"))
    return errors


def _validate_file_item(
    item: Any,
    idx: int,
    label: str,
    clean_files: dict[str, str],
) -> tuple[str | None, list[str]]:
    if not isinstance(item, dict):
        return None, [f"{label}.files[{idx}] must be an object with 'path' and 'sha256'"]
    rel = item.get("path")
    digest = item.get("sha256")
    errors: list[str] = []
    if not isinstance(rel, str) or not _is_clean_relpath(rel):
        errors.append(f"{label}.files[{idx}].path must be a clean relative path")
    elif rel in clean_files:
        errors.append(f"{label}.files[{idx}].path duplicates an earlier entry")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        errors.append(f"{label}.files[{idx}].sha256 must be a 64-char lowercase hex SHA-256")
    if not errors and isinstance(rel, str) and isinstance(digest, str):
        clean_files[rel] = digest
        return rel, []
    return None, errors


def _check_entry_files_digest(
    clean_files: dict[str, str],
    total_items: int,
    content_sha: Any,
    label: str,
) -> list[str]:
    if len(clean_files) != total_items or not isinstance(content_sha, str) or not SHA256_RE.fullmatch(content_sha):
        return []
    if aggregate_files_sha256(clean_files) != content_sha:
        return [f"{label}.content_sha256 does not match aggregate files digest"]
    return []


def _validate_entry_files(entry: dict[str, Any], label: str) -> list[str]:
    errors: list[str] = []
    content_sha = entry.get("content_sha256")
    if not isinstance(content_sha, str) or not SHA256_RE.fullmatch(content_sha):
        errors.append(f"{label}.content_sha256 must be a 64-char lowercase hex SHA-256")
    files = entry.get("files")
    if not isinstance(files, list) or not files:
        errors.append(f"{label}.files must be a non-empty sorted list of {{path, sha256}} objects")
        return errors

    clean_files: dict[str, str] = {}
    paths_in_order: list[str] = []
    for idx, item in enumerate(files):
        rel, item_errs = _validate_file_item(item, idx, label, clean_files)
        errors.extend(item_errs)
        if rel is not None:
            paths_in_order.append(rel)

    if paths_in_order != sorted(paths_in_order):
        errors.append(f"{label}.files must be sorted by path")
    if "SKILL.md" not in clean_files:
        errors.append(f"{label}.files must contain 'SKILL.md'")
    errors.extend(_check_entry_files_digest(clean_files, len(files), content_sha, label))
    return errors


def _validate_pin_name(name: Any, idx: int, seen_names: set[str]) -> tuple[str, list[str]]:
    if not isinstance(name, str) or not name.strip():
        return f"{LOCKFILE_NAME}[{idx}]", [f"{LOCKFILE_NAME}[{idx}].name must be a non-empty string"]
    label = f"{LOCKFILE_NAME}:{name}"
    if name in seen_names:
        return label, [f"{label}: duplicate skill pin"]
    seen_names.add(name)
    return label, []


def _validate_pin_identity(entry: dict[str, Any], idx: int, seen_names: set[str]) -> tuple[str, list[str]]:
    label, errors = _validate_pin_name(entry.get("name"), idx, seen_names)
    if not isinstance(entry.get("repo"), str) or not is_public_github_repo(entry["repo"]):
        errors.append(f"{label}.repo must be a public GitHub owner/repo")
    if not isinstance(entry.get("commit"), str) or not COMMIT_SHA_RE.fullmatch(entry["commit"]):
        errors.append(f"{label}.commit must be a full 40-char lowercase hex commit hash")
    if not isinstance(entry.get("path"), str) or not _is_clean_relpath(entry["path"]):
        errors.append(f"{label}.path must be a clean relative path")
    return label, errors


def validate_pin_entry(
    entry: Any,
    idx: int,
    seen_names: set[str],
    *,
    privacy_check: Callable[[str, str], list[str]] | None = None,
) -> list[str]:
    """Validate one skill entry in skills.lock.json."""
    if not isinstance(entry, dict):
        return [f"{LOCKFILE_NAME}[{idx}] must be a JSON object"]
    label, errors = _validate_pin_identity(entry, idx, seen_names)

    for field in ("description", "author", "license"):
        val = entry.get(field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{label}.{field} must be a non-empty string")

    kind = entry.get("kind")
    if kind not in VALID_KINDS:
        errors.append(f"{label}.kind must be one of {sorted(VALID_KINDS)}")

    errors.extend(_validate_entry_files(entry, label))
    errors.extend(_validate_adapted_from(entry.get("adapted_from"), label, privacy_check))
    if privacy_check is not None:
        errors.extend(privacy_check(json.dumps(entry, sort_keys=True), label))
    return errors


def validate_lockfile_data(
    doc: Any,
    *,
    privacy_check: Callable[[str, str], list[str]] | None = None,
) -> list[str]:
    """Validate parsed skills.lock.json data."""
    if not isinstance(doc, dict):
        return [f"{LOCKFILE_NAME}: root must be a JSON object"]
    errors: list[str] = []
    if doc.get("schema_version") != 1:
        errors.append(f"{LOCKFILE_NAME}: schema_version must be 1")
    skills = doc.get("skills")
    if not isinstance(skills, list):
        errors.append(f"{LOCKFILE_NAME}: 'skills' must be a list")
        return errors
    seen: set[str] = set()
    names_in_order: list[str] = []
    for idx, entry in enumerate(skills):
        errors.extend(validate_pin_entry(entry, idx, seen, privacy_check=privacy_check))
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            names_in_order.append(entry["name"])
    if names_in_order != sorted(names_in_order):
        errors.append(f"{LOCKFILE_NAME}: 'skills' entries must be sorted by name")
    return errors


def load_lockfile(repo_root: Path) -> dict[str, Any] | None:
    """Load skills.lock.json from repo_root if present, else return None."""
    lock_path = repo_root / LOCKFILE_NAME
    if not lock_path.is_file():
        return None
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{lock_path}: root must be a JSON object")
    return data


def _unquote_yaml_scalar(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        if val[0] == '"':
            return str(json.loads(val))
        return val[1:-1].replace("''", "'")
    return val


def _extract_description_stdlib(text: str, path: Path) -> str:
    """Extract normalized description from SKILL.md frontmatter using stdlib only."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError(f"{path}: missing YAML frontmatter")
    for line in match.group("frontmatter").splitlines():
        if ":" not in line or line.startswith(" "):
            continue
        key, raw = line.split(":", 1)
        if key.strip() == "description":
            return " ".join(_unquote_yaml_scalar(raw.strip()).split())
    raise ValueError(f"{path}: missing description in frontmatter")


def _parse_attribution_item(
    line: str,
    repo: str | None,
    license_id: str | None,
    url: str | None,
) -> tuple[str, dict[str, str]] | None:
    item = _ATTRIBUTION_ITEM_RE.match(line)
    if not (item and repo and license_id and url):
        return None
    rest = item.group("rest").strip()
    backtick = re.search(r"`([^`]+)`", rest)
    upstream_skill = backtick.group(1) if backtick else rest.split("(", 1)[0].strip()
    return item.group("name").strip(), {
        "repo": repo,
        "url": url,
        "license": license_id,
        "upstream_skill": upstream_skill,
    }


def parse_attribution_file(path: Path) -> dict[str, dict[str, str]]:
    """Parse ATTRIBUTION.md into a mapping of skill_name -> adapted_from metadata."""
    if not path.is_file():
        return {}
    result: dict[str, dict[str, str]] = {}
    current_repo: str | None = None
    current_license: str | None = None
    current_url: str | None = None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        header = _ATTRIBUTION_HEADER_RE.match(line)
        if header:
            current_repo = header.group("repo").strip()
            current_license = header.group("license").strip()
            current_url = f"https://github.com/{current_repo}"
            continue
        src = _ATTRIBUTION_SOURCE_RE.match(line)
        if src:
            current_url = src.group("url").strip()
            continue
        parsed = _parse_attribution_item(line, current_repo, current_license, current_url)
        if parsed is not None:
            result[parsed[0]] = parsed[1]
    return result


def _git_has_commit(repo_root: Path, commit: str) -> bool:
    proc = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _write_tar_file(tf: tarfile.TarFile, member: tarfile.TarInfo, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    extracted = tf.extractfile(member)
    if extracted is None:
        return
    target.write_bytes(extracted.read())
    if member.mode & 0o111:
        os.chmod(target, 0o755)


def _extract_tar_member(tf: tarfile.TarFile, member: tarfile.TarInfo, rel_parts: tuple[str, ...], dest: Path) -> None:
    if ".." in rel_parts or any(p.startswith("/") for p in rel_parts):
        raise RuntimeError(f"Refusing unsafe tar path: {member.name}")
    target = dest.joinpath(*rel_parts)
    if member.isdir():
        target.mkdir(parents=True, exist_ok=True)
    elif member.isfile():
        _write_tar_file(tf, member, target)
    elif member.issym():
        rel_posix = Path(*rel_parts).as_posix()
        if rel_posix not in LEGACY_SKILL_SYMLINKS:
            raise RuntimeError(f"Refusing disallowed symlink in archive: {rel_posix}")


def _extract_tar_bytes(tar_bytes: bytes, dest_dir: Path, *, strip_components: int = 0) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as tf:
        for member in tf.getmembers():
            parts = Path(member.name).parts
            if len(parts) <= strip_components:
                continue
            _extract_tar_member(tf, member, parts[strip_components:], dest_dir)


def _fetch_commit_paths(
    repo_root: Path,
    repo: str,
    commit: str,
    paths: list[str],
    dest_dir: Path,
    *,
    allow_network: bool,
) -> None:
    if not is_public_github_repo(repo):
        raise RuntimeError("Refusing to fetch non-public or invalid repository")
    if not COMMIT_SHA_RE.fullmatch(commit):
        raise RuntimeError("Refusing non-SHA pin commit")
    if repo == DEFAULT_REPO and _git_has_commit(repo_root, commit):
        proc = subprocess.run(
            ["git", "archive", "--format=tar", commit, "--", *paths],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"git archive failed for {commit}: {detail}")
        _extract_tar_bytes(proc.stdout, dest_dir, strip_components=0)
        return
    if not allow_network:
        raise RuntimeError(f"Commit {commit} for {repo} is not present locally and network fetching is disabled")
    url = f"https://github.com/{repo}/archive/{commit}.tar.gz"
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 - strictly validated https://github.com/
        archive_bytes = resp.read()
    _extract_tar_bytes(archive_bytes, dest_dir, strip_components=1)


def _copy_skill_path(path: Path, src_dir: Path, dest_dir: Path, skill_name: str) -> None:
    if _is_ignored_artifact(path):
        return
    rel = path.relative_to(src_dir)
    repo_rel = f"skills/{skill_name}/{rel.as_posix()}"
    if path.is_symlink():
        if repo_rel not in LEGACY_SKILL_SYMLINKS:
            raise ValueError(f"disallowed symlink in skills/: {repo_rel}")
        return
    target = dest_dir / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def _copy_skill_tree(src_dir: Path, dest_dir: Path, skill_name: str) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for path in sorted(src_dir.rglob("*")):
        _copy_skill_path(path, src_dir, dest_dir, skill_name)


def _verify_materialized_entry(entry: dict[str, Any], skill_dir: Path) -> dict[str, str]:
    name = entry["name"]
    actual_files, actual_content_sha = collect_skill_dir_hashes(skill_dir, skill_name=name)
    expected_files = entry_files_to_map(entry["files"])
    expected_content_sha: str = entry["content_sha256"]
    if actual_files != expected_files or actual_content_sha != expected_content_sha:
        missing = sorted(set(expected_files) - set(actual_files))
        extra = sorted(set(actual_files) - set(expected_files))
        changed = sorted(k for k in set(expected_files) & set(actual_files) if actual_files[k] != expected_files[k])
        raise RuntimeError(
            f"Content hash verification failed for pinned skill {name!r} at {entry['repo']}@{entry['commit']}: "
            f"expected {expected_content_sha}, got {actual_content_sha} "
            f"(missing={missing}, extra={extra}, changed={changed})"
        )
    return actual_files


def _local_skill_names(repo_root: Path) -> list[str]:
    skills_dir = repo_root / "skills"
    if not skills_dir.is_dir():
        return []
    return sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md"))


def _is_semver_tagged_head(repo_root: Path) -> bool:
    if not (repo_root / ".git").exists():
        return False
    proc = subprocess.run(
        ["git", "tag", "--points-at", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return False
    return any(re.fullmatch(r"v\d+\.\d+\.\d+", line.strip()) for line in proc.stdout.splitlines())


def _load_validated_pins(repo_root: Path) -> list[dict[str, Any]]:
    lock_doc = load_lockfile(repo_root)
    if lock_doc is None:
        return []
    errs = validate_lockfile_data(lock_doc)
    if errs:
        raise RuntimeError("Invalid skills.lock.json:\n- " + "\n- ".join(errs))
    return list(lock_doc["skills"])


def _materialize_pinned_groups(
    repo_root: Path,
    pinned_entries: list[dict[str, Any]],
    dest_skills_dir: Path,
    *,
    allow_network: bool,
) -> dict[str, dict[str, str]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in pinned_entries:
        grouped.setdefault((entry["repo"], entry["commit"]), []).append(entry)
    result: dict[str, dict[str, str]] = {}
    with tempfile.TemporaryDirectory(prefix="skill-pins-fetch-") as tmp_str:
        tmp_root = Path(tmp_str)
        for idx, ((repo, commit), entries) in enumerate(sorted(grouped.items())):
            fetch_dir = tmp_root / f"src-{idx}"
            paths = sorted({entry["path"] for entry in entries})
            _fetch_commit_paths(repo_root, repo, commit, paths, fetch_dir, allow_network=allow_network)
            for entry in entries:
                src_skill = fetch_dir / entry["path"]
                if not src_skill.is_dir():
                    raise RuntimeError(f"Pinned skill path {entry['path']!r} missing in {repo}@{commit}")
                target_skill = dest_skills_dir / entry["name"]
                _copy_skill_tree(src_skill, target_skill, entry["name"])
                result[entry["name"]] = _verify_materialized_entry(entry, target_skill)
    return result


def materialize_skills(
    repo_root: Path,
    dest_skills_dir: Path,
    *,
    allow_network: bool = True,
    allow_on_disk_overlap: bool | None = None,
) -> dict[str, dict[str, str]]:
    """Materialize pinned + local skills into dest_skills_dir with full SHA-256 verification."""
    pinned_entries = _load_validated_pins(repo_root)
    local_names = _local_skill_names(repo_root)
    pinned_by_name = {entry["name"]: entry for entry in pinned_entries}
    overlap = sorted(set(pinned_by_name) & set(local_names))
    permit_overlap = _is_semver_tagged_head(repo_root) if allow_on_disk_overlap is None else allow_on_disk_overlap
    if overlap and not permit_overlap:
        raise RuntimeError(
            "Skills cannot exist in both skills.lock.json and local skills/ on untagged commits: " + ", ".join(overlap)
        )

    dest_skills_dir.mkdir(parents=True, exist_ok=True)
    result = _materialize_pinned_groups(repo_root, pinned_entries, dest_skills_dir, allow_network=allow_network)
    for name in local_names:
        if name in pinned_by_name:
            _verify_materialized_entry(pinned_by_name[name], repo_root / "skills" / name)
            continue
        target_skill = dest_skills_dir / name
        _copy_skill_tree(repo_root / "skills" / name, target_skill, name)
        files_map, _ = collect_skill_dir_hashes(target_skill, skill_name=name)
        result[name] = files_map
    return result


def _cache_key(repo_root: Path) -> str:
    h = hashlib.sha256()
    h.update(str(repo_root.resolve()).encode("utf-8"))
    lock_path = repo_root / LOCKFILE_NAME
    if lock_path.is_file():
        h.update(lock_path.read_bytes())
    for name in _local_skill_names(repo_root):
        files_map, agg = collect_skill_dir_hashes(repo_root / "skills" / name, skill_name=name)
        h.update(f"{name}:{agg}:{len(files_map)}".encode())
    return h.hexdigest()[:20]


def _cache_matches_lock(cache_skills_dir: Path, lock_doc: dict[str, Any]) -> bool:
    if not cache_skills_dir.is_dir():
        return False
    try:
        for entry in lock_doc.get("skills", ()):
            skill_dir = cache_skills_dir / entry["name"]
            if not skill_dir.is_dir():
                return False
            _verify_materialized_entry(entry, skill_dir)
    except Exception:
        return False
    return True


def ensure_materialized_skills(repo_root: Path, *, allow_network: bool = True) -> Path:
    """Return a verified skills/ directory containing all local and pinned skills.

    When repo_root has no skills.lock.json, returns repo_root / 'skills' directly.
    """
    lock_doc = load_lockfile(repo_root)
    if lock_doc is None:
        return repo_root / "skills"
    key = _cache_key(repo_root)
    cache_root = Path(tempfile.gettempdir()) / f"agent-skills-materialized-{key}"
    cache_skills = cache_root / "skills"
    if _cache_matches_lock(cache_skills, lock_doc) and not _local_skill_names(repo_root):
        return cache_skills
    staging = Path(tempfile.mkdtemp(prefix=f"agent-skills-stage-{key}-"))
    try:
        materialize_skills(repo_root, staging / "skills", allow_network=allow_network)
        if cache_root.exists():
            shutil.rmtree(cache_root, ignore_errors=True)
        try:
            staging.rename(cache_root)
        except OSError:
            if not _cache_matches_lock(cache_skills, lock_doc):
                shutil.copytree(staging / "skills", cache_skills, dirs_exist_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return cache_skills


def _skill_kind(skill_dir: Path, skill_name: str) -> str:
    scripts_dir = skill_dir / "scripts"
    has_scripts = scripts_dir.is_dir() and any(p.is_file() for p in scripts_dir.rglob("*"))
    has_local_tests = (skill_dir / "tests").is_dir() and any(p.is_file() for p in (skill_dir / "tests").rglob("*"))
    if has_scripts and (has_local_tests or skill_name in TESTED_SCRIPT_SKILLS):
        return "wraps a tested script"
    return "written guide"


def generate_lockfile_from_commit(
    repo_root: Path,
    commit: str,
    *,
    repo: str = DEFAULT_REPO,
    author: str = "Selamy Labs",
    default_license: str = "MIT",
) -> dict[str, Any]:
    """Generate a sorted skills.lock.json dictionary pinning every skill at commit."""
    resolved = subprocess.run(
        ["git", "rev-parse", "--verify", f"{commit}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if resolved.returncode != 0:
        raise RuntimeError(f"Cannot resolve commit {commit!r}: {resolved.stderr.strip()}")
    full_sha = resolved.stdout.strip()
    if not COMMIT_SHA_RE.fullmatch(full_sha):
        raise RuntimeError(f"Resolved commit is not a 40-char hex SHA: {full_sha!r}")

    attribution = parse_attribution_file(repo_root / "ATTRIBUTION.md")
    entries: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="skill-pins-gen-") as tmp_str:
        tmp_dir = Path(tmp_str)
        _fetch_commit_paths(repo_root, repo, full_sha, ["skills"], tmp_dir, allow_network=False)
        skills_dir = tmp_dir / "skills"
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            skill_dir = skill_md.parent
            name = skill_dir.name
            files_map, content_sha = collect_skill_dir_hashes(skill_dir, skill_name=name)
            desc = _extract_description_stdlib(skill_md.read_text(encoding="utf-8"), skill_md)
            entries.append(
                {
                    "name": name,
                    "repo": repo,
                    "commit": full_sha,
                    "path": f"skills/{name}",
                    "content_sha256": content_sha,
                    "files": [{"path": rel, "sha256": digest} for rel, digest in sorted(files_map.items())],
                    "description": desc,
                    "author": author,
                    "license": default_license,
                    "kind": _skill_kind(skill_dir, name),
                    "adapted_from": attribution.get(name),
                }
            )
    entries.sort(key=lambda item: item["name"])
    return {"schema_version": 1, "skills": entries}


def _git_local_skill_texts(repo_root: Path, ref: str) -> dict[str, str]:
    skills: dict[str, str] = {}
    ls_proc = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", ref, "skills"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if ls_proc.returncode != 0:
        return skills
    for relpath in ls_proc.stdout.splitlines():
        parts = Path(relpath).parts
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            blob = subprocess.run(
                ["git", "show", f"{ref}:{relpath}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            if blob.returncode == 0:
                skills[parts[1]] = blob.stdout
    return skills


def _pinned_entry_skill_text(repo_root: Path, entry: dict[str, Any], name: str) -> str:
    pin_commit = entry.get("commit", "")
    pin_path = entry.get("path", "")
    if entry.get("repo") == DEFAULT_REPO and COMMIT_SHA_RE.fullmatch(pin_commit):
        pinned_blob = subprocess.run(
            ["git", "show", f"{pin_commit}:{pin_path}/SKILL.md"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if pinned_blob.returncode == 0:
            return pinned_blob.stdout
    desc = entry.get("description", "")
    return f"---\nname: {name}\ndescription: {json.dumps(desc)}\n---\n"


def skill_texts_at_git_ref(repo_root: Path, ref: str) -> dict[str, str]:
    """Return {skill_name: SKILL.md text} for all local and pinned skills at git ref."""
    skills = _git_local_skill_texts(repo_root, ref)
    lock_blob = subprocess.run(
        ["git", "show", f"{ref}:{LOCKFILE_NAME}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if lock_blob.returncode == 0 and lock_blob.stdout.strip():
        doc = json.loads(lock_blob.stdout)
        for entry in doc.get("skills", ()):
            name = entry.get("name")
            if isinstance(name, str) and name not in skills:
                skills[name] = _pinned_entry_skill_text(repo_root, entry, name)
    return skills
