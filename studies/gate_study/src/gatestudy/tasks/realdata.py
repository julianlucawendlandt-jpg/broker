"""Real-data tasks (SPEC 4.1): T3 covtype, T4 California housing, through scikit-learn's
fetchers. With downloading off and no local copy, loading fails and names the expected path
(open point O-4)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

COVTYPE_NUMERIC = 10            # the first 10 columns are numeric
COVTYPE_WILDERNESS = slice(10, 14)
COVTYPE_SOIL = slice(14, 54)


class DataUnavailable(RuntimeError):
    pass


def _home(data_home: str) -> str:
    return str(Path(data_home).expanduser())


def load(task: str, data_home: str, download: bool
         ) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], dict[str, tuple[str, ...]], set[str]]:
    """(X, y, columns, component_columns, onehot): component_columns maps each native component
    to its columns (one column each, except the covtype wilderness and soil groups); onehot names
    the one-hot components."""
    from sklearn.datasets import fetch_california_housing, fetch_covtype
    home = _home(data_home)
    try:
        if task == "T3":
            bunch = fetch_covtype(data_home=home, download_if_missing=download)
        elif task == "T4":
            bunch = fetch_california_housing(data_home=home, download_if_missing=download)
        else:
            raise ValueError(f"task {task!r} is not a real-data task")
    except OSError as err:
        if not download:
            raise DataUnavailable(
                f"{task}: the dataset is not in {home} and download is false; set download: "
                f"true or put a copy under data_home (open point O-4): {err}") from err
        raise DataUnavailable(f"{task}: fetching into {home} failed: {err}") from err
    X = np.asarray(bunch.data, dtype=np.float64)
    y = np.asarray(bunch.target)
    names = getattr(bunch, "feature_names", None)
    if names is None or len(names) != X.shape[1]:
        names = [f"x{j:02d}" for j in range(X.shape[1])]
    names = tuple(str(n) for n in names)
    if task == "T4":
        return X, y.astype(np.float64), names, {n: (n,) for n in names}, set()
    if X.shape[1] != 54:
        raise DataUnavailable(f"T3: expected 54 covtype columns, found {X.shape[1]}")
    comp = {n: (n,) for n in names[:COVTYPE_NUMERIC]}
    comp["wilderness"] = names[COVTYPE_WILDERNESS]
    comp["soil"] = names[COVTYPE_SOIL]
    return X, y.astype(np.int64), names, comp, {"wilderness", "soil"}


def numeric_components(task: str, component_columns: dict[str, tuple[str, ...]],
                       onehot: set[str]) -> list[str]:
    """Native single-column numeric components: the candidates for nulls and copy sources."""
    return [c for c, cols in component_columns.items() if c not in onehot and len(cols) == 1]
