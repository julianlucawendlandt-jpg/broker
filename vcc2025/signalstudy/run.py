"""Layer 7: the command line.

    python -m signalstudy.run --phase0 OUT/phase0 --phase1 OUT/phase1 \
        --source OUT/phase0/sorted.h5ad --out OUT/signal --sorted-source

Six steps, in order: read the Phase 0 contract, build or reuse the counts tensor, encode the
attributes, assemble the loaded dataset, hand it to `run_discovery`, and write `signal.tsv` with
the provenance record beside it.

The run folder itself is written by the orchestrator under `<out>/discovery_store/runs/<run_id>`
and is not touched here. Re-running the same request returns that folder unchanged, which is why
the tensor's digest is part of the manifest fingerprint: a rebuilt tensor is a different request,
not the same one with new numbers.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from data.discovery_runs import (
    MIN_SUBSAMPLE_UNITS,
    DiscoveryRequest,
    SchemeRequest,
    StrengthSpec,
    prefix_size,
    run_discovery,
    runs_dir,
    scheme_record,
    steps_of,
)

from vcclib.index import CellIndex
from vcclib.manifest import Manifest

from . import attributes as pre
from . import encoding, inputs, report
from .annotations import Annotations, SymbolMap, resolve
from .dataset import SEQUENCE_FIELD
from .dataset import build as build_dataset
from .featurespace import unitlevel
from .generators.clusters import Embedding
from .generators.genesets import GeneSets, coverage, load_gmt
from .module import NAME, VERSION, SignalModule
from .tensor import REPLICATE_SOURCE, BasalStats, CountsTensor
from .tensor import build as build_tensor

#: The specification's settings for a dataset of 145 units. Each is at the edge of the range the
#: subsystem allows, because the subsystem was dimensioned for thousands of units: the strength
#: subsamples are as large as they may be, there are as many of them as there may be, and the
#: consumption cap is as high as it goes, which still leaves 20 per cent of the units outside
#: selection entirely.
DEFAULT_SCHEME = {"cap": 0.8, "schedule": (0.2, 0.4, 0.6), "subsample": 0.8, "b": 50,
                  "threshold": 0.8, "redundancy_rho": 0.9, "saturation_tol": 0.05}

#: `run_discovery` refuses a run whose strength subsamples hold fewer units than this. Its own
#: default is 1000, so at 145 units the run would not start; the override is the one framework
#: limit this study sets aside, and it is recorded in the run and in the manifest.
MIN_SUBSAMPLE_UNITS_OVERRIDE = 30

def _coarseness_note(floor: int, subsample: int) -> str | None:
    """Said only when the floor was actually lowered.

    The perturbation mapping has 145 units and has to override the floor; the transposed gene
    mapping has 16,038 and does not. Saying it of both would put a false statement in the record
    of the run where stability selection works exactly as designed.
    """
    if floor >= MIN_SUBSAMPLE_UNITS:
        return (f"stability is measured over {subsample} units per subsample, above "
                f"run_discovery's own floor of {MIN_SUBSAMPLE_UNITS}; the mechanism is operating "
                "inside its design range and the floor was not overridden")
    return (f"stability over {subsample} units per subsample is coarser than the mechanism was "
            f"designed for: run_discovery's floor is {MIN_SUBSAMPLE_UNITS} and this run lowers it "
            f"to {floor}. It is still the right selection control, it is simply less sharp here "
            "than on a transcript-scale dataset.")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--phase0", required=True, help="Phase 0 output directory")
    p.add_argument("--phase1", default="", help="Phase 1 output directory; its manifest names "
                                                "the eligible perturbations and the root seed")
    p.add_argument("--source", default="", help="the h5ad the counts are summed from; not "
                                                "needed with --tensor")
    p.add_argument("--out", required=True, help="output directory")
    p.add_argument("--mapping", choices=("perturbations", "genes"), default="perturbations")
    p.add_argument("--root-seed", type=int, default=0,
                   help="0 takes the root seed from the Phase 1 manifest")
    p.add_argument("--replicate", type=int, default=0,
                   help="which Phase 1 replicate's halves are the two replicates")
    p.add_argument("--sorted-source", action="store_true",
                   help="the source is Phase 0's sorted copy")
    p.add_argument("--tensor", default="", help="reuse a saved counts tensor instead of "
                                                "building one")
    p.add_argument("--annotations", default="",
                   help="a directory of external gene annotation; each source is resolved by the "
                        "globs in annotations.SOURCES and any that is absent is simply not "
                        "declared")
    p.add_argument("--gene-sets", default="", help="a GMT library for the gene-set family; "
                                                   "overrides the one under --annotations")
    p.add_argument("--embedding", default="", help="an .npz with `keys` and `vectors` for the "
                                                   "embedding-cluster family")
    p.add_argument("--min-gene-reads", type=int, default=inputs.MIN_GENE_READS,
                   help="transposed mapping: fewest pooled reads a gene unit needs")
    p.add_argument("--seed", type=int, default=20251219, help="the scheme seed")
    p.add_argument("--cap", type=float, default=DEFAULT_SCHEME["cap"])
    p.add_argument("--subsample", type=float, default=DEFAULT_SCHEME["subsample"])
    p.add_argument("--strength-b", type=int, default=DEFAULT_SCHEME["b"])
    p.add_argument("--threshold", type=float, default=DEFAULT_SCHEME["threshold"])
    p.add_argument("--redundancy-rho", type=float, default=DEFAULT_SCHEME["redundancy_rho"])
    p.add_argument("--min-subsample-units", type=int, default=MIN_SUBSAMPLE_UNITS_OVERRIDE)
    p.add_argument("--null-permutations", type=int, default=report.NULL_PERMUTATIONS,
                   help="size-preserving permutations per candidate; 0 leaves the null columns "
                        "empty")
    p.add_argument("--max-candidates", type=int, default=200)
    p.add_argument("--max-seconds", type=float, default=600.0)
    p.add_argument("--subgroup-depth", type=int, default=3)
    p.add_argument("--subgroup-beam", type=int, default=24)
    p.add_argument("--n-components", type=int, default=6)
    p.add_argument("--component-bands", type=int, default=4)
    p.add_argument("--factor-genes", type=int, default=2000)
    p.add_argument("--extra-features", default="",
                   help="a features.tsv whose columns are added as unit-level attributes; "
                        "off by default, so a run without it is unchanged")
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    say = (lambda _: None) if args.quiet else (lambda text: print(text, flush=True))
    started = time.time()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    root_seed, eligible = _phase1(args, say)
    record = Manifest.start("signal", root_seed, _parameters(args, root_seed, len(eligible)))
    record.note(f"replicate source: {REPLICATE_SOURCE}")

    with record.timed("inputs"):
        found = _inputs(args, eligible, record, say)
    with record.timed("encode"):
        layout = encoding.build(found.tensor.unit_keys, found.values, found.declared)
        for note in (*found.notes, *layout.notes):
            record.note(note)
        say(f"  layout: {len(layout.fields)} fields over {layout.width} symbols, digest "
            f"{layout.digest[:12]}")
        for field in layout.fields:
            say(f"     {field.name:26s} {field.levels} groups, sizes {list(field.group_sizes)}")
    with record.timed("discovery"):
        info, module, request, loaded = _discover(args, found, layout, record, say)
        widest = prefix_size(request.scheme.cap, len(layout.unit_keys))
        record.note(_coarseness_note(int(args.min_subsample_units),
                                     round(request.scheme.strength.subsample * widest)))
    with record.timed("report"):
        folder = Path(runs_dir(str(out / "discovery_store"))) / info.run_id
        run = report.read_run(folder, found.tensor.unit_keys)
        details = module.details
        if not details:
            say("  rules: the run was reused, replaying its final step to recover them")
            details = report.replay_details(loaded, module, request, run)
            record.note("the run was reused; the rule texts were replayed from its final step")
        rows = report.build(run, found.tensor, layout, details,
                            null_b=int(args.null_permutations), seed=record.root_seed)
        unnameable = int(run.diagnostics.get("n_unnameable", 0))
        if unnameable:
            record.note(f"{unnameable} proposals named more than {encoding.MAX_MEMBERS} units and "
                        f"could not be encoded as a barcode set, so they never became candidates "
                        f"and have no row; the barcode encoding cannot name a group larger than "
                        f"a kmer_set's {encoding.MAX_MEMBERS}-k-mer cap")
        path = report.write(out / "signal.tsv", rows)
        record.add_output("signal.tsv", path)
        say(f"  signal.tsv: {len(rows)} rows ({len(run.rows)} ranked, {len(run.dropped)} "
            f"screened out)")

    _provenance(out, args, found, layout, info, request, run, record)
    record.write(out / "manifest.json")
    say(f"\ndone in {time.time() - started:.0f} s; run {info.run_id}, stop {info.stop}, "
        f"{info.n_strong} of {info.n_candidates} candidates STRONG")
    return 0


def _phase1(args: argparse.Namespace, say: Any) -> tuple[int, list[str]]:
    """(root seed, the eligible perturbations) from the Phase 1 manifest, else from Phase 0.

    Taking the list from Phase 1 rather than recomputing it is what makes the two studies agree
    on which 145 perturbations exist: the ceiling study already applied the minimum-cell rule and
    recorded both the survivors and why the others went.
    """
    if args.phase1:
        manifest = json.loads((Path(args.phase1) / "manifest.json").read_text(encoding="utf-8"))
        eligible = list(manifest["parameters"]["ladder_plan"]["eligible"])
        seed = int(args.root_seed or manifest["root_seed"])
        say(f"  phase 1: {len(eligible)} eligible perturbations, root seed {seed}")
        return seed, sorted(eligible)
    table = inputs.read_perturbation_table(str(Path(args.phase0) / "perturbations.tsv"))
    eligible = sorted(k for k, row in table.items() if row["n_cells_ge_min"] == "true")
    if not args.root_seed:
        raise SystemExit("--root-seed is required without --phase1")
    # Phase 0 counts the control pool as a perturbation; Phase 1's eligible list does not, and
    # neither may this. The pooled distribution across the perturbations *is* the baseline every
    # gain is measured against, so admitting the controls as a unit would put the reference
    # inside the thing it is the reference for. Phase 0 names the label in its data report.
    control = _control_label(Path(args.phase0))
    dropped = [k for k in eligible if k == control]
    eligible = [k for k in eligible if k != control]
    say(f"  phase 0: {len(eligible)} perturbations reach the minimum cell count"
        + (f"; {control!r} excluded, controls are not units" if dropped else ""))
    return int(args.root_seed), eligible


def _control_label(phase0: Path) -> str:
    """The control label Phase 0 discovered, so it is never hard-coded here."""
    report = phase0 / "data_report.json"
    if not report.exists():
        raise SystemExit(f"{report} is missing; it names the control label that must not be "
                         "treated as a unit")
    label = json.loads(report.read_text(encoding="utf-8")).get("control_label")
    if not label:
        raise SystemExit(f"{report} has no control_label")
    return str(label)


def _inputs(args: argparse.Namespace, eligible: list[str], record: Manifest,
            say: Any) -> inputs.Inputs:
    phase0 = Path(args.phase0)
    index_path = phase0 / "cell_index.npz"
    record.add_input("cell_index", index_path)
    index = CellIndex.load(index_path)
    tensor_path = Path(args.tensor) if args.tensor else Path(args.out) / "counts_tensor.npz"
    basal_path = tensor_path.with_name(tensor_path.stem + "_basal.npz")
    if tensor_path.exists() and basal_path.exists():
        say(f"  tensor: reusing {tensor_path}")
        tensor, basal = CountsTensor.load(tensor_path), BasalStats.load(basal_path)
    else:
        if not args.source:
            raise SystemExit("--source is required when no saved tensor is present")
        record.add_input("source", args.source, checksum=False)
        say(f"  tensor: building from {args.source}")
        tensor, basal = build_tensor(index, args.source, eligible, root_seed=record.root_seed,
                                     replicate=args.replicate,
                                     sorted_source=args.sorted_source, say=say)
        tensor.save(tensor_path)
        basal.save(basal_path)
    record.add_output("counts_tensor", tensor_path)
    record.add_output("counts_tensor_basal", basal_path)
    if tuple(tensor.unit_keys) != tuple(eligible):
        raise SystemExit(f"the saved tensor holds {len(tensor.unit_keys)} units that are not "
                         "the eligible list; delete it or pass --tensor")
    keys = tensor.bin_names if args.mapping == "genes" else tensor.unit_keys
    found = _annotation(args, keys, tensor.bin_names, record, say)
    if args.mapping == "genes":
        return inputs.genes(tensor, basal, args.min_gene_reads, found)
    table = inputs.read_perturbation_table(str(phase0 / "perturbations.tsv"))
    record.add_input("perturbations", phase0 / "perturbations.tsv")
    built = inputs.perturbations(tensor, basal, index, table, found)
    return _with_features(args, built, tensor.unit_keys, record, say)


def _with_features(args: argparse.Namespace, built: inputs.Inputs, keys: Sequence[str],
                   record: Manifest, say: Any) -> inputs.Inputs:
    """`built` with the pair-level feature table's columns added, when one was passed.

    The brief asks for the same table to be scored at the unit level as well as at the pair
    level. This is that, and nothing more: the existing quantile binning, rare-level collapsing
    and subgroup conjunction search run over the new columns unchanged. Without the flag the
    function returns what it was given, so every earlier run reproduces byte for byte.
    """
    if not args.extra_features:
        return built
    merged = unitlevel.merge(built, args.extra_features, keys)
    record.add_input("extra_features", args.extra_features, checksum=False)
    added = len(merged.declared) - len(built.declared)
    say(f"  extra attributes: {added} columns from {args.extra_features}, "
        f"{len(merged.declared)} declared in all")
    return merged


def _annotation(args: argparse.Namespace, keys: Sequence[str], measured: Sequence[str],
                record: Manifest, say: Any) -> Annotations:
    """The external annotation, or an empty one when no directory was given.

    For the transposed mapping the values are built over every measured gene before the thin ones
    are dropped, so that `inputs.genes` can select the units it keeps without the annotation and
    the unit list disagreeing about which row is which.
    """
    if not args.annotations:
        record.note("no annotation directory supplied: the four annotated attributes "
                    "(transcription_factor, protein_complex, paralog_presence, "
                    "regulatory_out_degree) were not declared and not tested")
        return Annotations.empty()
    paths = resolve(args.annotations)
    symbols = SymbolMap.empty()
    if "symbols" in paths:
        # Pinned to the measured genes: an alias that would merge two genes this dataset holds
        # apart is refused, so a unit is never annotated as a different gene. `TAZ` and `WWTR1`
        # are the case that forced it.
        symbols = SymbolMap.load(paths["symbols"], paths.get("synonyms")).pinned(measured)
    say(f"  annotation: {len(paths)} sources under {args.annotations}, "
        f"{len(symbols)} symbol aliases")
    found = Annotations.build(keys, paths, symbols)
    for name, path in found.sources.items():
        record.add_input(f"annotation_{name}", path, checksum=False)
    for note in found.notes:
        # Said here, recorded once by the `Inputs` the caller builds: `_inputs` carries these
        # notes through and `main` writes them, so recording them again would double every line.
        say(f"     {note}")
    missing = [a.name for a in pre.ANNOTATION_ATTRIBUTES if a.name not in found.values]
    if missing:
        record.note(f"annotated attributes without a source and so not declared: "
                    f"{', '.join(missing)}")
    return found


def _discover(args: argparse.Namespace, found: inputs.Inputs, layout: encoding.Layout,
              record: Manifest, say: Any) -> tuple[Any, SignalModule, DiscoveryRequest, Any]:
    sets, embedding = _external(args, found, record, say)
    module = SignalModule(layout, gene_sets=sets, embedding=embedding)
    request = DiscoveryRequest(
        module=NAME, params=_params(args), sequence_field=SEQUENCE_FIELD,
        max_candidates=args.max_candidates, max_seconds_per_call=args.max_seconds,
        scheme=SchemeRequest(type="adaptive", seed=args.seed, cap=args.cap,
                             schedule=tuple(f for f in DEFAULT_SCHEME["schedule"]
                                            if f < args.cap),
                             strength=StrengthSpec(b=args.strength_b,
                                                   subsample=args.subsample,
                                                   threshold=args.threshold),
                             saturation_tol=DEFAULT_SCHEME["saturation_tol"],
                             redundancy_rho=args.redundancy_rho))
    loaded = build_dataset(found.tensor, layout, mapping=found.mapping)
    steps = steps_of(request.scheme)
    say(f"  discovery: {len(found.tensor.unit_keys)} units, schedule {list(steps)}, "
        f"{args.strength_b} strength subsamples per step")
    info = run_discovery(loaded, module, request,
                         lambda kind, data: say(f"     {kind}: {data}"),
                         root=str(Path(args.out) / "discovery_store"),
                         min_subsample_units=args.min_subsample_units)
    record.note(f"run {info.run_id} stopped {info.stop} after "
                f"{info.consumption['steps']} executed steps at fraction "
                f"{info.consumption['fraction']}")
    return info, module, request, loaded


def _external(args: argparse.Namespace, found: inputs.Inputs, record: Manifest,
              say: Any) -> tuple[GeneSets, Embedding]:
    """The two gated families' inputs, and a recorded note when they are absent.

    Absence is the normal case here and it is a limitation of the run, not of the code: a gene
    set library and a gene embedding are external annotations this machine does not hold.
    """
    sets = GeneSets.empty()
    library = args.gene_sets
    if not library and args.annotations:
        library = str(resolve(args.annotations).get("gene_sets", ""))
    if library:
        sets = load_gmt(library)
        record.add_input("gene_sets", library)
        hit = coverage(sets, found.tensor.unit_keys)
        say(f"  gene sets: {len(sets)} sets ({sets.duplicates} folded away as duplicates), "
            f"{hit} of {len(found.tensor.unit_keys)} units covered")
        record.note(f"gene sets: {len(sets)} distinct from {library}, {sets.duplicates} folded "
                    f"away as duplicate membership, covering {hit} units")
    else:
        record.note("gene-set family: no library supplied, so it proposed nothing; this is the "
                    "family the specification ranks first by value per unit of work")
    embedding = Embedding.empty()
    if args.embedding:
        with __import__("numpy").load(args.embedding, allow_pickle=False) as data:
            embedding = Embedding(source=args.embedding,
                                  keys=tuple(str(k) for k in data["keys"]),
                                  vectors=data["vectors"])
        record.add_input("embedding", args.embedding)
        record.note(f"embedding: {len(embedding)} vectors from {args.embedding}")
    else:
        record.note("embedding-cluster family: no embedding supplied, so it proposed nothing")
    return sets, embedding


def _params(args: argparse.Namespace) -> dict[str, Any]:
    return {"min_support": pre.MIN_SUPPORT, "subgroup_depth": args.subgroup_depth,
            "subgroup_beam": args.subgroup_beam, "n_components": args.n_components,
            "component_bands": args.component_bands, "factor_genes": args.factor_genes}


def _parameters(args: argparse.Namespace, root_seed: int, n_units: int) -> dict[str, Any]:
    return {"mapping": args.mapping, "n_units": n_units, "root_seed": root_seed,
            "replicate": args.replicate, "scheme_seed": args.seed,
            "min_subsample_units": args.min_subsample_units,
            "min_subsample_units_default": MIN_SUBSAMPLE_UNITS,
            "max_candidates": args.max_candidates,
            "max_seconds_per_call": args.max_seconds,
            "module": {"name": NAME, "version": VERSION}, "module_params": _params(args),
            "pre_registered_digest": pre.DIGEST, "min_support": pre.MIN_SUPPORT,
            "quantiles": pre.DEFAULT_QUANTILES,
            "controls_as_unit": False, "min_gene_reads": args.min_gene_reads}


def _provenance(out: Path, args: argparse.Namespace, found: inputs.Inputs,
                layout: encoding.Layout, info: Any, request: DiscoveryRequest,
                run: report.Run, record: Manifest) -> None:
    """`provenance.json`: everything the specification asks be recorded beside `signal.tsv`.

    The manifest already carries the seeds, the package versions and the file checksums; this
    adds what is specific to a discovery run — the frozen list and its hash, the scheme as the
    orchestrator recorded it, the overridden floor, the layout, and the tensor's checksum.
    """
    payload = {
        "run_id": info.run_id, "stop": info.stop, "consumption": dict(info.consumption),
        "mapping": found.mapping,
        "counts_tensor": {"digest": found.tensor.digest, "shape": list(
            found.tensor.counts.shape), "reads": found.tensor.reads,
            "replicate_ids": list(found.tensor.replicate_ids),
            "replicate_source": REPLICATE_SOURCE},
        "pre_registered": {"digest": pre.DIGEST,
                           "attributes": [a.as_dict() for a in found.declared],
                           "gated": {k: dict(v) for k, v in pre.GATED.items()}},
        "module": {"name": NAME, "version": VERSION, "params": dict(request.params)},
        "scheme": scheme_record(request.scheme),
        "min_subsample_units": args.min_subsample_units,
        "layout": layout.as_dict(),
        "diagnostics": dict(run.diagnostics),
        "units_consumed": list(run.unit_keys),
        "environment": record.as_dict()["environment"],
    }
    path = out / "provenance.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
                    encoding="utf-8")
    record.add_output("provenance.json", path)


if __name__ == "__main__":
    sys.exit(main())
