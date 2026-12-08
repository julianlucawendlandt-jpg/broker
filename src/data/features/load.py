"""Layer 2: feature specs read from definitions.

- `EmbeddedFeatureSpec`: the features and catalog written into a `spec_version: 1` stored
  adapter, served as the feature spec "<adapter>.embedded" (separation spec 4.3). It delegates
  to the SpecAdapter, passing the loader params as the adapter's params.
- `StoredFeatureSpec`: a feature spec published on its own (`featurespec.yaml`, separation
  spec 8.2), under FEATURESPEC_HOME (`repository()`), its Starlark hooks run through the hook
  caller `use_store` set (the service: in workers).
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any

from ..adapters import base as adapters
from ..adapters.load.adapter import FeatureEngine, HookCaller, _plain, local_hooks
from ..adapters.load.repository import AdapterRepository, StoredRef
from ..adapters.utils import spec as s
from ..adapters.utils.definition import StoredDefinition, read_definition
from ..adapters.utils.errors import SpecError
from ..contracts import FeatureSet, HypothesisDef, UnitRecord, UnknownFeatureSpec
from .base import EMBEDDED

DEFAULT_HOME = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))), "featurespec_store")


class EmbeddedFeatureSpec:
    """The feature spec embedded in a v1 stored adapter."""
    kind = "embedded"

    def __init__(self, adapter: Any):
        self.source = adapter
        self.name = adapter.name + EMBEDDED
        self.version = str(adapter.version)
        self.adapter = adapter.name
        self.definition_hash = getattr(adapter, "definition_hash", None)
        self.unit_contract = adapters.unit_contract(adapter)
        self.param_defaults: Mapping[str, Any] = {}
        self.analysis_defaults: Mapping[str, Any] = {
            k: v for k, v in dict(getattr(adapter, "all_analysis_defaults",
                                          adapter.analysis_defaults)).items()
            if k not in adapters.ADAPTER_DEFAULT_KEYS}

    def check_params(self, params: Mapping[str, Any]) -> list[str]:
        return []

    def features(self, raw: Any, records: Sequence[UnitRecord],
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        return self.source.features(raw, records, loader_params)

    def catalog(self, loader_params: Mapping[str, Any], params: Mapping[str, Any],
                available: Any) -> list[HypothesisDef]:
        return self.source.catalog(loader_params, available)

    # The SpecAdapter's views of its learned features (discovery spec BA-4, CF-08).

    def feature_values(self, records: Sequence[UnitRecord], params: Mapping[str, Any],
                       name: str) -> list | None:
        return self.source.feature_values(records, params, name)

    def learned_dropped(self, unit_ids: Sequence[str], missing: Mapping[str, Any]) -> dict:
        return self.source.learned_dropped(unit_ids, missing)

    def discovery_overlap(self, unit_ids: Sequence[str]) -> dict | None:
        return self.source.discovery_overlap(unit_ids)


class StoredFeatureSpec(FeatureEngine):
    """A feature spec from a `featurespec.yaml` definition. Hooks receive the unit as an
    adapter's hooks do and the params {**loader params, **feature params}."""
    kind = "stored"

    def __init__(self, definition: StoredDefinition, spec: s.FeatureSpecDecl,
                 hooks: HookCaller | None = None):
        self.definition, self.spec = definition, spec
        self.name, self.version = spec.name, spec.version
        self.adapter = spec.adapter.name
        self.unit_contract = spec.adapter.unit_contract
        self.definition_hash = definition.definition_hash
        self.description = spec.description
        self.param_defaults = {name: d.python_default for name, d in spec.param_decls.items()}
        self.analysis_defaults = _plain(spec.analysis_defaults or {})
        self.roles = {f.name: frozenset(f.roles) for f in spec.features if f.roles}
        self._hooks = hooks or _store["hooks"] or local_hooks

    @classmethod
    def from_definition(cls, definition: StoredDefinition, *, adapter: Any = None,
                        hooks: HookCaller | None = None) -> StoredFeatureSpec:
        """The feature spec of a definition: V-01 to V-05 (V-04 against `adapter`'s spec or
        loader params when given, else structure only). The logic loads at the first hook."""
        if not definition.is_featurespec:
            raise SpecError([f"{definition.root}: not a feature spec (no featurespec.yaml)"])
        decl = s.parse_featurespec(s.load_yaml(definition.spec_text), _declarations(adapter),
                                   references=adapter is not None)
        missing = [f"logic[{k}]: logic/{n} does not exist"
                   for k, n in enumerate(decl.logic_files) if n not in definition.logic]
        if missing:
            raise SpecError(missing)
        return cls(definition, decl, hooks)

    def check_params(self, params: Mapping[str, Any]) -> list[str]:
        return [f"param {name}: {p}" for name, decl in self.spec.param_decls.items()
                for p in s.param_value_problems(decl, params[name])]

    def features(self, raw: Any, records: Sequence[UnitRecord],  # type: ignore[override]
                 loader_params: Mapping[str, Any], params: Mapping[str, Any]) -> FeatureSet:
        fs = super().features(raw, records, {**loader_params, **params})
        return FeatureSet(covariates=fs.covariates, hypotheses=fs.hypotheses,
                          strata=fs.strata, roles={n: r for n, r in self.roles.items()
                                                   if n in fs.covariates or n in fs.hypotheses})

    def catalog(self, loader_params: Mapping[str, Any],  # type: ignore[override]
                params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        return super().catalog({**loader_params, **params}, available)

    def feature_values(self, records: Sequence[UnitRecord], params: Mapping[str, Any],
                       name: str) -> list | None:
        """One feature's checked values per record (`params`: loader and feature params)."""
        return super().feature_values(records, params, name)


def _declarations(adapter: Any) -> Any:
    """What V-04 of a feature spec resolves against: a stored adapter's AdapterSpec, a built-in
    adapter's loader params, or None."""
    if adapter is None:
        return None
    spec = getattr(adapter, "spec", None)
    return spec if isinstance(spec, s.AdapterSpec) else dict(adapter.param_defaults)


# --- The repository --------------------------------------------------------------------------------

class FeatureSpecRepository(AdapterRepository):
    """The published feature specs under `home` (`<home>/<name>/<version>/`, read-only), as
    AdapterRepository serves adapters; unknown ones raise UnknownFeatureSpec."""

    def ref(self, name: str, version: str | None = None) -> StoredRef:
        found = self.versions(name)
        if version is not None:
            found = [r for r in found if r.version == version]
        if not found:
            what = name if version is None else f"{name} {version}"
            known = ([f"{name} {r.version}" for r in self.versions(name)]
                     if version is not None and self.versions(name) else self.names())
            raise UnknownFeatureSpec(what, known)
        return found[-1]

    def open(self, name: str, version: str) -> StoredDefinition:
        definition = super().open(name, version)
        if not definition.is_featurespec:
            raise SpecError([f"{name} {version}: not a feature spec"])
        return definition


_store: dict[str, Any] = {"home": None, "hooks": None}


def use_store(home: str | None, hooks: Any = None) -> None:
    """Serve stored feature specs from `home` (None: FEATURESPEC_HOME, else featurespec_store/
    at the repository root), running their hooks through `hooks` (None: in this process)."""
    _store.update(home=home, hooks=hooks)


def home() -> str:
    return _store["home"] or os.environ.get("FEATURESPEC_HOME") or DEFAULT_HOME


def repository() -> FeatureSpecRepository:
    """The repository of the stored feature specs."""
    return FeatureSpecRepository(home())


def open_spec(name: str, version: str | None = None) -> StoredFeatureSpec:
    """The published feature spec (name, version) (None: the latest)."""
    repo = repository()
    ref = repo.ref(name, version)
    return StoredFeatureSpec.from_definition(repo.open(ref.name, ref.version))


def read_draft(root: str, adapter: Any = None) -> StoredFeatureSpec:
    """The feature spec of a draft directory (layout and fast checks; SpecError otherwise)."""
    return StoredFeatureSpec.from_definition(read_definition(root), adapter=adapter)
