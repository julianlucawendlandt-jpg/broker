"""Layer 2: the default feature spec of the polysome MPRA adapter (`mpra_polysome.default`).

Moved unchanged from `data.adapters.mpra` (separation spec 4.3).

Features are properties of the whole leader crossed with the fraction: a property with c codes
is a feature with c x P columns, one per (code, fraction), so that it can move the leader's
reads between fractions. A property constant over the fractions would cancel in the model's
normaliser. The coding is "code * P + fraction"; -1 (no column) where the leader lacks the
property. Continuous properties are standardised over the kept leaders and give P columns, the
value in the column of the row's fraction.

The functions read one mapping of params: the loader param `structure` and the feature param
`nt_window`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from core import rng

from ... import featurekit as fk
from ...adapters.mpra import MpraRaw
from ...contracts import FeatureSet, HypothesisDef, UnitRecord
from ...featurekit import STOP_CODONS, by_fraction, crossed, gc_fraction, window_codes
from ...featurekit import fold_mfe as mfe
from ..base import register

KOZAK_WINDOW = 5                   # the bases at -5 .. -1 before the CDS start
ORF_CLASSES = ("uaug", "uorf", "uaug_oof", "uaug_if")
SHUFFLED_FROM = "uaug"             # the negative control permutes this property

PARAM_DEFAULTS: dict[str, Any] = {      # the feature params (separation spec 5.1)
    "nt_window": 10,
}
# The feature-owned analysis defaults (separation spec 7.2).
ANALYSIS_DEFAULTS: dict[str, Any] = {
    "baseline_covariates": ("fraction",),
    "strata": None,
    "prior_sd": 1.0,
}


# --- Features (per leader, crossed with the fraction) ------------------------------------------

def orf_classes(seq: str) -> dict[str, bool]:
    """Which kinds of upstream ATG the leader holds (the CDS starts right after it): uaug any
    ATG; uorf an ATG with an in-frame stop inside the leader; uaug_oof / uaug_if an ATG without
    one, out of / in frame with the CDS."""
    out = dict.fromkeys(ORF_CLASSES, False)
    n = len(seq)
    for j in range(n - 2):
        if seq[j:j + 3] != "ATG":
            continue
        out["uaug"] = True
        if any(seq[k:k + 3] in STOP_CODONS for k in range(j + 3, n - 2, 3)):
            out["uorf"] = True
        else:
            out["uaug_if" if (n - j) % 3 == 0 else "uaug_oof"] = True
    return out


def features(raw: MpraRaw, records: Sequence[UnitRecord],
             params: Mapping[str, Any]) -> FeatureSet:
    """Covariate fraction; hypotheses uaug, uorf, uaug_oof, uaug_if, shuffled, kozak, nt, gc,
    and mfe unless structure is "none"; no strata."""
    P, ids = raw.n_positions, [r.id for r in records]
    seqs = [r.meta["seq"] for r in records]
    classes = [orf_classes(s) for s in seqs]
    flags = {c: np.array([k[c] for k in classes], dtype=bool) for c in ORF_CLASSES}
    flags["shuffled"] = rng.derive(0, "mpra", "shuffled").permutation(flags[SHUFFLED_FROM])

    def flag_codes(v: np.ndarray) -> list[np.ndarray]:
        return [np.array([0 if x else -1]) for x in v]

    width = int(params["nt_window"])
    hypotheses = {name: crossed(flag_codes(v), 1, P, ids) for name, v in flags.items()}
    hypotheses["kozak"] = crossed([window_codes(s, KOZAK_WINDOW) for s in seqs],
                                  4 * KOZAK_WINDOW, P, ids)
    hypotheses["nt"] = crossed([window_codes(s, width) for s in seqs], 4 * width, P, ids)
    hypotheses["gc"] = by_fraction([gc_fraction(s) for s in seqs], P, ids)
    if params["structure"] != "none":
        hypotheses["mfe"] = by_fraction([mfe(s) for s in seqs], P, ids)
    covariates = {"fraction": fk.categorical([np.arange(P)] * len(records), P, ids)}
    return FeatureSet(covariates=covariates, hypotheses=hypotheses, strata={})


# --- Catalog -----------------------------------------------------------------------------------

CATALOG: tuple[tuple[str, tuple, str], ...] = (
    ("UAUG", ("uaug",), "an upstream ATG anywhere in the leader"),
    ("UORF", ("uorf",), "an upstream ORF: an ATG with an in-frame stop inside the leader"),
    ("UAUG_OOF", ("uaug_oof",), "an ATG without a stop in the leader, out of frame with the CDS"),
    ("UAUG_IF", ("uaug_if",), "an ATG without a stop in the leader, in frame with the CDS"),
    ("KOZAK", ("kozak",), "the bases at -5 .. -1 before the CDS start"),
    ("NT", ("nt",), "the bases of the last nt_window positions of the leader"),
    ("GC", ("gc",), "the GC content of the leader"),
    ("STRUCTURE", ("mfe",), "the minimum free energy of the folded leader"),
    ("SHUFFLED", ("shuffled",), "negative control: the UAUG labels permuted among the leaders"),
)


def catalog(params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
    """The catalog entries whose components are all `in` available (any container); no
    stratum (the null shuffles the fractions within each leader) and no extra baseline."""
    return [HypothesisDef(name=name, components=comps, plant=fk.trend_plant(name, comps),
                          description=text)
            for name, comps, text in CATALOG if all(c in available for c in comps)]


# --- The feature spec ---------------------------------------------------------------------------

class MpraDefault:
    name = "mpra_polysome.default"
    version = "1.0.0"
    adapter = "mpra_polysome"
    unit_contract = "builtin:mpra_polysome:1.0.0"
    kind = "builtin"
    param_defaults: Mapping[str, Any] = PARAM_DEFAULTS
    analysis_defaults: Mapping[str, Any] = ANALYSIS_DEFAULTS

    def check_params(self, params: Mapping[str, Any]) -> list[str]:
        return [f"param nt_window = {params['nt_window']} is below 1"] if params[
            "nt_window"] < 1 else []

    def features(self, raw: MpraRaw, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        return features(raw, records, {**loader_params, **params})

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]:
        return catalog({**loader_params, **params}, available)


SPEC = register(MpraDefault(), default=True)
