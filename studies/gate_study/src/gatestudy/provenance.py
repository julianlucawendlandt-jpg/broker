"""Provenance of every run (SPEC 8.5) and the preregistration lock (SPEC 8.2).

provenance.json in results/<stage>/ holds one entry per subcommand: the gatestudy, core and
evalcore versions, the framework's git commit, whether its src/ is clean, the config sha256, the
command line, package versions, platform, root seed and UTC start and end times.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import StudyConfig
from .framework import CORE_VERSION, EVALCORE_VERSION, FRAMEWORK_FILE

STUDY_ROOT = Path(__file__).resolve().parents[2]          # studies/gate_study
PACKAGE_DIR = Path(__file__).resolve().parent              # src/gatestudy
FRAMEWORK_SRC = Path(FRAMEWORK_FILE).resolve().parents[1]  # <repo>/src (the dir holding core)
LOCK_FILE = STUDY_ROOT / "PREREGISTRATION.md"
SPEC_FILE = STUDY_ROOT / "SPEC.md"
LOCK_BEGIN, LOCK_END = "<!-- lock:begin -->", "<!-- lock:end -->"


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(FRAMEWORK_SRC), *args], capture_output=True,
                             text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def framework_commit() -> str:
    out = _git("rev-parse", "HEAD")
    return out.strip() if out else "UNKNOWN"


def framework_src_clean() -> bool | None:
    """True if `git status --porcelain -- .` in the framework's src/ is empty; None when the
    framework is not in a git checkout."""
    out = _git("status", "--porcelain", "--", ".")
    return None if out is None else out.strip() == ""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def package_hashes() -> dict[str, str]:
    """sha256 of every file of src/gatestudy, by sorted relative path (caches excluded)."""
    out = {}
    for p in sorted(PACKAGE_DIR.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            out[p.relative_to(PACKAGE_DIR).as_posix()] = sha256_file(p)
    return dict(sorted(out.items()))


def versions() -> dict[str, str]:
    import numpy
    import scipy
    import sklearn
    import yaml
    return {"python": platform.python_version(), "numpy": numpy.__version__,
            "scipy": scipy.__version__, "scikit-learn": sklearn.__version__,
            "pyyaml": yaml.__version__}


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def record(results_dir: Path, command: str, cfg: StudyConfig, start: str,
           extra: dict[str, Any] | None = None) -> None:
    """Add or replace this command's entry in results_dir/provenance.json."""
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / "provenance.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    doc[command] = {
        "gatestudy": __version__, "core": CORE_VERSION, "evalcore": EVALCORE_VERSION,
        "framework_commit": framework_commit(), "framework_src_clean": framework_src_clean(),
        "config": str(cfg.path), "config_sha256": hashlib.sha256(
            cfg.text.encode("utf-8")).hexdigest(),
        "command_line": sys.argv, "versions": versions(), "platform": platform.platform(),
        "root_seed": cfg.root_seed, "stage": cfg.stage, "start_utc": start, "end_utc": now(),
        **(extra or {})}
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# --- lock --------------------------------------------------------------------------------------

def section3() -> str:
    """Section 3 of the spec, verbatim (from SPEC.md, up to the next level-2 heading)."""
    text = SPEC_FILE.read_text(encoding="utf-8")
    m = re.search(r"^## 3\. .*?(?=^## 4\. )", text, re.DOTALL | re.MULTILINE)
    if not m:
        raise RuntimeError(f"section 3 not found in {SPEC_FILE}")
    return m.group(0).rstrip() + "\n"


def lock_record(cfg: StudyConfig) -> dict[str, Any]:
    return {"config": cfg.path.name, "config_sha256": hashlib.sha256(
                cfg.text.encode("utf-8")).hexdigest(),
            "package_sha256": package_hashes(), "framework_commit": framework_commit(),
            "versions": versions()}


def write_lock(cfg: StudyConfig) -> Path:
    rec = lock_record(cfg)
    body = (f"# Preregistration: gate study\n\nLocked {now()} (UTC).\n\n"
            f"Framework commit `{rec['framework_commit']}`. Python {rec['versions']['python']}, "
            f"numpy {rec['versions']['numpy']}, scipy {rec['versions']['scipy']}, scikit-learn "
            f"{rec['versions']['scikit-learn']}.\n\n"
            f"`decide` and `analyse` on MAIN recompute the hashes below and refuse to run if "
            f"any differ.\n\n{LOCK_BEGIN}\n```json\n{json.dumps(rec, indent=2, sort_keys=True)}"
            f"\n```\n{LOCK_END}\n\n---\n\n{section3()}")
    LOCK_FILE.write_text(body, encoding="utf-8", newline="\n")
    return LOCK_FILE


def check_lock(cfg: StudyConfig) -> list[str]:
    """Differences between the lock and the current config, package and framework commit."""
    if not LOCK_FILE.exists():
        return [f"{LOCK_FILE.name} does not exist: run `lock` first"]
    text = LOCK_FILE.read_text(encoding="utf-8")
    m = re.search(re.escape(LOCK_BEGIN) + r"\s*```json\s*(.*?)```\s*" + re.escape(LOCK_END),
                  text, re.DOTALL)
    if not m:
        return [f"{LOCK_FILE.name}: no lock record"]
    locked = json.loads(m.group(1))
    now_rec = lock_record(cfg)
    problems = []
    if locked["config_sha256"] != now_rec["config_sha256"]:
        problems.append(f"{cfg.path.name} changed since the lock")
    a, b = locked["package_sha256"], now_rec["package_sha256"]
    for f in sorted(set(a) | set(b)):
        if a.get(f) != b.get(f):
            problems.append(f"src/gatestudy/{f} changed since the lock")
    if locked["framework_commit"] != now_rec["framework_commit"]:
        problems.append("the framework commit changed since the lock")
    for k in ("python", "numpy", "scipy", "scikit-learn"):
        if locked["versions"][k] != now_rec["versions"][k]:
            problems.append(f"{k} {now_rec['versions'][k]} differs from the locked "
                            f"{locked['versions'][k]}")
    return problems
