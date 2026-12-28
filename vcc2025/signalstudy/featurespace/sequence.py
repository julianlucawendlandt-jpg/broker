"""The framework's own sequence-discovery modules, pointed at the promoter the table extracts.

    python -m signalstudy.featurespace.sequence --tensor <counts.npz> \
        --promoters <promoters.npz> --features <features.tsv> --out <dir>

`KmerAssocModule` and `GappedPairModule` have been specified and unused since the first brief,
because nothing in this study had a `sequence_field` to give them. The feature table now extracts
1,500 bases around every canonical TSS, so they have one.

Both are in `PENDING_MODULES`: built and unit-tested, but not certified for any scheme. They are
reached through `registry.modules(testing=True)` and **their output is exploratory**, which the
report says plainly rather than in a footnote.

What they ask is also worth stating plainly, because it is not the pair question. A unit here is a
knockout and its sequence is its own promoter, so a surviving k-mer says "knockouts whose promoters
share this motif have similar response profiles" - a property of the knocked-out gene alone. The
pair objective would score that at exactly zero. It is a legitimate unit-level question and it is
scored as one; it is not a pair relation, and no row of `relations.tsv` comes from here.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from data.adapters.utils.discovery import Budget, DiscoveryData
from data.discovery import registry

from vcclib.manifest import Manifest
from vcclib.tables import write_table

from ..tensor import CountsTensor

PHASE = "featurespace_sequence"

COLUMNS = ("rank", "module", "label", "canonical_key", "score", "support", "kind")

#: With 292 units the framework's default support floor of 100 units asks a 6-mer to appear in a
#: third of all promoters, which only the most common ones do. Lowered, and recorded.
MIN_SUPPORT = 30

MODULES = ("kmer_assoc", "gapped_pair")

#: Per-module parameter overrides, each with its reason.
#:
#: `gapped_pair` defaults to k = 3 and seeds only on k-mers present in between `min_support` and
#: `n - min_support` units - it needs a pattern whose presence actually varies, since a pattern
#: every unit carries groups nothing. In a 1,500-base promoter every one of the 64 3-mers occurs
#: in all 290 units, so with k = 3 the seed filter is empty and the module returns no candidates
#: at all. At k = 6 presence does vary: `kmer_assoc`'s own 6-mers carry support of 38 to 87 units
#: out of 290. This is the parameter the module needs to run on this data, not a tuned one.
OVERRIDES = {"gapped_pair": {"k": 6}}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="k-mer and gapped-pair discovery over promoters")
    p.add_argument("--tensor", required=True)
    p.add_argument("--promoters", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--root-seed", type=int, default=20251223)
    p.add_argument("--min-support", type=int, default=MIN_SUPPORT)
    p.add_argument("--max-seconds", type=float, default=1800.0)
    p.add_argument("--max-candidates", type=int, default=200)
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    say = (lambda _: None) if args.quiet else (lambda text: print(text, flush=True))
    record = Manifest.start(PHASE, args.root_seed, dict(vars(args)))

    tensor = CountsTensor.load(args.tensor)
    promoters = _load(args.promoters)
    data, kept, missing = _data(tensor, promoters)
    say(f"  units: {len(kept)} of {len(tensor.unit_keys)} knockouts have a promoter"
        f"{f', {len(missing)} without' if missing else ''}")
    if not len(kept):
        raise SystemExit("no knockout has a promoter sequence; is the cache the right one?")

    rows: list[dict[str, Any]] = []
    artifacts: dict[str, Any] = {}
    diagnostics: dict[str, Any] = {}
    offered = registry.modules(testing=True)
    for order, name in enumerate(MODULES):
        module = offered.get(name)
        if module is None:
            diagnostics[name] = {"error": "not offered by the registry"}
            continue
        params = {**module.info.defaults, "min_support": args.min_support,
                  **OVERRIDES.get(name, {})}
        found = module.extract(data, params,
                               Budget(max_seconds=args.max_seconds,
                                      max_candidates=args.max_candidates),
                               np.random.default_rng([args.root_seed, order]))
        diagnostics[name] = dict(found.diagnostics)
        say(f"  {name}: {len(found.candidates)} candidates, {found.diagnostics}")
        for candidate in found.candidates:
            rows.append({"module": name, "label": candidate.label,
                         "canonical_key": candidate.canonical_key,
                         "score": candidate.score, "support": candidate.support,
                         "kind": str(candidate.artifact.get("kind", ""))})
            # The learned artifact is JSON and holds tabs and quotes, which a tab-separated table
            # cannot carry; it goes to its own file, keyed by the same canonical key.
            artifacts[candidate.canonical_key] = dict(candidate.artifact)

    rows.sort(key=lambda r: (-float(r["score"]), str(r["module"]), str(r["label"])))
    for position, row in enumerate(rows, start=1):
        row["rank"] = f"{position:04d}"
    write_table(str(out / "sequence_candidates.tsv"), COLUMNS, rows, sort_by=("rank", "label"))
    record.add_output("sequence_candidates", out / "sequence_candidates.tsv")
    (out / "sequence_artifacts.json").write_text(
        json.dumps(artifacts, indent=2, sort_keys=True), encoding="utf-8")
    record.add_output("sequence_artifacts", out / "sequence_artifacts.json")
    (out / "sequence.json").write_text(json.dumps({
        "phase": PHASE, "root_seed": args.root_seed,
        "exploratory": "both modules are in PENDING_MODULES: built and unit-tested, certified for "
                       "no scheme. Their candidates are exploratory and are not pair relations - "
                       "a k-mer in the knocked-out gene's own promoter is a property of that gene "
                       "alone, which the pair objective scores at exactly zero.",
        "units_scored": len(kept), "units_without_promoter": sorted(missing),
        "promoter_window": promoters["window"], "promoter_source": promoters["source"],
        "min_support": args.min_support, "n_candidates": len(rows),
        "overrides": {k: dict(v) for k, v in OVERRIDES.items()},
        "no_null_computed": "these modules report a gain and no permutation null, so their scores "
                            "are not comparable with relations.tsv and no claim of significance "
                            "is made for them. A k-mer in the knocked-out gene's own promoter is "
                            "also a property of that gene alone, which the pair objective scores "
                            "at exactly zero; these are unit-level candidates only.",
        "diagnostics": diagnostics,
        "counts_tensor": {"digest": tensor.digest, "shape": list(tensor.counts.shape)},
        "environment": {"python": sys.version.split()[0], "numpy": np.__version__},
    }, indent=2, sort_keys=True), encoding="utf-8")
    record.add_output("sequence", out / "sequence.json")
    record.write(str(out / "manifest.json"))
    say(f"  sequence_candidates.tsv: {len(rows)} rows")
    return 0


def _load(path: str | Path) -> dict[str, Any]:
    loaded = np.load(path, allow_pickle=False)
    return {"sequence": dict(zip([str(n) for n in loaded["names"]],
                                 [str(s) for s in loaded["sequence"]], strict=True)),
            "window": [int(loaded["before"]), int(loaded["after"])],
            "source": str(loaded["source"])}


def _data(tensor: CountsTensor, promoters: dict[str, Any]) -> tuple[DiscoveryData,
                                                                    np.ndarray, list[str]]:
    """The knockouts that have a promoter, with that promoter as the strand a module reads.

    Units are dropped rather than padded. A module that read a run of N for a missing promoter
    would score the absence of an annotation as if it were a sequence feature.
    """
    sequence = promoters["sequence"]
    kept = np.array([position for position, key in enumerate(tensor.unit_keys)
                     if sequence.get(str(key))], dtype=np.int64)
    missing = [str(key) for key in tensor.unit_keys if not sequence.get(str(key))]
    data = DiscoveryData(
        unit_keys=np.array(tensor.unit_keys, dtype=str)[kept],
        sequences=tuple(sequence[str(tensor.unit_keys[j])] for j in kept),
        alphabet="ACGT",
        counts=tensor.counts[:, kept, :],
        bin_labels=tuple(str(name) for name in tensor.bin_names),
        replicate_ids=tensor.replicate_ids)
    return data, kept, missing


if __name__ == "__main__":
    raise SystemExit(main())
