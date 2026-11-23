"""Layer 6: plan file -> core.prospective.run -> plan tables and plan.json (experiment planning
v1). The only data module that imports `core.prospective`.

    python -m data.plan PLAN.toml --out DIR [--overwrite]

Prints one written path per line and exits 0. On invalid input (DataError, or the core's
InvalidPlan) it prints "error: ..." and every problem on stderr, writes nothing and exits 2.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import core
from core import prospective
from core.types import InvalidPlan, PlanResult

from . import __version__ as DATA_VERSION
from . import export, plans
from .contracts import DataError


@dataclass(frozen=True)
class PlanReport:
    plan_id: str
    paths: Mapping[str, str]                 # table name (and "plan") -> path


def plan_record(req: plans.PlanRequest, result: PlanResult) -> dict[str, Any]:
    """The content of plan.json: the [plan] id, plan_id, versions, the request (every Scenario
    and PlanSpec field, the source of each value, the preset) and the result's provenance."""
    def fields(record: Any) -> dict[str, Any]:
        return {f.name: export.jsonable(getattr(record, f.name))
                for f in dataclasses.fields(record)}

    return {"plan": req.id, "plan_id": plans.plan_id(req), "data_version": DATA_VERSION,
            "core_version": core.__version__,
            "request": {"scenario": fields(req.scenario), "spec": fields(req.spec),
                        "sources": dict(req.sources), "preset": req.preset},
            "provenance": export.jsonable(result.provenance)}


def run(plan_path: str, out_dir: str, overwrite: bool = False) -> PlanReport:
    """Plan one experiment and write its three tables and plan.json. Everything that can fail
    (the folder check, loading, the plan) happens before the first file is written."""
    if os.path.isdir(out_dir) and os.listdir(out_dir) and not overwrite:
        raise DataError(f"output folder {out_dir} is not empty (pass overwrite to replace)")
    req = plans.load(plan_path)
    result = prospective.run(req.scenario, req.spec)
    tables = export.plan_tables(result, req)
    paths = dict(zip(tables, export.write(tables, out_dir), strict=True))
    paths["plan"] = os.path.join(out_dir, "plan.json")
    with open(paths["plan"], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan_record(req, result), fh, indent=2, sort_keys=True)
        fh.write("\n")
    return PlanReport(plan_id=plans.plan_id(req), paths=paths)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data.plan",
                                     description="Plan an experiment from a plan file.")
    parser.add_argument("plan", help="the plan file (TOML)")
    parser.add_argument("--out", required=True, help="the folder for the tables and plan.json")
    parser.add_argument("--overwrite", action="store_true",
                        help="write into a folder that already holds files")
    args = parser.parse_args(argv)
    try:
        report = run(args.plan, args.out, args.overwrite)
    except (DataError, InvalidPlan) as err:
        problems = getattr(err, "violations", None) or getattr(err, "problems", None)
        headline = "invalid plan" if problems else str(err)
        print(f"error: {headline}", *(f"  {p}" for p in problems or ()), sep="\n",
              file=sys.stderr)
        return 2
    for path in report.paths.values():
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
