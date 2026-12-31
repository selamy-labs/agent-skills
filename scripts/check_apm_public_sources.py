#!/usr/bin/env python3
"""Verify apm.yml declares only local public content with no restricted sources."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.apm_policy import validate_apm_manifest

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root containing apm.yml")
    args = parser.parse_args(argv)

    findings = validate_apm_manifest(args.root)
    if findings:
        print("APM public-source check failed:", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        return 1
    print("APM public-source check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
