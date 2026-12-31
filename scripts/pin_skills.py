#!/usr/bin/env python3
"""Generate or update skills.lock.json pinning every skill to a full commit hash."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.skill_pins import LOCKFILE_NAME, generate_lockfile_from_commit  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--commit", required=True, help="Full 40-char commit hash holding skills/")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    doc = generate_lockfile_from_commit(args.repo_root, args.commit)
    out_path = args.output or (args.repo_root / LOCKFILE_NAME)
    out_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(doc['skills'])} skill pins to {out_path} at commit {doc['skills'][0]['commit']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
