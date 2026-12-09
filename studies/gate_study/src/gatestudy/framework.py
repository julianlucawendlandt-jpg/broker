"""The only module that imports the framework (isolation rule 2).

Only public names, only from `core` and `evalcore`. `core_holm` is used by the framework pin
tests (G-7, pin 2) to check that `evalcore.stats.holm` agrees with `core.verdict.holm`.
"""
try:
    import core
    import evalcore  # noqa: F401  (checked here so the error names both setups)
except ImportError as err:
    raise ImportError(
        "gatestudy needs the framework packages core and evalcore: put <repo>/src on "
        r"PYTHONPATH (PowerShell: $env:PYTHONPATH = 'src;studies\gate_study\src'), "
        "or pip install -e the framework") from err

from core import __version__ as CORE_VERSION
from core.identifiability import TOL, contrast_se, contrast_status, spectrum
from core.numerics import percentile_interval
from core.power import wilson
from core.rng import derive, derive_seed
from core.types import FrozenMap, Verdict
from core.verdict import holm as core_holm
from evalcore import __version__ as EVALCORE_VERSION
from evalcore.compare import evidence as case_paired_evidence
from evalcore.stats import holm
from evalcore.types import OVERALL, EvalData, EvalSpec
from evalcore.verdict import comparison as comparison_verdict

FRAMEWORK_FILE = core.__file__     # locates the framework checkout for provenance (git commit)

__all__ = ["CORE_VERSION", "EVALCORE_VERSION", "FRAMEWORK_FILE", "OVERALL", "TOL", "EvalData",
           "EvalSpec", "FrozenMap", "Verdict", "case_paired_evidence", "comparison_verdict",
           "contrast_se", "contrast_status", "core_holm", "derive", "derive_seed", "holm",
           "percentile_interval", "spectrum", "wilson"]
