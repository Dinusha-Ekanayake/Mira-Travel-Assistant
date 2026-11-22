"""The supplied dataset must stay byte-for-byte unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.dataset.manifest import compute_manifest

pytestmark = pytest.mark.dataset

MANIFEST = Path(__file__).parent.parent / "fixtures" / "dataset_manifest.json"


def test_dataset_matches_recorded_manifest(dataset_root: Path) -> None:
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert compute_manifest(dataset_root) == expected
