"""G-2: the smoke stage twice in fresh processes (1 and 4 workers), byte-identical tables equal to
tests/golden/. Minutes; run with `pytest -m slow`."""
from pathlib import Path

import pytest

from gatestudy import checks

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "smoke.yaml"


@pytest.mark.slow
def test_g2_determinism():
    passed, rows = checks.g2(CONFIG)
    assert passed, rows
