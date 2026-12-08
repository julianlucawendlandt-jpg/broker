"""Layer 2: the FeatureSpec protocol and the feature-spec registry (separation spec 4.2).

A feature spec turns a LoadedDataset's units into features and strata and offers a catalog of
hypotheses. It never sees counts: `features` gets the raw inputs, the unit records and the
params, never the count arrays (invariant I-3).

The registry serves, in this order:

- the built-in presets (`register`), one default per built-in adapter;
- `<adapter>.embedded`, the features embedded in a `spec_version: 1` stored adapter
  (`data.features.load.EmbeddedFeatureSpec`);
- the stored feature specs published under FEATURESPEC_HOME (`data.features.load`).
"""
from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from ..adapters import base as adapters
from ..contracts import (
    VERSION,
    DataError,
    FeatureSet,
    HypothesisDef,
    UnitRecord,
    UnknownFeatureSpec,
)

EMBEDDED = ".embedded"


@runtime_checkable
class FeatureSpec(Protocol):
    name: str                         # "<adapter>.default" for presets
    version: str                      # X.Y.Z
    adapter: str                      # the adapter name it applies to
    param_defaults: Mapping[str, Any]
    analysis_defaults: Mapping[str, Any]

    def features(self, raw: Any, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any],
                 params: Mapping[str, Any]) -> FeatureSet: ...

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]: ...


def check_params(spec: Any, params: Mapping[str, Any]) -> list[str]:
    """The spec's own problems with resolved feature params (none if it has no check)."""
    check = getattr(spec, "check_params", None)
    return list(check(params)) if check is not None else []


def kind(spec: Any) -> str:
    """builtin, embedded or stored."""
    return getattr(spec, "kind", "builtin")


def definition_hash(spec: Any) -> str | None:
    return getattr(spec, "definition_hash", None)


def _semver(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


# --- The registry ---------------------------------------------------------------------------------

_REGISTRY: dict[str, dict[str, Any]] = {}      # name -> {version: spec}
_DEFAULTS: dict[str, Any] = {}                 # built-in adapter name -> its preset
_override: contextvars.ContextVar[Any] = contextvars.ContextVar("feature_override", default=None)
# adapter name -> the feature spec `default_for` returns in this context (validation)
_default_override: contextvars.ContextVar[Mapping[str, Any]] = contextvars.ContextVar(
    "default_feature_override", default=MappingProxyType({}))


def defaults_problems(defaults: Mapping[str, Any]) -> list[str]:
    """The analysis defaults a feature spec may not set (7.2): the adapter's keys and
    `hypotheses`."""
    return [f"analysis default {k!r} belongs to the adapter" if k != "hypotheses" else
            "analysis default 'hypotheses' cannot be set by a feature spec"
            for k in sorted(defaults) if k in adapters.ADAPTER_DEFAULT_KEYS or k == "hypotheses"]


def register(spec: Any, default: bool = False) -> Any:
    """Add a built-in feature spec (`default`: the default of its adapter); ValueError if
    (name, version) is taken or the version is not X.Y.Z."""
    if not VERSION.match(str(spec.version)):
        raise ValueError(f"feature spec {spec.name}: version {spec.version!r} is not X.Y.Z")
    problems = defaults_problems(spec.analysis_defaults)
    if problems:
        raise ValueError(f"feature spec {spec.name}: {'; '.join(problems)}")
    versions = _REGISTRY.setdefault(spec.name, {})
    if str(spec.version) in versions:
        raise ValueError(f"a feature spec {spec.name} {spec.version} is already registered")
    versions[str(spec.version)] = spec
    if default:
        _DEFAULTS[spec.adapter] = spec
    return spec


def _presets() -> None:
    from . import presets  # noqa: F401  (registers the built-in presets)


@contextlib.contextmanager
def override(spec: Any) -> Iterator[Any]:
    """Within the block, `get(spec.name)` returns `spec` (a draft under validation)."""
    token = _override.set(spec)
    try:
        yield spec
    finally:
        _override.reset(token)


@contextlib.contextmanager
def default_override(adapter: str, spec: Any) -> Iterator[Any]:
    """Within the block, `default_for` an adapter named `adapter` returns `spec`, and `get`
    serves it by its name: a feature spec draft validated on its adapter's fixture, or the
    LoaderOnlySpec of a spec_version 2 adapter draft."""
    token = _default_override.set({**_default_override.get(), adapter: spec})
    try:
        yield spec
    finally:
        _default_override.reset(token)


class LoaderOnlySpec:
    """The feature spec a spec_version 2 adapter is validated with: the position as its one
    covariate, no catalog and no analysis defaults (the adapter declares no features)."""
    kind = "builtin"
    version = "1.0.0"
    param_defaults: Mapping[str, Any] = {}
    analysis_defaults: Mapping[str, Any] = {}
    definition_hash = None

    def __init__(self, adapter: Any):
        self.adapter = adapter.name
        self.name = f"{adapter.name}.loader_check"

    def features(self, raw: Any, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        import numpy as np

        from .. import featurekit as fk
        lengths = [int(r.length) for r in records]
        position = fk.categorical([np.arange(n) for n in lengths], max(lengths, default=1),
                                  [r.id for r in records])
        return FeatureSet(covariates={"position": position}, hypotheses={}, strata={})

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]:
        return []


def builtins() -> list[str]:
    """The built-in feature spec names, sorted."""
    _presets()
    return sorted(_REGISTRY)


def _stored_repository() -> Any:
    from .load import repository
    return repository()


def get(name: str, version: str | None = None) -> Any:
    """The feature spec `name` at `version` (None: the latest): the override, a built-in one,
    an embedded one ("<adapter>.embedded"), else a stored one. UnknownFeatureSpec otherwise."""
    _presets()
    found = _override.get()
    if found is not None and found.name == name and version in (None, str(found.version)):
        return found
    for found in _default_override.get().values():
        if found.name == name and version in (None, str(found.version)):
            return found
    if name in _REGISTRY:
        versions = _REGISTRY[name]
        if version is None:
            return versions[max(versions, key=_semver)]
        if version in versions:
            return versions[version]
        raise UnknownFeatureSpec(f"{name} {version}", [f"{name} {v}" for v in sorted(versions)])
    if name.endswith(EMBEDDED):
        from ..adapters import base as adapters
        from ..contracts import UnknownAdapter
        try:
            adapter = adapters.get(name[:-len(EMBEDDED)], version)
        except UnknownAdapter:
            raise UnknownFeatureSpec(name, known()) from None
        spec = embedded_of(adapter)
        if spec is None:
            raise UnknownFeatureSpec(name, known())
        return spec
    repo = _stored_repository()
    if name in repo.names():
        from .load import open_spec
        return open_spec(name, version)
    raise UnknownFeatureSpec(name if version is None else f"{name} {version}", known())


def embedded_of(adapter: Any) -> Any | None:
    """The EmbeddedFeatureSpec of a `spec_version: 1` stored adapter; None for any other."""
    if getattr(adapter, "kind", None) != "stored":
        return None
    if getattr(getattr(adapter, "spec", None), "spec_version", 1) != 1:
        return None
    from .load import EmbeddedFeatureSpec
    return EmbeddedFeatureSpec(adapter)


def default_for(adapter: Any) -> Any:
    """The default feature spec of an adapter: the one `default_override` set, the preset of a
    built-in one, the embedded spec of a v1 stored one, the `default_features` of a v2 stored
    one. DataError if it has none."""
    _presets()
    overridden = _default_override.get().get(adapter.name)
    if overridden is not None:
        return overridden
    if getattr(adapter, "kind", None) == "stored":
        embedded = embedded_of(adapter)
        if embedded is not None:
            return embedded
        ref = getattr(adapter.spec, "default_features", None)
        if ref is None:
            raise DataError(f"adapter {adapter.name} has no default feature spec; choose one")
        return get(ref.name, ref.version)
    if adapter.name not in _DEFAULTS:
        raise DataError(f"adapter {adapter.name} has no default feature spec; choose one")
    return _DEFAULTS[adapter.name]


def known() -> list[str]:
    """Every built-in and stored feature spec name, sorted."""
    _presets()
    names = set(_REGISTRY)
    with contextlib.suppress(Exception):
        names |= set(_stored_repository().names())
    found = _override.get()
    if found is not None:
        names.add(found.name)
    return sorted(names)
