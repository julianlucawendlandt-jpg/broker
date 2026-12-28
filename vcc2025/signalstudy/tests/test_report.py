"""The report: a real run end to end, the parity check, and the ranked table."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from data.discovery_runs import (
    DiscoveryRequest,
    SchemeRequest,
    StrengthSpec,
    run_discovery,
    runs_dir,
)

from signalstudy import dataset, report
from signalstudy.errors import ParityError
from signalstudy.module import NAME, SignalModule
from signalstudy.tables_check import read_tsv

PARAMS = {"subgroup_depth": 2, "subgroup_beam": 6, "n_components": 2, "factor_genes": 80}


def _request(**overrides: object) -> DiscoveryRequest:
    return DiscoveryRequest(
        module=NAME, params=PARAMS, sequence_field=dataset.SEQUENCE_FIELD,
        max_candidates=40, max_seconds_per_call=300.0,
        scheme=SchemeRequest(type="adaptive", seed=5, cap=0.8, schedule=(0.4,),
                             strength=StrengthSpec(b=5, subsample=0.8, threshold=0.8),
                             redundancy_rho=0.9, **overrides))


def do_run(tmp_path, tensor, layout, **overrides: object):
    module = SignalModule(layout)
    request = _request(**overrides)
    info = run_discovery(dataset.build(tensor, layout), module, request,
                         root=str(tmp_path / "store"), min_subsample_units=20)
    folder = f"{runs_dir(str(tmp_path / 'store'))}/{info.run_id}"
    return module, info, folder


def test_a_run_produces_a_ranked_table(tmp_path, tensor, layout):
    module, info, folder = do_run(tmp_path, tensor, layout)
    run = report.read_run(folder, tensor.unit_keys)
    rows = report.build(run, tensor, layout, module.details)
    path = report.write(tmp_path / "signal.tsv", rows)
    table = read_tsv(path)
    assert list(table[0]) == list(report.SIGNAL_COLUMNS)
    assert len(table) == len(rows)
    ranks = [row["rank"] for row in table]
    assert ranks == sorted(ranks)
    kept = [row for row in table if row["status"] != "DROPPED"]
    assert len(kept) == info.n_candidates
    assert all(row["how_built"] for row in table)


def test_the_top_ranked_candidate_is_the_planted_one(tmp_path, tensor, layout):
    module, _, folder = do_run(tmp_path, tensor, layout)
    run = report.read_run(folder, tensor.unit_keys)
    rows = [r for r in report.build(run, tensor, layout, module.details)
            if r["status"] != "DROPPED"]
    best = min(rows, key=lambda row: row["rank"])
    assert float(best["gain_per_read"]) > 0.1
    assert best["cross_replicate"] is True
    planted = [r for r in rows if r["key"] == "hand:knockdown_efficacy"]
    assert planted and planted[0]["status"] == "STRONG"


def test_the_pre_registered_list_is_never_absent(tmp_path, tensor, layout):
    module, _, folder = do_run(tmp_path, tensor, layout)
    run = report.read_run(folder, tensor.unit_keys)
    rows = report.build(run, tensor, layout, module.details)
    found = {row["key"] for row in rows}
    assert {f"hand:{f.name}" for f in layout.fields} <= found


def test_the_scale_reference_is_marked(tmp_path, tensor, layout):
    module, _, folder = do_run(tmp_path, tensor, layout)
    run = report.read_run(folder, tensor.unit_keys)
    rows = {row["key"]: row for row in report.build(run, tensor, layout, module.details)}
    assert rows["hand:effect_magnitude"]["scale_reference"] is True
    assert rows["hand:median_depth"]["scale_reference"] is False


def test_parity_catches_a_tampered_score(tmp_path, tensor, layout):
    module, _, folder = do_run(tmp_path, tensor, layout)
    path = f"{folder}/candidates.json"
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    payload["candidates"][0]["score"] += 0.5
    Path(path).write_text(json.dumps(payload), encoding="utf-8")
    run = report.read_run(folder, tensor.unit_keys)
    with pytest.raises(ParityError, match="recomputing the grouping"):
        report.build(run, tensor, layout, module.details)


def test_parity_catches_a_changed_tensor(tmp_path, tensor, layout):
    from signalstudy.tensor import CountsTensor
    module, _, folder = do_run(tmp_path, tensor, layout)
    run = report.read_run(folder, tensor.unit_keys)
    bumped = np.array(tensor.counts)
    bumped[0, :, 0] += 1000
    changed = CountsTensor(counts=bumped, unit_keys=tensor.unit_keys,
                           bin_names=tensor.bin_names)
    with pytest.raises(ParityError):
        report.build(run, changed, layout, module.details)


def test_a_reused_run_reports_the_same_table(tmp_path, tensor, layout):
    """Re-running must not produce a worse table than the first run. A reused run never calls the
    module, so the rule texts are replayed from the run's final step and must come back
    identical."""
    first, _, folder = do_run(tmp_path, tensor, layout)
    original = report.build(report.read_run(folder, tensor.unit_keys), tensor, layout,
                            first.details)
    second, info, folder = do_run(tmp_path, tensor, layout)
    assert info.reused
    assert second.details == {}
    run = report.read_run(folder, tensor.unit_keys)
    replayed = report.replay_details(dataset.build(tensor, layout), second, _request(), run)
    rows = report.build(run, tensor, layout, replayed)
    assert rows == original
    assert not any("not recovered" in str(row["how_built"]) for row in rows)


def test_the_null_is_beaten_by_the_planted_candidate(tmp_path, tensor, layout):
    """A size-preserving permutation of a candidate's own labels is the reference the table
    reports beside the gain. The planted attribute must clear its own null by a wide margin, and
    every candidate's null must be a positive number, because an arbitrary grouping of these
    units earns real gain too."""
    first, _, folder = do_run(tmp_path, tensor, layout)
    rows = report.build(report.read_run(folder, tensor.unit_keys), tensor, layout, first.details,
                        null_b=12, seed=7)
    kept = [r for r in rows if r["status"] != "DROPPED"]
    assert all(float(r["null_median"]) > 0 for r in kept)
    assert all(float(r["gain_per_read"]) == float(r["gain_per_read"]) for r in kept)
    planted = next(r for r in kept if r["key"] == "hand:knockdown_efficacy")
    assert float(planted["gain_over_null"]) > 3
    assert float(planted["gain_per_read"]) > float(planted["null_max"])


def test_the_null_can_be_switched_off(tmp_path, tensor, layout):
    first, _, folder = do_run(tmp_path, tensor, layout)
    rows = report.build(report.read_run(folder, tensor.unit_keys), tensor, layout, first.details,
                        null_b=0)
    assert all(r["null_median"] == "" for r in rows)
    assert all(r["null_b"] in (0, "") for r in rows)
