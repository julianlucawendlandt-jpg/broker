"""The preregistration lock (SPEC 8.2), written to a temporary file."""
from pathlib import Path

from gatestudy import provenance
from gatestudy.config import load

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def test_section3_is_verbatim_and_complete():
    s3 = provenance.section3()
    assert s3.startswith("## 3. Research questions and hypotheses")
    assert "| H1 (primary) |" in s3 and "| X7 |" in s3 and "## 4." not in s3


def test_lock_round_trip_and_change_detection(tmp_path, monkeypatch):
    lock = tmp_path / "PREREGISTRATION.md"
    monkeypatch.setattr(provenance, "LOCK_FILE", lock)
    cfg = load(CONFIGS / "main.yaml", strict=False)
    assert provenance.check_lock(cfg) == [f"{lock.name} does not exist: run `lock` first"]
    provenance.write_lock(cfg)
    assert provenance.check_lock(cfg) == []
    assert "## 3. Research questions" in lock.read_text(encoding="utf-8")
    changed = tmp_path / "main.yaml"
    changed.write_text(cfg.text.replace("replicates: 30", "replicates: 31"), encoding="utf-8")
    problems = provenance.check_lock(load(changed, strict=False))
    assert problems == ["main.yaml changed since the lock"]


def test_package_hashes_cover_every_module():
    h = provenance.package_hashes()
    assert "framework.py" in h and "loops/single.py" in h
    assert not any("__pycache__" in k for k in h)
