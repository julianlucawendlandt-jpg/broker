"""Run the pair-level feature space analysis.

    python -m signalstudy.featurespace.run --phase0 <dir> --tensor <counts.npz> \
        --basal <counts_tensor_basal.npz> --annotations <dir> --gencode <gtf.gz> \
        --genome <genome.fa.gz> --out <dir>

Three artefacts, as the brief asks:

    features.tsv   one row per measured gene, one provenance string per column
    relations.tsv  every relation generated, scored or excluded, with the reason either way
    run.json       root seed, frozen generator digest, feature-table digest, counts-tensor digest

The pair objective, the counts tensor, the Phase 1 split halves and the two-null design are
unchanged. What is new is where the hypotheses come from: a generator over per-gene feature
vectors instead of a hand-written list, and the statistics a large candidate set requires - a
50-draw screen, a 1,000-draw confirmation, Benjamini-Hochberg over everything generated, and a
knockout-side power flag on every row.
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

from vcclib.manifest import Manifest, git_commit
from vcclib.parallel import default_workers
from vcclib.tables import write_table

from ..annotations import SymbolMap, resolve, rows_of
from ..generators.genesets import load_gmt
from ..pairs.nulls import gene_draws, pairing_draws
from ..pairs.objective import Baseline, marked_gain
from ..tensor import BasalStats, CountsTensor
from . import gtf, promoter, reference, relations, statistics, table, work

PHASE = "featurespace"

COLUMNS = (
    "rank", "digest", "family", "depth", "rule", "columns", "n_marked", "support",
    "n_knockouts_separated", "n_distinct_markings", "underpowered", "response_derived",
    "gain_per_read", "n_reads_scored",
    "screen_pairing_median", "screen_pairing_max", "screen_gene_median", "screen_gene_max",
    "screened", "confirm_pairing_median", "confirm_pairing_max", "confirm_gene_median",
    "confirm_gene_max", "gain_over_pairing_null", "gain_over_gene_null",
    "resolve_draws", "still_at_the_floor", "p_value", "q_value", "verdict", "excluded_reason",
)

#: Draws at each stage. Fifty cannot resolve a p-value past 1 in 51, which is useless for tens of
#: thousands of candidates; a thousand for everything is unaffordable. So: screen all, confirm few.
SCREEN_DRAWS = 50
CONFIRM_DRAWS = 1000

#: Draws for the third stage. A permutation test cannot return a p-value below 1/(B+1), so at
#: B = 1,000 the smallest number any relation can report is 1/1001. Benjamini-Hochberg rejects up
#: to the largest rank k with p(k) <= k*q/m, so over m = 20,498 relations a block tied at that
#: floor passes only once the block exceeds m / (1001 * 0.05) = 410 relations. In the first full
#: run exactly 14 reached the floor, so nothing could be certified - not because the evidence was
#: weak but because 1,000 draws cannot produce a small enough number.
#:
#: The third stage gives those relations the resolution the correction needs. A relation enters it
#: if and only if **no draw of either null's thousand reached its gain**: that is precisely the
#: set whose p-value is bounded by the method rather than measured, and the set for which more
#: draws can say something new. A relation that was already beaten once in a thousand has a
#: p-value near 1e-3 that more draws will not move, so it is left alone.
#: Successive rounds, each applied only to what is *still* at the floor after the last. One round
#: of a hundred thousand left the three strongest relations at p = 1.0e-5 against a rank-3
#: Benjamini-Hochberg threshold of 7.3e-6 - still bounded by the method, and within a factor of
#: 1.4 of surviving. A second round of a million settles them. The relations that reach the later
#: rounds are also the cheapest to permute, because a relation nothing beats in a hundred thousand
#: draws is usually one that marks few cells.
RESOLVE_DRAWS = (100_000, 1_000_000)

#: Benjamini-Hochberg level.
Q_LEVEL = 0.05

#: Below this many separated knockouts a relation is flagged underpowered whatever its ratio.
POWER_FLOOR = 20


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="pair-level feature space: generated relations")
    p.add_argument("--phase0", required=True)
    p.add_argument("--tensor", required=True)
    p.add_argument("--basal", default="", help="basal statistics beside the tensor")
    p.add_argument("--annotations", default="")
    p.add_argument("--gencode", required=True, help="a GENCODE GTF")
    p.add_argument("--genome", default="", help="a genome FASTA, for promoter sequence")
    p.add_argument("--promoters", default="", help="cache for the extracted promoter sequences")
    p.add_argument("--features", default="", help="a features.tsv to reuse instead of rebuilding")
    p.add_argument("--out", required=True)
    p.add_argument("--root-seed", type=int, default=20251223)
    p.add_argument("--screen-draws", type=int, default=SCREEN_DRAWS)
    p.add_argument("--confirm-draws", type=int, default=CONFIRM_DRAWS)
    p.add_argument("--resolve-draws", type=int, nargs="*", default=list(RESOLVE_DRAWS),
                   help="successive draw counts for relations that still saturate the floor; "
                        "each round re-draws only what the previous one could not resolve. "
                        "Pass nothing to disable the stage")
    p.add_argument("--max-conjunctions", type=int, default=20000)
    p.add_argument("--max-relations", type=int, default=0, help="0 = no cap; for smoke runs")
    p.add_argument("--depth", type=int, default=relations.MAX_DEPTH)
    p.add_argument("--workers", type=int, default=0, help="0 = as many as memory allows")
    p.add_argument("--table-only", action="store_true", help="build features.tsv and stop")
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    say = (lambda _: None) if args.quiet else (lambda text: print(text, flush=True))
    record = Manifest.start(PHASE, args.root_seed, _parameters(args))
    notes: list[str] = [reference.MOTIF_GAP]

    with record.timed("inputs"):
        tensor = CountsTensor.load(args.tensor)
        record.add_output("counts_tensor", args.tensor)
        paths = resolve(args.annotations) if args.annotations else {}
        symbols = (SymbolMap.load(paths["symbols"], paths.get("synonyms"))
                   if "symbols" in paths else SymbolMap.empty())
        symbols = symbols.pinned(tensor.bin_names)
        genes = tuple(symbols.of(g) for g in tensor.bin_names)
        units = tuple(symbols.of(u) for u in tensor.unit_keys)
        say(f"  axes: {len(units)} knockouts x {len(genes)} measured genes")

    with record.timed("features"):
        built = _table(args, genes, tensor, paths, symbols, record, say, notes)
        written = built.write(out / "features.tsv")
        record.add_output("features", written)
        say(f"  features.tsv: {built.n_genes} genes x {len(built.columns)} columns, "
            f"digest {built.digest}")
    if args.table_only:
        _finish(record, out, args, tensor, built, None, notes, [], say)
        return 0

    axis = relations.Axis.of(units, built)
    own = _own_rows(built, axis)
    reference_base = Baseline.of(tensor.counts)
    base = Baseline.of(tensor.counts, excluded=own)
    say(f"  excluded from scoring: each unit's own gene, {sum(len(r) for r in own)} cells")

    with record.timed("generate"):
        rules, given, excluded, spec = _candidates(args, built, axis, paths, symbols, own,
                                                   say, notes)
        spec.freeze(out / "generator.json")
        record.add_output("generator", out / "generator.json")
        say(f"  generator {spec.digest}: {len(rules)} relations to score, "
            f"{len(excluded)} excluded at generation")

    with record.timed("score"):
        scored = _score(args, rules, given, built, axis, base, reference_base, say)

    with record.timed("write"):
        rows = _rows(scored, excluded, axis)
        rows.sort(key=lambda r: (_sort_key(r), str(r["rule"])))
        for position, row in enumerate(rows, start=1):
            row["rank"] = f"{position:05d}"
        write_table(str(out / "relations.tsv"), COLUMNS, rows, sort_by=("rank", "digest"))
        record.add_output("relations", out / "relations.tsv")
        say(f"  relations.tsv: {len(rows)} rows")

    _finish(record, out, args, tensor, built, spec, notes, scored, say)
    return 0


# --------------------------------------------------------------------------- the feature table

def _table(args: argparse.Namespace, genes: Sequence[str], tensor: CountsTensor,
           paths: dict[str, Path], symbols: SymbolMap, record: Manifest, say: Any,
           notes: list[str]) -> table.FeatureTable:
    """Build the per-gene table from everything on disk."""
    models = gtf.read(args.gencode, say)
    models = {symbols.of(name): model for name, model in models.items()}
    near = gtf.neighbourhood(models)
    built = table.from_gtf(genes, models, near, str(args.gencode))
    record.add_input("gencode", args.gencode, checksum=False)
    notes.append(f"gene models: {len(models)} genes from {args.gencode}")

    if args.genome or args.promoters:
        found = _promoters(args, models, say)
        table.add_promoter(built, found)
        notes.append(f"promoters: {len(found)} windows of "
                     f"{promoter.BEFORE + promoter.AFTER} bases")

    if args.basal:
        basal = BasalStats.load(args.basal)
        names = [symbols.of(str(n)) for n in basal.gene_names]
        table.add_expression(built, names, basal.mean, basal.dispersion, basal.detection_rate,
                             basal.n_cells, str(args.basal))
        notes.append(f"basal expression: {basal.n_cells} control cells, no perturbed cell used")

    perturbations = Path(args.phase0) / "perturbations.tsv"
    if perturbations.is_file():
        rows = {symbols.of(r["target_gene"]): r
                for r in rows_of(perturbations, delimiter="\t") if r.get("target_gene")}
        table.add_knockout_only(built, rows, str(perturbations))

    if "paralogs" in paths:
        table.add_paralogy(built, paths["paralogs"], symbols)

    complexes = _corum(paths["corum"], symbols) if "corum" in paths else {}
    factors = _factors(paths["tf_census"], symbols) if "tf_census" in paths else set()
    forward, backward = (_trrust(paths["trrust"], symbols) if "trrust" in paths else ({}, {}))
    table.add_annotation(built, complexes, factors,
                         {k: len(v) for k, v in forward.items()},
                         {k: len(v) for k, v in backward.items()},
                         {"corum": str(paths.get("corum", "")), "tf": str(paths.get("tf_census",
                                                                                    "")),
                          "trrust": str(paths.get("trrust", ""))})
    _check_table(built, tensor, say)
    return built


def _promoters(args: argparse.Namespace, models: dict[str, gtf.GeneModel],
               say: Any) -> promoter.Promoters:
    """Extracted promoters, from the cache when it is there and from the genome when it is not."""
    cache = Path(args.promoters) if args.promoters else None
    if cache and cache.is_file():
        loaded = np.load(cache, allow_pickle=False)
        say(f"  promoters: {len(loaded['names'])} from the cache {cache}")
        return promoter.Promoters(
            sequence=dict(zip([str(n) for n in loaded["names"]],
                              [str(s) for s in loaded["sequence"]], strict=True)),
            window=(int(loaded["before"]), int(loaded["after"])),
            source=str(loaded["source"]))
    found = promoter.extract(args.genome, models, say)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        names = sorted(found.sequence)
        np.savez_compressed(cache, names=np.array(names, dtype=str),
                            sequence=np.array([found.sequence[n] for n in names], dtype=str),
                            before=found.window[0], after=found.window[1],
                            source=found.source)
        say(f"  promoters: cached to {cache}")
    return found


def _check_table(built: table.FeatureTable, tensor: CountsTensor, say: Any) -> None:
    """The table's rows must be the tensor's bins, in order, or every marking is off by a gene."""
    if built.n_genes != len(tensor.bin_names):
        raise ValueError(f"the table holds {built.n_genes} genes for "
                         f"{len(tensor.bin_names)} tensor bins")
    thin = [name for name in built.columns if built.coverage(name) < 0.5]
    if thin:
        say(f"  thin columns (<50% coverage): {len(thin)}, "
            f"{', '.join(sorted(thin)[:6])}{' ...' if len(thin) > 6 else ''}")


# ------------------------------------------------------------------------------- the candidates

def _candidates(args: argparse.Namespace, built: table.FeatureTable, axis: relations.Axis,
                paths: dict[str, Path], symbols: SymbolMap, own: list[np.ndarray], say: Any,
                notes: list[str]) -> tuple[list[relations.Rule],
                                           dict[str, list[np.ndarray]],
                                           list[dict[str, Any]],
                                           relations.Specification]:
    """Every relation to score, every one dropped, and the frozen specification.

    Order matters: the reference and directional relations are registered first, so that when a
    generated relation turns out to mark exactly the same cells it is the generated one that is
    dropped as the duplicate.
    """
    rng = np.random.default_rng([args.root_seed, 11])
    given: dict[str, list[np.ndarray]] = {}
    rules: list[relations.Rule] = []
    excluded: list[dict[str, Any]] = []
    seen_marking: dict[str, str] = {}
    seen_rule: set[str] = set()

    def offer(rule: relations.Rule, marked: Sequence[np.ndarray], exempt: str = "") -> bool:
        if rule.digest in seen_rule:
            return False
        marked = _drop_own(marked, own) if exempt != "on-target" else list(marked)
        if not exempt and not relations.within_support(marked, axis):
            total = sum(len(r) for r in marked)
            floor = relations.SUPPORT_FLOOR * axis.n_cells
            excluded.append(_excluded(rule, axis, marked,
                                      "below the support floor" if total < floor
                                      else "above the support ceiling"))
            return False
        digest = relations.marking_digest(marked)
        if digest in seen_marking:
            excluded.append(_excluded(rule, axis, marked,
                                      f"duplicate marking of {seen_marking[digest]}"))
            return False
        seen_marking[digest] = rule.digest
        seen_rule.add(rule.digest)
        rules.append(rule)
        if rule.family in ("reference", "directional"):
            given[rule.digest] = list(marked)
        return True

    # 1. the references, which are scored whatever their support
    on_target = reference.self_relation(built, axis)
    offer(on_target.rule, on_target.marked, exempt="on-target")
    for made in reference.cis_relations(built, axis, str(args.gencode)):
        offer(made.rule, made.marked, exempt="reference relation")
    library: dict[str, frozenset[str]] = {}
    if "gene_sets" in paths:
        loaded = load_gmt(paths["gene_sets"])
        library = {name: frozenset(symbols.of(m) for m in members)
                   for name, members in zip(loaded.names, loaded.members, strict=True)}
        sterols = reference.sterol_relations(built, axis, library, str(paths["gene_sets"]))
        for made in sterols:
            offer(made.rule, made.marked, exempt="reference relation")
        notes.append(f"reference sterol sets: {len(sterols)} of {len(library)} in the library")

    # 2. the directional families, the only asymmetric and mechanistic ones
    complexes = _corum(paths["corum"], symbols) if "corum" in paths else {}
    forward, backward = (_trrust(paths["trrust"], symbols) if "trrust" in paths else ({}, {}))
    for made in reference.directional_relations(
            built, axis, forward, backward, complexes,
            {"trrust": str(paths.get("trrust", "")), "corum": str(paths.get("corum", ""))}):
        offer(made.rule, made.marked, exempt="directional family")

    # 3. the generated singles
    # Generation marks each rule several times - once for support, once to offer it, once more
    # for every conjunction it joins - so it pays to hold them. Two gigabytes of index lists and
    # half a gigabyte of bit matrices covers all 518 of them; with a smaller cache the biggest
    # markings are evicted and recomputed at well over half a second each.
    marker = relations.Marker(built, axis, given, cache_bytes=2 << 30, packed_bytes=1 << 29)
    singles = relations.generate(built, rng)
    say(f"  generated {len(singles)} single relations before support")
    kept: list[relations.Rule] = []
    spent: dict[str, float] = {}
    seen_by_family: dict[str, int] = {}
    for position, rule in enumerate(singles):
        started = time.time()
        marked = marker.mark(rule)
        if relations.within_support(_drop_own(marked, own), axis):
            kept.append(rule)
        offer(rule, marked)
        spent[rule.family] = spent.get(rule.family, 0.0) + time.time() - started
        seen_by_family[rule.family] = seen_by_family.get(rule.family, 0) + 1
        if (position + 1) % 200 == 0:
            say(f"    marked {position + 1}/{len(singles)} singles, "
                f"{sum(spent.values()):.0f}s")
    for family in sorted(spent, key=lambda f: -spent[f]):
        say(f"    {family}: {seen_by_family[family]} rules, {spent[family]:.0f}s "
            f"({1000 * spent[family] / seen_by_family[family]:.0f} ms each)")
    say(f"  {len(kept)} singles within support, {len(rules)} relations so far")

    # 4. the conjunctions, whose support is checked on the conjunction and not on its parts
    made_count = 0
    if args.depth > 1 and kept:
        started = time.time()
        for rule in relations.conjunctions(kept, marker, axis,
                                           np.random.default_rng([args.root_seed, 17]),
                                           depth=args.depth, limit=args.max_conjunctions):
            if offer(rule, marker.mark(rule)):
                made_count += 1
            if made_count and made_count % 100 == 0:
                say(f"    {made_count} conjunctions, {time.time() - started:.0f}s")
            if args.max_relations and len(rules) >= args.max_relations:
                break
    say(f"  {made_count} conjunctions kept")
    if args.max_relations:
        rules = rules[: args.max_relations]

    spec = relations.Specification(
        columns=built.columns,
        families=("reference", "directional", "shared_category", "shared_element",
                  "bounded_difference", "both_high", "both_low", "conjunction"),
        max_depth=args.depth,
        extra={"feature_table_digest": built.digest, "root_seed": args.root_seed,
               "screen_draws": args.screen_draws, "confirm_draws": args.confirm_draws,
               "n_units": axis.n_units, "n_genes": axis.n_genes,
               "motif_gap": reference.MOTIF_GAP})
    return rules, given, excluded, spec


def _drop_own(marked: Sequence[np.ndarray], own: Sequence[np.ndarray]) -> list[np.ndarray]:
    """Remove each unit's own gene from its marking.

    Every relation here holds between a gene and itself, and the on-target knockdown is the
    largest effect in the data by an order of magnitude. Left in, a relation that marks most
    genes would be ranked for the knockdown read off its own complement rather than for anything
    it says about other genes - the confound that invalidated a top result in the previous run.
    """
    out = []
    for rows, mine in zip(marked, own, strict=True):
        if not len(mine) or not len(rows):
            out.append(np.asarray(rows, dtype=np.int32))
        elif len(mine) == 1:
            # The usual case by far - one gene, one bin - and a comparison is linear where
            # `setdiff1d` sorts a concatenation of both.
            out.append(rows[rows != mine[0]].astype(np.int32))
        else:
            out.append(np.setdiff1d(rows, mine, assume_unique=False).astype(np.int32))
    return out


def _own_rows(built: table.FeatureTable, axis: relations.Axis) -> list[np.ndarray]:
    at: dict[str, list[int]] = {}
    for position, gene in enumerate(built.genes):
        at.setdefault(gene, []).append(position)
    return [np.asarray(sorted(at.get(built.genes[row], ())), dtype=np.int32)
            for row in axis.rows]


def _excluded(rule: relations.Rule, axis: relations.Axis, marked: Sequence[np.ndarray],
              reason: str) -> dict[str, Any]:
    return {"rule": rule, "marked": sum(len(r) for r in marked),
            "separated": relations.knockouts_separated(marked),
            "distinct": relations.distinct_markings(marked), "reason": reason,
            "n_cells": axis.n_cells}


# ----------------------------------------------------------------------------------- scoring

def _score(args: argparse.Namespace, rules: Sequence[relations.Rule],
           given: dict[str, list[np.ndarray]], built: table.FeatureTable,
           axis: relations.Axis, base: Baseline, reference_base: Baseline,
           say: Any) -> list[dict[str, Any]]:
    """Gain, the 50-draw screen, and the 1,000-draw confirmation for what clears it."""
    on_target = next((r.digest for r in rules if r.family == "reference"
                      and "on-target" in r.text), "")
    # Scoring marks each rule once, but a conjunction is marked through its parts and a worker's
    # chunk draws on the same few hundred of them, so a small cache still pays. Kept well inside
    # the framework's 3 GiB per-process cap, because eight children hold one each.
    work.share(rules=list(rules),
               marker=relations.Marker(built, axis, given, cache_bytes=1 << 29,
                                       packed_bytes=1 << 28),
               axis=axis,
               base=base, reference_base=reference_base, own=_own_rows(built, axis),
               on_target=on_target, root_seed=args.root_seed)
    workers = args.workers or default_workers()
    say(f"  screening {len(rules)} relations at {args.screen_draws} draws "
        f"on {workers} workers")
    started = time.time()
    work.share(draws=args.screen_draws, stage="screen")
    screened = work.ordered(list(work.spread(_one, len(rules), workers)))
    say(f"  screen done in {time.time() - started:.0f}s")

    passing = [index for index, found in enumerate(screened) if found["screened"]]
    say(f"  {len(passing)} of {len(rules)} entered stage two "
        f"({100 * len(passing) / max(len(rules), 1):.2f}%)")
    confirmed: dict[int, dict[str, Any]] = {}
    if passing:
        work.share(draws=args.confirm_draws, stage="confirm", subset=passing)
        started = time.time()
        for position, found in work.spread(_one_subset, len(passing), workers):
            confirmed[passing[position]] = found
        say(f"  confirmation done in {time.time() - started:.0f}s")
    for index, found in enumerate(screened):
        found["confirm"] = confirmed.get(index)
        found["resolve"] = None

    for round_number, draws in enumerate(args.resolve_draws or (), start=1):
        if draws <= 0:
            continue
        saturated = [index for index, found in enumerate(screened)
                     if _finest(found) and _at_the_floor(_finest(found))]
        previous = args.confirm_draws if round_number == 1 else args.resolve_draws[
            round_number - 2]
        say(f"  {len(saturated)} relations still at the floor of 1/{previous + 1}; "
            f"re-drawing them at {draws:,}")
        if not saturated:
            break
        work.share(draws=draws, stage=f"resolve{round_number}", subset=saturated)
        started = time.time()
        for position, found in work.spread(_one_subset, len(saturated), workers):
            screened[saturated[position]]["resolve"] = found
        say(f"  round {round_number} done in {time.time() - started:.0f}s")
    return screened


def _at_the_floor(found: dict[str, Any]) -> bool:
    """No draw of either null reached the gain, so the p-value is the method's floor."""
    return found["pairing"].at_least == 0 and found["genes"].at_least == 0


def _finest(found: dict[str, Any]) -> dict[str, Any] | None:
    """The most resolved stage a relation reached: stage three if it ran, else stage two."""
    return found.get("resolve") or found.get("confirm")


def _one(index: int) -> dict[str, Any]:
    """One relation: its gain, and its two nulls at the current stage's draw count."""
    rules = work.state("rules")
    rule = rules[index]
    marker = work.state("marker")
    axis = work.state("axis")
    on_target = rule.digest == work.state("on_target")
    base = work.state("reference_base") if on_target else work.state("base")
    marked = marker.mark(rule)
    if not on_target:
        marked = _drop_own(marked, work.state("own"))
    found = marked_gain(base, marked)
    draws = work.state("draws")
    # Seeded from the rule's own digest, so the nulls do not depend on which worker ran it.
    seed = [work.state("root_seed"), int(rule.digest[:8], 16), draws]
    rng = np.random.default_rng(seed)
    gain = found.gain_per_read
    pairing = statistics.NullDraws.of(pairing_draws(base, marked, draws, rng), gain)
    genes = statistics.NullDraws.of(gene_draws(base, marked, axis.n_genes, draws, rng), gain)
    out = {
        "index": index, "digest": rule.digest, "family": rule.family, "depth": rule.depth,
        "rule": rule.text, "columns": ";".join(rule.all_columns),
        "response_derived": rule.response_derived,
        "n_marked": sum(len(r) for r in marked),
        "separated": relations.knockouts_separated(marked),
        "distinct": relations.distinct_markings(marked),
        "gain_per_read": gain, "n_reads_scored": found.n_reads_scored,
        "pairing": pairing, "genes": genes,
    }
    out["screened"] = statistics.clears(gain, out["pairing"], out["genes"])
    return out


def _one_subset(position: int) -> dict[str, Any]:
    return _one(work.state("subset")[position])


def _code_provenance() -> dict[str, Any]:
    """Which code ran: the commit, and a digest of the package source beside it.

    `git_commit()` answers "unknown" on the analysis server, which holds no checkout - the code is
    sent there as a tar by `sync.sh`, which writes `.provenance.json` next to this package as it
    goes. That file is the only record of the commit, and it carries a content digest too, because
    this tree is deliberately uncommitted and a dirty commit hash does not identify what ran.
    """
    found: dict[str, Any] = {"git_commit": git_commit()}
    beside = Path(__file__).resolve().parent.parent / ".provenance.json"
    if beside.is_file():
        try:
            sent = json.loads(beside.read_text(encoding="utf-8"))
        except ValueError:
            return found
        if found["git_commit"] in ("", "unknown"):
            found["git_commit"] = sent.get("git_commit", "unknown")
        found["source_digest"] = sent.get("source_digest", "")
        found["synced_at"] = sent.get("synced_at", "")
    return found


def _parameters(args: argparse.Namespace) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()}


def _corum(path: Path, symbols: SymbolMap) -> dict[str, frozenset[str]]:
    out: dict[str, frozenset[str]] = {}
    for row in rows_of(path, delimiter="\t"):
        members = frozenset(symbols.of(m) for m in
                            (row.get("subunits_gene_name") or "").split(";") if m.strip())
        if len(members) > 1:
            out[str(row.get("complex_name") or row.get("complex_id"))] = members
    return out


def _factors(path: Path, symbols: SymbolMap) -> set[str]:
    out = set()
    for row in rows_of(path, delimiter=","):
        name = (row.get("HGNC symbol") or row.get("Gene Information") or "").strip()
        verdict = (row.get("Is TF?") or "").strip().lower()
        if name and verdict in ("yes", "true", "1"):
            out.add(symbols.of(name))
    return out


def _trrust(path: Path, symbols: SymbolMap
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


# ------------------------------------------------------------------------------- the output

def _rows(scored: Sequence[dict[str, Any]], excluded: Sequence[dict[str, Any]],
          axis: relations.Axis) -> list[dict[str, Any]]:
    """One row per relation, scored or not, with the reason either way.

    Benjamini-Hochberg runs over every relation that was *scored*, which is the set of hypotheses
    actually tested. Relations dropped at generation - outside the support bounds, or an exact
    duplicate of another's marking - were never tested and are not hypotheses; they are written
    with their reason and left out of the denominator. Anything scored but not confirmed carries
    p = 1, so the denominator is the whole tested set rather than the survivors.
    """
    p_values = [statistics.reportable(_finest(found)["pairing"], _finest(found)["genes"])
                if _finest(found) else 1.0 for found in scored]
    q = statistics.q_values(p_values)
    survives = statistics.benjamini_hochberg(p_values, Q_LEVEL)
    rows: list[dict[str, Any]] = []
    for position, found in enumerate(scored):
        confirm = _finest(found)
        separated = found["separated"]
        rows.append({
            "digest": found["digest"], "family": found["family"], "depth": found["depth"],
            "rule": found["rule"], "columns": found["columns"],
            "n_marked": found["n_marked"],
            "support": round(found["n_marked"] / axis.n_cells, 6),
            "n_knockouts_separated": separated,
            "n_distinct_markings": found["distinct"],
            "underpowered": "yes" if separated < POWER_FLOOR else "no",
            "response_derived": "yes" if found["response_derived"] else "no",
            "gain_per_read": found["gain_per_read"],
            "n_reads_scored": found["n_reads_scored"],
            "screen_pairing_median": found["pairing"].median,
            "screen_pairing_max": found["pairing"].maximum,
            "screen_gene_median": found["genes"].median,
            "screen_gene_max": found["genes"].maximum,
            "screened": "yes" if found["screened"] else "no",
            "confirm_pairing_median": confirm["pairing"].median if confirm else "",
            "confirm_pairing_max": confirm["pairing"].maximum if confirm else "",
            "confirm_gene_median": confirm["genes"].median if confirm else "",
            "confirm_gene_max": confirm["genes"].maximum if confirm else "",
            "gain_over_pairing_null": (confirm["pairing"].ratio(confirm["gain_per_read"])
                                       if confirm else ""),
            "gain_over_gene_null": (confirm["genes"].ratio(confirm["gain_per_read"])
                                    if confirm else ""),
            "resolve_draws": (found["resolve"]["pairing"].draws if found.get("resolve")
                              else ""),
            "still_at_the_floor": ("yes" if confirm and _at_the_floor(confirm) else
                                   "no" if confirm else ""),
            "p_value": p_values[position] if confirm else "",
            "q_value": q[position] if confirm else "",
            "verdict": _verdict(found, bool(survives[position]), separated),
            "excluded_reason": "",
        })
    for dropped in excluded:
        rule = dropped["rule"]
        rows.append({
            "digest": rule.digest, "family": rule.family, "depth": rule.depth,
            "rule": rule.text, "columns": ";".join(rule.all_columns),
            "n_marked": dropped["marked"],
            "support": round(dropped["marked"] / dropped["n_cells"], 6),
            "n_knockouts_separated": dropped["separated"],
            "n_distinct_markings": dropped["distinct"],
            "underpowered": "yes" if dropped["separated"] < POWER_FLOOR else "no",
            "response_derived": "yes" if rule.response_derived else "no",
            "gain_per_read": "", "n_reads_scored": "",
            "screen_pairing_median": "", "screen_pairing_max": "",
            "screen_gene_median": "", "screen_gene_max": "", "screened": "no",
            "confirm_pairing_median": "", "confirm_pairing_max": "",
            "confirm_gene_median": "", "confirm_gene_max": "",
            "gain_over_pairing_null": "", "gain_over_gene_null": "",
            "resolve_draws": "", "still_at_the_floor": "", "p_value": "", "q_value": "",
            "verdict": "not scored",
            "excluded_reason": dropped["reason"],
        })
    return rows


def _verdict(found: dict[str, Any], survives: bool, separated: int) -> str:
    if not found["screened"]:
        return "below the screen"
    if not survives:
        return "confirmed, not significant after BH"
    return "survives, underpowered" if separated < POWER_FLOOR else "survives"


def _sort_key(row: dict[str, Any]) -> tuple[int, float]:
    """Scored relations first, by gain; everything excluded after, in rule order."""
    if row["gain_per_read"] == "":
        return (1, 0.0)
    return (0, -float(row["gain_per_read"]))


def _finish(record: Manifest, out: Path, args: argparse.Namespace, tensor: CountsTensor,
            built: table.FeatureTable, spec: relations.Specification | None,
            notes: Sequence[str], scored: Sequence[dict[str, Any]], say: Any) -> None:
    """`run.json`, with the two numbers that decide whether any of this means anything.

    How many relations entered stage two, against how many a pure null would send there; and how
    many survived Benjamini-Hochberg, against how many would survive by chance. Reported side by
    side, every time, because a generated set of this size produces a long ranked list whether or
    not anything in it is real.
    """
    screened = [f for f in scored if f["screened"]]
    confirmed = [f for f in scored if f.get("confirm")]
    resolved = [f for f in scored if f.get("resolve")]
    p_values = [statistics.reportable(_finest(f)["pairing"], _finest(f)["genes"])
                for f in confirmed]
    survivors = int(statistics.benjamini_hochberg(
        [statistics.reportable(_finest(f)["pairing"], _finest(f)["genes"])
         if _finest(f) else 1.0 for f in scored], Q_LEVEL).sum())
    underpowered = sum(1 for f in scored
                       if _finest(f) and f["separated"] < POWER_FLOOR)
    # The screen is "above the 95th percentile of both nulls". Each null is cleared with
    # probability about 0.05 under a pure null, so if the two were independent the expected
    # stage-two rate would be 0.05 * 0.05; they are not independent, so the realised rate is
    # reported beside it rather than taken on faith.
    summary = {
        "phase": PHASE, "root_seed": args.root_seed, **_code_provenance(),
        "counts_tensor": {"path": str(args.tensor), "shape": list(tensor.counts.shape),
                          "digest": tensor.digest, "reads": int(tensor.reads)},
        "feature_table": {"digest": built.digest, "n_genes": built.n_genes,
                          "n_columns": len(built.columns),
                          "response_derived_columns": sorted(table.RESPONSE_DERIVED
                                                             & set(built.columns))},
        "generator": {"digest": spec.digest if spec else "", "max_depth": args.depth},
        "draws": {"screen": args.screen_draws, "confirm": args.confirm_draws,
                  "resolve_rounds": list(args.resolve_draws or ())},
        "counts": {
            "scored": len(scored), "entered_stage_two": len(screened),
            "entered_stage_two_share": round(len(screened) / max(len(scored), 1), 5),
            "expected_stage_two_if_null": round(
                statistics.expected_by_chance(len(scored), 0.05 * 0.05), 2),
            "survivors_bh": survivors,
            "expected_survivors_if_null": round(
                statistics.expected_by_chance(len(scored), Q_LEVEL), 2),
            "survivors_underpowered": underpowered,
            "power_floor": POWER_FLOOR,
            "saturated_confirmation_floor": len(resolved),
            "needed_at_floor_for_bh": int(len(scored) / ((args.confirm_draws + 1) * Q_LEVEL)) + 1,
        },
        "p_value_floor": 1.0 / (max([args.confirm_draws, *(args.resolve_draws or ())]) + 1),
        "confirmation_floor": 1.0 / (args.confirm_draws + 1),
        "smallest_p_value": min(p_values) if p_values else None,
        "environment": {"python": sys.version.split()[0], "numpy": np.__version__,
                        "platform": platform.platform()},
        "notes": list(notes),
    }
    (out / "run.json").write_text(json.dumps(summary, indent=2, sort_keys=True),
                                  encoding="utf-8")
    record.add_output("run", out / "run.json")
    for note in notes:
        record.note(note)
    record.write(str(out / "manifest.json"))
    say(f"  stage two: {len(screened)} of {len(scored)} entered, "
        f"{survivors} survive BH at q={Q_LEVEL} "
        f"({summary['counts']['expected_survivors_if_null']} expected by chance), "
        f"{underpowered} of them under {POWER_FLOOR} separated knockouts")



if __name__ == "__main__":
    raise SystemExit(main())
