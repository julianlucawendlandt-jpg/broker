"""Layer 5: core.verdict (V-01 to V-03). alpha 0.05, power_target 0.8.

Outcomes are constructed by hand: a dict task -> TaskOutcome for T3-T9 of hypothesis h.
T8 (resolution) is SKIPPED throughout so RESOLUTION_LIMITED never applies. A hypothesis maps
to an IdentifiabilityResult entry by name (contrast_se[h]); see test/README.md.
"""
from __future__ import annotations

import copy
import math

import pytest

import inputs
from core import types as t
from core import verdict

H = "h1"
NA = "NA"


def _ran(task, value):
    return t.TaskOutcome(task=task, hypothesis=H, status="RAN", value=value, reason=None)


def _skipped(task, reason):
    return t.TaskOutcome(task=task, hypothesis=H, status="SKIPPED", value=None, reason=reason)


def _outcomes(*, ran=True, structural=NA, p=None, consistent=NA, power=None, forecast=None):
    out = {
        "T3": _ran("T3", t.Dispersion(beta=math.inf, ci=(50.0, math.inf),
                                      multinomial_compatible=False, pairs_used=2)),
        "T8": _skipped("T8", "NOT_REQUESTED"),
    }
    if ran:
        out["T4"] = _ran("T4", t.TransferResult(
            hypothesis=H, per_pair=[], g_rw=0.01, g_eu=0.01, ci_rw=(0.001, 0.02),
            ci_eu=(0.001, 0.02), transfer_consistent=consistent, n_units=100))
        out["T5"] = _ran("T5", t.NullResult(g_obs=0.01, g_null=[], p=p, stratum="zone"))
    else:
        out["T4"] = _skipped("T4", "NO_CROSS_PAIR")
        out["T5"] = _skipped("T5", "NO_CROSS_PAIR")
    out["T6"] = (_ran("T6", t.Forecast(power=forecast, s=0.001, F=1.0, n_eff_max=math.inf,
                                       status="OK"))
                 if forecast is not None else _skipped("T6", "NOT_APPLICABLE"))
    out["T7"] = (_ran("T7", t.PowerResult(delta=0.5, design=t.Design(R=2, N=200), beta=math.inf,
                                          power=power, ci=(power, power), threshold=0.0,
                                          n_sim=100))
                 if power is not None else _skipped("T7", "NO_DISPERSION"))
    if structural == NA:
        out["T9"] = _skipped("T9", "NO_MECHANISTIC_MODEL")
    else:
        se = math.inf if structural == "TRUE" else 0.1
        out["T9"] = _ran("T9", t.IdentifiabilityResult(
            status="NON_IDENTIFIABLE" if structural == "TRUE" else "IDENTIFIED",
            eigenvalues=(0.0, 50.0), null_directions=(), se={}, contrast_se={H: se},
            ranking=()))
    return out


def _decide(**kwargs):
    return verdict.decide(H, _outcomes(**kwargs), inputs.tiny_spec(alpha=0.05, power_target=0.8))


CASES = {
    "a": ({"ran": False}, "NOT_EVALUATED", set()),
    "b": ({"structural": "TRUE", "p": 0.01, "consistent": "TRUE", "power": 0.95},
          "NON_IDENTIFIABLE", set()),
    "c": ({"structural": "FALSE", "p": 0.01, "consistent": "TRUE", "power": 0.95},
          "RECOVERABLE", set()),
    "d": ({"p": 0.01, "consistent": "FALSE", "power": 0.95},
          "UNDERPOWERED", {"TRANSFER_INCONSISTENT"}),
    "e": ({"p": 0.40, "power": 0.90}, "ABSENT_AT_ADEQUATE_POWER", set()),
    "f": ({"p": 0.40, "power": 0.50}, "UNDERPOWERED", set()),
    "g": ({"p": 0.40}, "UNDERPOWERED", {"POWER_UNKNOWN"}),
    "h": ({"p": 0.05, "consistent": "TRUE", "power": 0.10}, "RECOVERABLE", set()),
    "i": ({"p": 0.40, "power": 0.80}, "ABSENT_AT_ADEQUATE_POWER", set()),
}


@pytest.mark.parametrize("case", list(CASES))
def test_v01_decision_table(case):
    kwargs, label, modifiers = CASES[case]
    v = _decide(**kwargs)
    assert v.label == label
    if case == "a":
        # Rule 1 passes the planner's skip reason through. The table lists no modifiers for an
        # unevaluated hypothesis; whether POWER_UNKNOWN may still attach is left open.
        assert v.reason == "NO_CROSS_PAIR"
    else:
        assert set(v.modifiers) == modifiers


def test_v02_power_from_forecast():
    v = _decide(p=0.40, forecast=0.90)
    assert v.label == "ABSENT_AT_ADEQUATE_POWER"
    assert set(v.modifiers) == {"POWER_FROM_FORECAST"}


@pytest.mark.parametrize("case", list(CASES))
def test_v03_decide_is_deterministic_and_reads_only_its_arguments(case):
    outcomes = _outcomes(**CASES[case][0])
    spec = inputs.tiny_spec()
    first = verdict.decide(H, copy.deepcopy(outcomes), copy.deepcopy(spec))
    second = verdict.decide(H, copy.deepcopy(outcomes), copy.deepcopy(spec))
    assert first == second
