#!/usr/bin/env python3
"""Check or regenerate derived copies (README skill catalog and manifest copies)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    from tools.generated_copies import sync_generated_copies, validate_generated_copies
except ModuleNotFoundError:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.generated_copies import sync_generated_copies, validate_generated_copies


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true", help="Regenerate derived copies from their sources")
    parser.add_argument("--check", action="store_true", help="Fail if any derived copy differs from its source")
    parser.add_argument("--version", default=None, help="Explicit version to stamp when --write is set")
    parser.add_argument(
        "--expected-version",
        default=None,
        help="Explicit expected version when checking version sync",
    )
    parser.add_argument(
        "--check-links",
        action="store_true",
        help="Also verify generated README links return HTTP 2xx/3xx over the network",
    )
    args = parser.parse_args(argv)

    if args.write:
        sync_generated_copies(args.repo_root, version=args.version)

    errors = validate_generated_copies(
        args.repo_root,
        expected_version=args.expected_version,
        check_links=args.check_links,
    )
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print("All generated copies match their sources.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
