"""Run the pair-level analysis: every (knockout, measured gene) hypothesis, ranked.

    python -m signalstudy.pairs.run --phase0 <phase0> --tensor <counts.npz> \
        --annotations <annotations> --gencode <gtf.gz> --out <dir>

One row per hypothesis in `pairs.tsv`: what it says, how many cells it marks, its cross-replicate
gain in nats per read, both of its permutation nulls, and whether it survives them. Nothing is
dropped silently - a hypothesis too small to score is written with the reason.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from vcclib import adata
from vcclib.index import CellIndex
from vcclib.manifest import Manifest
from vcclib.tables import write_table

from ..annotations import SymbolMap, resolve, rows_of
from ..generators.genesets import load_gmt
from ..tensor import CountsTensor
from . import coexpress, discovered, features
from .nulls import Null, gene_null, pairing_null
from .objective import Baseline, marked_gain

PHASE = "pairs"

COLUMNS = (
    "rank", "name", "family", "origin", "held_out", "n_marked", "n_units_touched",
    "gain_per_read", "n_reads_scored", "pairing_null_median", "pairing_null_p95",
    "pairing_null_max", "pairing_null_draws", "gain_over_pairing_null",
    "gene_null_median", "gene_null_p95", "gene_null_max", "gene_null_draws",
    "gain_over_gene_null", "survives", "factor_inside", "note", "detail",
)

#: Hypotheses whose nulls are computed in full. Permuting every one of ~15,000 is wasted work:
#: the question a null answers only arises for a hypothesis that scored something. Every
#: hand-written hypothesis gets one whatever it scored, so a *negative* result is as well
#: supported as a positive one.
DEFAULT_NULL_TOP = 400
DEFAULT_NULL_DRAWS = 50

#: Families derived from the data rather than from a list. These are scored on the half they were
#: not derived from.
DERIVED = {"discovered block"}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="pair-level signal: knockout x measured gene")
    p.add_argument("--phase0", required=True)
    p.add_argument("--tensor", required=True)
    p.add_argument("--annotations", default="")
    p.add_argument("--gencode", default="", help="a GENCODE GTF for genome position")
    p.add_argument("--source", default="", help="the sorted .h5ad, for control-cell co-expression")
    p.add_argument("--coexpression", default="", help="a cached co-expression .npz")
    p.add_argument("--out", required=True)
    p.add_argument("--root-seed", type=int, default=20251219)
    p.add_argument("--null-top", type=int, default=DEFAULT_NULL_TOP)
    p.add_argument("--null-draws", type=int, default=DEFAULT_NULL_DRAWS)
    p.add_argument("--block-seeds", type=int, default=discovered.BLOCK_SEEDS)
    p.add_argument("--block-limit", type=int, default=60)
    p.add_argument("--modules", type=int, default=discovered.N_MODULES)
    p.add_argument("--min-marked", type=int, default=features.MIN_MARKED)
    p.add_argument("--max-sets", type=int, default=0, help="0 = every set in the library")
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    say = (lambda _: None) if args.quiet else (lambda text: print(text, flush=True))
    record = Manifest.start(PHASE, args.root_seed, _parameters(args))
    rng = np.random.default_rng([args.root_seed, 31])

    with record.timed("inputs"):
        tensor = CountsTensor.load(args.tensor)
        record.add_output("counts_tensor", args.tensor)
        paths = resolve(args.annotations) if args.annotations else {}
        symbols = (SymbolMap.load(paths["symbols"], paths.get("synonyms"))
                   if "symbols" in paths else SymbolMap.empty())
        # An alias that would merge two measured genes is dropped: the dataset's gene index, not
        # Ensembl's, settles what a symbol means here.
        symbols = symbols.pinned(tensor.bin_names)
        axes = features.Axes.of(tensor.unit_keys, tensor.bin_names, symbols)
        say(f"  axes: {axes.n_units} knockouts x {axes.n_bins} measured genes, "
            f"{len(symbols)} symbol aliases")
        # Two baselines. `reference` keeps every cell and is used only for the on-target feature,
        # whose whole subject is the knocked-out gene's own readout. `kept` drops each unit's own
        # gene from the scoring entirely - not to level 0, which would let the knockdown be read
        # off the complement of any feature that marks most genes.
        own = _own_bins(axes)
        reference = Baseline.of(tensor.counts)
        base = Baseline.of(tensor.counts, excluded=own)
        say(f"  excluded from scoring: each unit's own gene, "
            f"{sum(len(r) for r in own)} cells across {axes.n_units} knockouts")

    with record.timed("features"):
        built, notes = _features(args, axes, tensor, paths, rng, record, say)
        # Everything but the reference is stripped of the knocked-out gene's own readout, so no
        # hypothesis can be ranked for the on-target effect it inevitably contains.
        built = [built[0], *(features.without_self(axes, made) for made in built[1:])]
        built = [made for made in built if made.n_marked >= args.min_marked or made is built[0]]
    say(f"  hypotheses: {len(built)}")

    with record.timed("score"):
        rows = _score(built, base, reference, axes, args, say)

    with record.timed("write"):
        rows.sort(key=lambda r: (-_float(r["gain_per_read"]), str(r["name"])))
        for position, row in enumerate(rows, start=1):
            row["rank"] = f"{position:05d}"
        write_table(str(out / "pairs.tsv"), COLUMNS, rows, sort_by=("rank", "name"))
        record.add_output("pairs", out / "pairs.tsv")
        say(f"  pairs.tsv: {len(rows)} rows")

    for note in notes:
        record.note(note)
    (out / "provenance.json").write_text(json.dumps({
        "phase": PHASE, "root_seed": args.root_seed,
        "counts_tensor": {"shape": list(tensor.counts.shape), "digest": tensor.digest,
                          "reads": int(tensor.reads)},
        "n_hypotheses": len(rows), "null_draws": args.null_draws, "null_top": args.null_top,
        "sources": {k: str(v) for k, v in paths.items()},
        "gencode": args.gencode, "coexpression": args.coexpression or args.source,
        "environment": {"python": sys.version.split()[0], "numpy": np.__version__,
                        "platform": platform.platform()},
        "notes": list(notes),
    }, indent=2, sort_keys=True), encoding="utf-8")
    record.add_output("provenance", out / "provenance.json")
    record.write(str(out / "manifest.json"))
    return 0


def _features(args: argparse.Namespace, axes: features.Axes, tensor: CountsTensor,
              paths: dict[str, Path], rng: np.random.Generator, record: Manifest,
              say: Any) -> tuple[list[features.PairFeature], list[str]]:
    """Every hypothesis, in a fixed order so the run is reproducible."""
    built: list[features.PairFeature] = [features.self_feature(axes)]
    notes: list[str] = []

    if "corum" in paths:
        groups = _corum_groups(paths["corum"], axes.symbols)
        same = features.from_groups(axes, groups, family="protein complex",
                                    source=str(paths["corum"]), prefix="complex",
                                    min_marked=args.min_marked)
        union = _union_feature(axes, groups, "same_complex_any", "protein complex",
                               "the measured gene is a subunit of some complex the knocked-out "
                               f"gene also belongs to, from {paths['corum']}")
        built += [*same, *union]
        notes.append(f"protein complexes: {len(groups)} complexes, {len(same)} large enough to "
                     f"score at min_marked {args.min_marked}")

    if "trrust" in paths:
        forward, backward = _trrust_edges(paths["trrust"], axes.symbols)
        built += [
            features.from_edges(axes, forward, name="trrust_target", family="regulation",
                                detail="the knocked-out gene is a recorded regulator of the "
                                       f"measured gene, from {paths['trrust']}"),
            features.from_edges(axes, backward, name="trrust_regulator", family="regulation",
                                detail="the measured gene is a recorded regulator of the "
                                       f"knocked-out gene, from {paths['trrust']}"),
        ]
        notes.append(f"regulation: {len(forward)} regulators with targets among the units")

    if "paralogs" in paths:
        built += features.paralog_features(axes, paths["paralogs"])
        notes.append(f"paralogy: {len(features.PARALOG_BANDS)} identity cut-offs")

    if args.gencode:
        positions = features.gene_positions(args.gencode)
        built += features.cis_features(axes, positions, args.gencode)
        record.add_input("gencode", args.gencode, checksum=False)
        notes.append(f"genome position: {len(positions)} genes located from {args.gencode}")

    if "gene_sets" in paths:
        library = load_gmt(paths["gene_sets"])
        groups = dict(zip(library.names, library.members, strict=True))
        if args.max_sets:
            groups = dict(list(groups.items())[: args.max_sets])
        sets = features.from_groups(axes, groups, family="gene set",
                                    source=str(paths["gene_sets"]), prefix="set",
                                    min_marked=args.min_marked)
        built += sets
        built += features.shared_set_features(axes, groups, str(paths["gene_sets"]))
        notes.append(f"gene sets: {len(groups)} in the library, {len(sets)} large enough to "
                     f"score; this is the exhaustive axis")

    found = _coexpression(args, axes, record, say)
    if found is not None:
        built += discovered.neighbourhood_features(axes, found)
        labels = discovered.modules_of(found.values.astype(np.float64), args.modules, rng)
        built += discovered.module_features(axes, labels, args.modules, found.source)
        notes.append(f"baseline co-expression from {found.n_cells} control cells, which are in "
                     "neither replicate half, so these have seen nothing of the response")

    deviation = discovered.deviation_of(tensor.counts[0])
    blocks = discovered.blocks(deviation, np.random.default_rng([args.root_seed, 7]),
                              seeds=args.block_seeds)
    built += discovered.block_features(axes, blocks, "half_a", args.block_limit)
    notes.append(f"discovered blocks: {len(blocks)} distinct blocks from "
                 f"{args.block_seeds} seeds per shape on replicate half A, "
                 f"{min(len(blocks), args.block_limit)} scored on half B alone")
    return built, notes


def _score(built: Sequence[features.PairFeature], base: Baseline, reference: Baseline,
           axes: features.Axes, args: argparse.Namespace, say: Any) -> list[dict[str, Any]]:
    """Score every hypothesis, then permute the ones worth permuting."""
    scored: list[tuple[features.PairFeature, Any, str, Baseline]] = []
    started = time.monotonic()
    for position, made in enumerate(built):
        held = "a_to_b" if made.family in DERIVED else "both"
        against = reference if made.family == "reference" else base
        if made.n_marked == 0:
            scored.append((made, None, held, against))
            continue
        scored.append((made, marked_gain(against, list(made.marked), held), held, against))
        if position % 2000 == 1999:
            say(f"     scored {position + 1}/{len(built)} in {time.monotonic() - started:.0f} s")
    say(f"     scored {len(built)} hypotheses in {time.monotonic() - started:.0f} s")

    order = sorted(range(len(scored)),
                   key=lambda j: -(scored[j][1].gain_per_read if scored[j][1] else -np.inf))
    chosen = set(order[: max(args.null_top, 0)])
    chosen |= {j for j, (made, found, _, _) in enumerate(scored)
               if found is not None and made.family not in {"gene set"}}
    say(f"     permuting {len(chosen)} of {len(scored)} hypotheses, "
        f"{args.null_draws} draws each")
    rows = []
    done = 0
    for j, (made, found, held, against) in enumerate(scored):
        pairing, genes = Null.empty(), Null.empty()
        if found is not None and j in chosen and args.null_draws > 0:
            marked = list(made.marked)
            pairing = pairing_null(against, marked, args.null_draws,
                                   np.random.default_rng([args.root_seed, 41, j]), held)
            genes = gene_null(against, marked, axes.n_bins, args.null_draws,
                              np.random.default_rng([args.root_seed, 43, j]), held)
            done += 1
            if done % 100 == 0:
                say(f"     permuted {done}/{len(chosen)}")
        rows.append(_row(made, found, held, pairing, genes, args))
    return rows


def _row(made: features.PairFeature, found: Any, held: str, pairing: Null, genes: Null,
         args: argparse.Namespace) -> dict[str, Any]:
    gain = found.gain_per_read if found else float("nan")
    survives = ""
    note = ""
    if found is None:
        note = f"marks no cell at all (min_marked {args.min_marked}); not scored"
    elif pairing.draws == 0:
        note = "not permuted: below the null cut-off for its family"
    else:
        beats_pairing = np.isfinite(gain) and gain > pairing.maximum
        beats_genes = np.isfinite(gain) and gain > genes.maximum
        survives = ("both" if beats_pairing and beats_genes else
                    "pairing only" if beats_pairing else
                    "genes only" if beats_genes else "neither")
    origin = "discovered" if made.family in DERIVED or "co-expression" in made.family else "listed"
    return {
        "rank": "", "name": made.name, "family": made.family, "origin": origin,
        "held_out": held, "n_marked": made.n_marked, "n_units_touched": made.n_units_touched,
        "gain_per_read": gain if found else "",
        "n_reads_scored": found.n_reads_scored if found else "",
        **pairing.as_dict("pairing_null"), **genes.as_dict("gene_null"),
        "gain_over_pairing_null": pairing.ratio(gain) if pairing.draws else "",
        "gain_over_gene_null": genes.ratio(gain) if genes.draws else "",
        "survives": survives,
        "factor_inside": found.factors[1] if found and len(found.factors) > 1 else "",
        "note": note, "detail": made.detail,
    }


def _coexpression(args: argparse.Namespace, axes: features.Axes,
                  record: Manifest, say: Any) -> discovered.CoExpression | None:
    cached = Path(args.coexpression) if args.coexpression else Path(args.out) / "coexpression.npz"
    if cached.exists():
        say(f"  co-expression: reusing {cached}")
        record.add_output("coexpression", cached)
        return coexpress.load(cached)
    if not args.source:
        say("  co-expression: no --source, so the co-expression families were not built")
        return None
    index = CellIndex.load(Path(args.phase0) / "cell_index.npz")
    with adata.open_h5ad(args.source) as handle:
        # Both sides canonicalised through the same map: passing raw gene names against
        # canonical target names is how a target once matched the wrong column.
        found = coexpress.build(handle, index, list(axes.genes), list(axes.targets), say)
    coexpress.save(found, cached)
    record.add_output("coexpression", cached)
    return found


def _corum_groups(path: Path, symbols: SymbolMap) -> dict[str, frozenset[str]]:
    out: dict[str, frozenset[str]] = {}
    for row in rows_of(path, delimiter="\t"):
        members = frozenset(symbols.of(m) for m in
                            (row.get("subunits_gene_name") or "").split(";") if m.strip())
        if len(members) > 1:
            out[f"{row.get('complex_name') or row.get('complex_id')}"] = members
    return out


def _trrust_edges(path: Path, symbols: SymbolMap
                  ) -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    forward: dict[str, set[str]] = {}
    backward: dict[str, set[str]] = {}
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2 or not parts[0].strip() or not parts[1].strip():
                continue
            regulator, target = symbols.of(parts[0]), symbols.of(parts[1])
            forward.setdefault(regulator, set()).add(target)
            backward.setdefault(target, set()).add(regulator)
    return ({k: frozenset(v) for k, v in forward.items()},
            {k: frozenset(v) for k, v in backward.items()})


def _union_feature(axes: features.Axes, groups: dict[str, frozenset[str]], name: str,
                   family: str, detail: str) -> list[features.PairFeature]:
    at = axes.bins_of()
    rows = axes.empty()
    for unit, target in enumerate(axes.targets):
        marked: list[int] = []
        for members in groups.values():
            if target in members:
                marked.extend(position for gene in members for position in at.get(gene, ()))
        rows[unit] = marked
    made = features.feature(name, family, detail, rows)
    return [made] if made.n_marked else []


def _own_bins(axes: features.Axes) -> list[np.ndarray]:
    """Each unit's own knocked-out gene, as bin positions."""
    at = axes.bins_of()
    return [np.array(sorted(at.get(target, ())), dtype=np.int32) for target in axes.targets]


def _parameters(args: argparse.Namespace) -> dict[str, object]:
    return {k: v for k, v in vars(args).items() if k not in {"quiet"}}


def _float(value: object) -> float:
    try:
        found = float(value)                              # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -np.inf
    return found if np.isfinite(found) else -np.inf


if __name__ == "__main__":
    raise SystemExit(main())
