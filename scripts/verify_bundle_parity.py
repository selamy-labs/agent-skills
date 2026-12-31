#!/usr/bin/env python3
"""Prove byte-for-byte parity of every skill file between Bundle A and Bundle B.

Builds Bundle B from the slim repository + skills.lock.json and compares every
file under ``skills/`` (same filenames, same count, identical raw bytes) against
the published ``v0.83.0`` release bundle and contents list (both verified by
pinned SHA-256 checksums), or against an explicit ``--baseline-bundle``,
``--baseline-contents``, or ``--baseline-ref``. Even a single differing byte
fails.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_apm_bundle  # noqa: E402
from tools.skill_pins import _extract_tar_bytes  # noqa: E402

PUBLISHED_BASELINE_TAG = "v0.83.0"
PUBLISHED_BASELINE_BUNDLE_URL = (
    "https://github.com/selamy-labs/agent-skills/releases/download/v0.83.0/selamy-agent-skills-0.83.0.zip"
)
PUBLISHED_BASELINE_BUNDLE_SHA256 = "ae9a612a24afce42f847c8997a21c470f1798c6c4538da075f72ed60a33039c0"
PUBLISHED_BASELINE_CONTENTS_URL = (
    "https://github.com/selamy-labs/agent-skills/releases/download/v0.83.0/selamy-agent-skills-0.83.0.contents.sha256"
)
PUBLISHED_BASELINE_CONTENTS_SHA256 = "b0c1a22e7b175f8688a01bec5b21f1f75c5b645aaeacd3f6f614fe4ff0e20195"


def _extract_bundle_skills_bytes(bundle_path: Path) -> dict[str, bytes]:
    skills_bytes: dict[str, bytes] = {}
    with zipfile.ZipFile(bundle_path, "r") as zf:
        for info in sorted(zf.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            rel = info.filename.split("/", 1)[1] if "/" in info.filename else info.filename
            if rel.startswith("skills/"):
                skills_bytes[rel] = zf.read(info.filename)
    return skills_bytes


def _count_skills(relpaths: dict[str, object]) -> int:
    return len({rel.split("/")[1] for rel in relpaths if len(rel.split("/")) >= 3 and rel.endswith("/SKILL.md")})


def compare_bundle_skills(bundle_a: Path, bundle_b: Path) -> tuple[list[str], int, int]:
    """Compare every skills/* file in bundle_a and bundle_b byte-for-byte.

    Returns ``(errors, file_count, skill_count)``.
    """
    a_files = _extract_bundle_skills_bytes(bundle_a)
    b_files = _extract_bundle_skills_bytes(bundle_b)
    errors: list[str] = []
    if not a_files:
        errors.append(f"Baseline bundle A contains zero skills/ files: {bundle_a}")
    if not b_files:
        errors.append(f"Built bundle B contains zero skills/ files: {bundle_b}")
    if len(a_files) != len(b_files):
        errors.append(f"Skill file count mismatch: bundle A has {len(a_files)}, bundle B has {len(b_files)}")

    for rel in sorted(set(a_files) - set(b_files)):
        errors.append(f"Missing in bundle B (present in bundle A): {rel}")
    for rel in sorted(set(b_files) - set(a_files)):
        errors.append(f"Unexpected in bundle B (absent in bundle A): {rel}")
    for rel in sorted(set(a_files) & set(b_files)):
        if a_files[rel] != b_files[rel]:
            ha = hashlib.sha256(a_files[rel]).hexdigest()
            hb = hashlib.sha256(b_files[rel]).hexdigest()
            errors.append(f"Byte mismatch in {rel}: bundle A sha256={ha}, bundle B sha256={hb}")

    return errors, len(b_files), _count_skills(b_files)


def _parse_contents_skill_hashes(contents_a_path: Path) -> dict[str, str]:
    a_hashes: dict[str, str] = {}
    for line in contents_a_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        if rel.startswith("skills/"):
            a_hashes[rel] = digest.strip()
    return a_hashes


def compare_bundle_against_contents(contents_a_path: Path, bundle_b: Path) -> tuple[list[str], int, int]:
    """Compare bundle B's skills/* SHA-256 hashes against a published .contents.sha256 file."""
    a_hashes = _parse_contents_skill_hashes(contents_a_path)
    b_files = _extract_bundle_skills_bytes(bundle_b)
    b_hashes = {rel: hashlib.sha256(data).hexdigest() for rel, data in b_files.items()}
    errors: list[str] = []
    if not a_hashes:
        errors.append(f"Baseline contents file contains zero skills/ entries: {contents_a_path}")
    if len(a_hashes) != len(b_hashes):
        errors.append(f"Skill file count mismatch: baseline A has {len(a_hashes)}, bundle B has {len(b_hashes)}")
    errors.extend(f"Missing in bundle B: {rel}" for rel in sorted(set(a_hashes) - set(b_hashes)))
    errors.extend(f"Unexpected in bundle B: {rel}" for rel in sorted(set(b_hashes) - set(a_hashes)))
    errors.extend(
        f"Hash mismatch in {rel}: baseline A={a_hashes[rel]}, bundle B={b_hashes[rel]}"
        for rel in sorted(set(a_hashes) & set(b_hashes))
        if a_hashes[rel] != b_hashes[rel]
    )
    return errors, len(b_files), _count_skills(b_files)


def _download_verified_asset(url: str, expected_sha256: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 - pinned https://github.com/ release URL
        data = resp.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha256:
        raise RuntimeError(
            f"Published baseline checksum mismatch for {dest.name}: expected {expected_sha256}, got {actual}"
        )
    dest.write_bytes(data)
    return dest


def _checkout_baseline_tree(repo_root: Path, ref: str, dest: Path) -> None:
    proc = subprocess.run(
        ["git", "archive", "--format=tar", ref],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git archive failed for baseline ref {ref!r}: {detail}")
    _extract_tar_bytes(proc.stdout, dest, strip_components=0)


def _verify_against_published_baseline(bundle_b: Path, tmp: Path) -> tuple[list[str], int, int]:
    pub_dir = tmp / "published-baseline"
    pub_zip = _download_verified_asset(
        PUBLISHED_BASELINE_BUNDLE_URL,
        PUBLISHED_BASELINE_BUNDLE_SHA256,
        pub_dir / f"selamy-agent-skills-{PUBLISHED_BASELINE_TAG.removeprefix('v')}.zip",
    )
    pub_contents = _download_verified_asset(
        PUBLISHED_BASELINE_CONTENTS_URL,
        PUBLISHED_BASELINE_CONTENTS_SHA256,
        pub_dir / f"selamy-agent-skills-{PUBLISHED_BASELINE_TAG.removeprefix('v')}.contents.sha256",
    )
    zip_errors, file_count, skill_count = compare_bundle_skills(pub_zip, bundle_b)
    contents_errors, _, _ = compare_bundle_against_contents(pub_contents, bundle_b)
    combined = zip_errors + [err for err in contents_errors if err not in zip_errors]
    return combined, file_count, skill_count


def verify_parity(
    repo_root: Path,
    *,
    apm_bin: Path | None = None,
    baseline_bundle: Path | None = None,
    baseline_contents: Path | None = None,
    baseline_ref: str | None = None,
    version: str = "0.0.0-parity",
) -> tuple[list[str], int, int]:
    """Build bundle B from repo_root and verify byte-for-byte parity with baseline A."""
    with tempfile.TemporaryDirectory(prefix="bundle-parity-") as tmp_str:
        tmp = Path(tmp_str)
        binary = apm_bin if apm_bin is not None else build_apm_bundle._install_pinned_apm(tmp / "apm")
        out_b = tmp / "dist-b"
        bundle_b, _, _, _ = build_apm_bundle.build_bundle(repo_root, out_b, apm_bin=binary, version=version)

        if baseline_bundle is not None:
            return compare_bundle_skills(baseline_bundle, bundle_b)
        if baseline_contents is not None:
            return compare_bundle_against_contents(baseline_contents, bundle_b)
        if baseline_ref is not None:
            base_tree = tmp / "baseline-a"
            _checkout_baseline_tree(repo_root, baseline_ref, base_tree)
            out_a = tmp / "dist-a"
            bundle_a, _, _, _ = build_apm_bundle.build_bundle(base_tree, out_a, apm_bin=binary, version=version)
            return compare_bundle_skills(bundle_a, bundle_b)
        return _verify_against_published_baseline(bundle_b, tmp)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--apm-bin", type=Path, default=None)
    parser.add_argument("--baseline-bundle", type=Path, default=None)
    parser.add_argument("--baseline-contents", type=Path, default=None)
    parser.add_argument("--baseline-ref", default=None)
    parser.add_argument("--version", default="0.0.0-parity")
    args = parser.parse_args(argv)

    errors, file_count, skill_count = verify_parity(
        args.repo_root,
        apm_bin=args.apm_bin,
        baseline_bundle=args.baseline_bundle,
        baseline_contents=args.baseline_contents,
        baseline_ref=args.baseline_ref,
        version=args.version,
    )
    if errors:
        print("Bundle A vs Bundle B parity FAILED:", file=sys.stderr)
        for err in errors:
            print(f"- {err}", file=sys.stderr)
        return 1
    print(
        f"Bundle parity PASSED: {file_count}/{file_count} skill files byte-for-byte identical "
        f"({skill_count} skills, baseline {args.baseline_ref or PUBLISHED_BASELINE_TAG})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
