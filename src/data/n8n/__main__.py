"""Command line of the n8n connector.

    python -m data.n8n pull    --mapping M.json --snapshot S.json [--base-url URL]
    python -m data.n8n analyse --mapping M.json --snapshot S.json --out DIR
                               [--versions A,B] [--compare A:B ...] [--baseline S,...]
                               [--hypotheses S,...] [--delta-star 0.10] [--seed 0] ...
    python -m data.n8n discover --mapping M.json --snapshot S.json --out DIR
                               [--version V] [--discovery-share 0.5] [--max-features 30]
                               [--baseline S,...] [--delta-star 0.10] [--seed 0] ...

    python -m data.n8n runs    --mapping M.json --snapshot S.json --out DIR
                               [--versions A,B] [--share 0.5] [--seed 0] [--max-patterns 30]
                               [--no-discovery]

discover finds step patterns on a share of the cases and confirms them on the others
(`discover.run`); it needs a snapshot pulled with "trajectory": true.

runs writes the snapshot as run records for the workflow-runs adapter (DIR/runs.jsonl), with
step patterns found on a share of the cases (DIR/patterns.json, `data.stepdiscovery`) when the
snapshot has trajectories, and a manifest (DIR/manifest.toml) for `python -m data.pipeline`.

pull reads the API key from the N8N_API_KEY environment variable. Exit 0 on success, 2 for
invalid input or an API error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence

from evalcore.run import analyse
from evalcore.types import EvalError, EvalSpec

from .. import stepdiscovery
from ..adapters.workflow import load_runs
from ..contracts import DataError
from . import build, discover, export, fetch, mapping, runs


def _list(text: str | None) -> tuple | None:
    return None if text is None else tuple(x.strip() for x in text.split(",") if x.strip())


def _pull(args: argparse.Namespace) -> int:
    m = mapping.load(args.mapping)
    client = fetch.Client.from_env(args.base_url or m.base_url)
    result = fetch.pull(client, m, args.snapshot, progress=lambda t: print(t, file=sys.stderr))
    print(json.dumps(result, sort_keys=True))
    return 0


def _analyse(args: argparse.Namespace) -> int:
    m = mapping.load(args.mapping)
    data, info = build.build(fetch.load(args.snapshot), m)
    comparisons = None
    if args.compare:
        comparisons = tuple(tuple(pair.split(":", 1)) for pair in args.compare)
    spec = EvalSpec(hypotheses=_list(args.hypotheses), baseline=_list(args.baseline) or (),
                    versions=_list(args.versions), comparisons=comparisons,
                    alpha=args.alpha, power_target=args.power_target,
                    delta_star=args.delta_star, n_perm=args.n_perm, n_boot=args.n_boot,
                    n_sim=args.n_sim, min_cases=args.min_cases, seed=args.seed,
                    multiplicity="NONE" if args.no_adjust else "HOLM")
    if args.list:
        print(json.dumps({"versions": list(data.versions), "slices": list(data.slices),
                          "build": export.plain(info)}, indent=1))
        return 0
    report = analyse(data, spec, on_progress=lambda t: print(t, file=sys.stderr))
    for path in export.write(report, info, args.out, spec.delta_star):
        print(path)
    return 0


def _discover(args: argparse.Namespace) -> int:
    m = mapping.load(args.mapping)

    def say(text: str) -> None:
        print(text, file=sys.stderr)

    dspec = discover.DiscoverSpec(version=args.version, discovery_share=args.discovery_share,
                                  max_features=args.max_features, seed=args.seed)
    data, info = discover.run(fetch.load(args.snapshot), m, dspec, progress=say)
    spec = EvalSpec(hypotheses=_list(args.hypotheses), baseline=_list(args.baseline) or (),
                    alpha=args.alpha, power_target=args.power_target,
                    delta_star=args.delta_star, n_perm=args.n_perm, n_boot=args.n_boot,
                    n_sim=args.n_sim, min_cases=args.min_cases, seed=args.seed,
                    multiplicity="NONE" if args.no_adjust else "HOLM")
    report = analyse(data, spec, on_progress=say)
    for path in export.write(report, info, args.out, spec.delta_star):
        print(path)
    return 0


def _runs(args: argparse.Namespace) -> int:
    m = mapping.load(args.mapping)
    found = runs.records(fetch.load(args.snapshot), m)
    versions = _list(args.versions) or ()
    with_steps = any(r.get("steps") for r in found)
    discover_steps = with_steps and not args.no_discovery
    path = runs.write(args.out, found, m.name, versions, patterns=discover_steps)
    if discover_steps:
        spec = stepdiscovery.StepDiscoverySpec(versions=versions, share=args.share,
                                               seed=args.seed, max_patterns=args.max_patterns)
        loaded = load_runs([(os.path.join(args.out, "runs.jsonl"), "runs.jsonl")])
        document = stepdiscovery.discover(loaded, spec,
                                          progress=lambda t: print(t, file=sys.stderr))
        stepdiscovery.write(os.path.join(args.out, "patterns.json"), document)
        print(os.path.join(args.out, "patterns.json"))
    print(path)
    return 0


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--baseline", default=None)
    p.add_argument("--hypotheses", default=None)
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--power-target", type=float, default=0.8)
    p.add_argument("--delta-star", type=float, default=0.10)
    p.add_argument("--n-perm", type=int, default=1000)
    p.add_argument("--n-boot", type=int, default=1000)
    p.add_argument("--n-sim", type=int, default=200)
    p.add_argument("--min-cases", type=int, default=10)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--no-adjust", action="store_true", help="raw p values (no Holm)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data.n8n",
                                     description="Evaluate n8n workflow executions.")
    sub = parser.add_subparsers(dest="command", required=True)
    pull = sub.add_parser("pull", help="fetch new executions into the snapshot")
    pull.add_argument("--mapping", required=True)
    pull.add_argument("--snapshot", required=True)
    pull.add_argument("--base-url", default=None)
    an = sub.add_parser("analyse", help="analyse the snapshot")
    an.add_argument("--mapping", required=True)
    an.add_argument("--snapshot", required=True)
    an.add_argument("--out", default=None)
    an.add_argument("--list", action="store_true", help="only list versions and slices")
    an.add_argument("--versions", default=None, help="versions whose slices are tested")
    an.add_argument("--compare", action="append", default=None, metavar="REF:CAND")
    _common(an)
    di = sub.add_parser("discover", help="find step patterns and confirm them on held-out cases")
    di.add_argument("--mapping", required=True)
    di.add_argument("--snapshot", required=True)
    di.add_argument("--out", required=True)
    di.add_argument("--version", default=None, help="default: the version with most records")
    di.add_argument("--discovery-share", type=float, default=0.5)
    di.add_argument("--max-features", type=int, default=30)
    _common(di)
    ru = sub.add_parser("runs", help="write run records and a manifest for the pipeline")
    ru.add_argument("--mapping", required=True)
    ru.add_argument("--snapshot", required=True)
    ru.add_argument("--out", required=True)
    ru.add_argument("--versions", default=None, help="versions analysed (default: all)")
    ru.add_argument("--share", type=float, default=0.5, help="share of cases for discovery")
    ru.add_argument("--seed", type=int, default=0)
    ru.add_argument("--max-patterns", type=int, default=30)
    ru.add_argument("--no-discovery", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "analyse" and not args.list and not args.out:
        parser.error("analyse needs --out (or --list)")
    commands = {"pull": _pull, "analyse": _analyse, "discover": _discover, "runs": _runs}
    try:
        return commands[args.command](args)
    except (DataError, EvalError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
