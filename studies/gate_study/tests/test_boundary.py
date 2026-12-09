"""G-1: only framework.py imports the framework; no forbidden package, private name or `src.`."""
from gatestudy import checks


def test_package_respects_the_boundary():
    assert checks.boundary_problems() == []


def test_scan_finds_violations(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "framework.py").write_text("from core.types import _freeze\nimport core\n")
    (pkg / "other.py").write_text(
        "import evalcore\nfrom data import x\nfrom src.core import rng\nfrom core import __version__\n")
    problems = checks.boundary_problems(pkg)
    assert any("framework.py: imports a private framework name" in p for p in problems)
    assert any("other.py: imports evalcore; only framework.py may" in p for p in problems)
    assert any("forbidden framework package data" in p for p in problems)
    assert any("`src.` import src.core" in p for p in problems)
    # dunders are public, but importing core outside framework.py is still flagged
    assert sum("other.py: imports core" in p for p in problems) == 1
