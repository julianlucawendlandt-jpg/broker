from pathlib import Path

import pytest

from gatestudy.config import ConfigError, load

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def test_smoke_and_pilot_load():
    s = load(CONFIGS / "smoke.yaml")
    assert s.stage == "SMOKE" and s.looks == (5, 10, 15, 20) and list(s.tasks) == ["T1", "T2", "T4"]
    p = load(CONFIGS / "pilot.yaml")
    assert p.replicates == 5 and p.tasks["T4"].audit == "rest"


def test_main_is_rejected_until_locked_and_lists_every_problem():
    with pytest.raises(ConfigError) as err:
        load(CONFIGS / "main.yaml")
    text = str(err.value)
    for what in ("delta_star.T1/M1", "delta_star.T4/M3", "kappa.T1", "kappa.T2",
                 "sklearn_version", "cpu_hours_max"):
        assert what in text
    assert len(err.value.problems) == 12 + 2 + 2
    load(CONFIGS / "main.yaml", strict=False)


def test_invalid_values_are_collected(tmp_path):
    text = (CONFIGS / "smoke.yaml").read_text(encoding="utf-8")
    bad = text.replace("alpha: 0.05", "alpha: 2").replace("looks: [5, 10, 15, 20]",
                                                          "looks: [5, 10, 15]")
    p = tmp_path / "bad.yaml"
    p.write_text(bad, encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        load(p)
    assert len(err.value.problems) == 2


def test_null_counts_are_read_from_the_unquoted_yaml_key():
    # `null: 6` (SPEC 12.1) parses to the key None in YAML; T3 and T4 must still get their nulls.
    m = load(CONFIGS / "main.yaml", strict=False)
    assert (m.tasks["T3"].null, m.tasks["T4"].null) == (6, 4)
    assert m.tasks["T1"].null == 0
    assert load(CONFIGS / "smoke.yaml").tasks["T4"].null == 4


def test_optional_tasks_are_refused(tmp_path):
    # Every listed task is required, so the golden files depend on the config alone.
    text = (CONFIGS / "smoke.yaml").read_text(encoding="utf-8")
    p = tmp_path / "optional.yaml"
    p.write_text(text.replace("null: 4}", "null: 4, optional: true}"), encoding="utf-8")
    with pytest.raises(ConfigError, match="optional: no longer supported"):
        load(p)


def test_a_missing_dataset_is_an_error_not_a_skip(tmp_path):
    from gatestudy.tasks import realdata
    from gatestudy.tasks.registry import build
    text = (CONFIGS / "smoke.yaml").read_text(encoding="utf-8")
    p = tmp_path / "empty_home.yaml"
    p.write_text(text.replace("data_home: ~/scikit_learn_data",
                              f"data_home: '{tmp_path.as_posix()}/empty'"), encoding="utf-8")
    cfg = load(p)
    assert "T4" in cfg.tasks
    with pytest.raises(realdata.DataUnavailable, match="download is false"):
        build(cfg, "T4", cfg.stage, 0)
