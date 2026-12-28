"""Compare two pair-level runs: does a finding hold when the unit axis grows?

    python -m signalstudy.pairs.compare --before <dir> --after <dir> --out <dir>

The merged dataset doubles the knockouts, from 145 to 292, while leaving the measured genes and
the control pool exactly as they were. That makes the second run a genuine replication test for
every hypothesis the first one ranked, and a power test for the ones it could not settle.

Three things are reported, because they answer different questions:

* **Replication** - of the hypotheses that cleared both nulls on 145 units, how many still do on
  292. A finding that survives a doubling of the unit axis is not a fluke of which perturbations
  happened to be in the training split.
* **Rank movement** - where each shared hypothesis sits in the two tables. A real effect should
  hold its rank or improve; one that drifts down was being carried by a few units.
* **What only the larger run finds** - hypotheses that could not be posed before, because no
  knockout in the training split belonged to the set.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from vcclib.tables import write_table

COLUMNS = ("name", "family", "origin", "status", "n_marked_before", "n_marked_after",
           "gain_before", "gain_after", "gain_ratio", "xpair_before", "xpair_after",
           "survives_before", "survives_after", "rank_before", "rank_after", "rank_change")


def _rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return {row["name"]: row for row in csv.DictReader(fh, delimiter="\t")}


def _float(row: dict[str, str] | None, key: str) -> float:
    if row is None:
        return float("nan")
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError):
        return float("nan")


def compare(before: dict[str, dict[str, str]],
            after: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """One row per hypothesis in either run."""
    out = []
    for name in sorted(set(before) | set(after)):
        b, a = before.get(name), after.get(name)
        status = ("shared" if b and a else "only_before" if b else "only_after")
        gb, ga = _float(b, "gain_per_read"), _float(a, "gain_per_read")
        out.append({
            "name": name,
            "family": (a or b or {}).get("family", ""),
            "origin": (a or b or {}).get("origin", ""),
            "status": status,
            "n_marked_before": (b or {}).get("n_marked", ""),
            "n_marked_after": (a or {}).get("n_marked", ""),
            "gain_before": gb if np.isfinite(gb) else "",
            "gain_after": ga if np.isfinite(ga) else "",
            "gain_ratio": ga / gb if np.isfinite(gb) and np.isfinite(ga) and gb > 0 else "",
            "xpair_before": _float(b, "gain_over_pairing_null") if b else "",
            "xpair_after": _float(a, "gain_over_pairing_null") if a else "",
            "survives_before": (b or {}).get("survives", ""),
            "survives_after": (a or {}).get("survives", ""),
            "rank_before": (b or {}).get("rank", ""),
            "rank_after": (a or {}).get("rank", ""),
            "rank_change": (int((b or {}).get("rank") or 0) - int((a or {}).get("rank") or 0)
                            if b and a else ""),
        })
    return out


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, object]:
    """The headline: what replicated, what did not, what is new."""
    shared = [r for r in rows if r["status"] == "shared"]
    held = [r for r in shared if r["survives_before"] == "both"]
    kept = [r for r in held if r["survives_after"] == "both"]
    lost = [r for r in held if r["survives_after"] != "both"]
    gained = [r for r in shared
              if r["survives_before"] not in ("both", "") and r["survives_after"] == "both"]
    fresh = [r for r in rows if r["status"] == "only_after" and r["survives_after"] == "both"]
    return {
        "n_before": sum(1 for r in rows if r["status"] in ("shared", "only_before")),
        "n_after": sum(1 for r in rows if r["status"] in ("shared", "only_after")),
        "n_shared": len(shared),
        "cleared_both_before": len(held),
        "replicated": len(kept),
        "replication_rate": round(len(kept) / len(held), 4) if held else None,
        "lost": len(lost),
        "lost_names": [r["name"] for r in sorted(lost, key=lambda r: -_num(r["gain_before"]))][:20],
        "promoted_by_the_larger_run": len(gained),
        "new_and_clearing_both": len(fresh),
        "new_names": [r["name"] for r in sorted(fresh, key=lambda r: -_num(r["gain_after"]))][:20],
    }


def _num(value: object) -> float:
    try:
        return float(value)                                   # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -np.inf


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="compare two pair-level runs")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = compare(_rows(Path(args.before) / "pairs.tsv"), _rows(Path(args.after) / "pairs.tsv"))
    write_table(str(out / "comparison.tsv"), COLUMNS, rows, sort_by=("name",))
    found = summarise(rows)
    (out / "comparison.json").write_text(json.dumps(found, indent=2, sort_keys=True),
                                         encoding="utf-8")
    for key, value in found.items():
        if not isinstance(value, list):
            print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
