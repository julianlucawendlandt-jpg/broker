"""Layer 2: descriptive rates. Each version's success rate, flakiness and failure stages, and
its success rate inside and outside each slice, with case-clustered intervals.

Rates are means over cases of each case's success share, so a case run three times counts once
and the intervals resample cases.
"""
from __future__ import annotations

from collections import Counter

import numpy as np

from . import stats
from .types import EvalData, SliceRate, VersionSummary


def version_records(data: EvalData, version: str) -> np.ndarray:
    return data.version == version


def summary(data: EvalData, version: str, n_boot: int, seed: int) -> VersionSummary:
    rows = version_records(data, version)
    k, n = stats.per_case(data.case[rows], data.success[rows], len(data.cases))
    ran = n > 0
    means = stats.case_means(k[ran], n[ran])
    failed = Counter(s if s else "UNSPECIFIED"
                     for s, ok in zip(data.stage[rows].tolist(), data.success[rows].tolist(),
                                      strict=True) if not ok)
    return VersionSummary(
        version=version, n_cases=int(ran.sum()), n_records=int(rows.sum()),
        n_runs=len(set(data.run[rows].tolist())), success_rate=float(means.mean()),
        ci=stats.bootstrap_mean(means, n_boot, seed, f"summary|{version}"),
        flaky_share=stats.flaky_share(k, n), icc=stats.icc(k, n),
        stages=dict(sorted(failed.items())))


def slice_rate(data: EvalData, version: str, name: str, n_boot: int, seed: int) -> SliceRate:
    rows = version_records(data, version)
    k, n = stats.per_case(data.case[rows], data.success[rows], len(data.cases))
    ran = n > 0
    inside = ran & data.slices[name]
    outside = ran & ~data.slices[name]
    a, b = stats.case_means(k[inside], n[inside]), stats.case_means(k[outside], n[outside])
    key = f"rate|{version}|{name}"

    def mean(x: np.ndarray) -> float:
        return float(x.mean()) if len(x) else float("nan")

    return SliceRate(version=version, slice=name, n_in=int(inside.sum()),
                     n_out=int(outside.sum()), rate_in=mean(a),
                     ci_in=stats.bootstrap_mean(a, n_boot, seed, key + "|in"),
                     rate_out=mean(b),
                     ci_out=stats.bootstrap_mean(b, n_boot, seed, key + "|out"),
                     diff=mean(a) - mean(b),
                     ci_diff=stats.bootstrap_diff(a, b, n_boot, seed, key + "|diff"))
