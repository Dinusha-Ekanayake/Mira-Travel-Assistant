"""SHA-256 manifest of the supplied dataset, used to prove it is never modified.

Run ``uv run python -m app.dataset.manifest`` only to record the manifest of the
pristine delivery; tests then fail if any byte changes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def compute_manifest(root: Path) -> dict[str, str]:
    manifest = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        manifest[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def main() -> None:
    from app.config import get_settings

    target = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "dataset_manifest.json"
    manifest = compute_manifest(get_settings().dataset_root)
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
