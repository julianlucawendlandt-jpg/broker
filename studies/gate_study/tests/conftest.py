"""Study tests run on their own: `pytest studies/gate_study/tests` with the framework importable
(PYTHONPATH=src, or an editable install; SPEC 6.2). Thread counts are pinned as in run.py."""
import os
import sys
from pathlib import Path

for _var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[_var] = "1"

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
