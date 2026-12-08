"""Layer 2: the Adapter protocol and the adapter registry.

An adapter is the only place that knows how an assay's files are read (separation spec 4.2).
`assemble.load` calls read, units and count_tables; `materialize.build` calls mechanistic. The
features, strata and catalog belong to feature specs (`data.features`).

The registry serves the built-in Python adapters (`register`) and the stored adapters published
under ADAPTER_HOME (`load`, as SpecAdapters); a built-in name always wins.
"""
from __future__ import annotations

import contextlib
import contextvars
import os
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from ..contracts import LongCounts, Manifest, UnitRecord, UnknownAdapter
from .utils.errors import DefinitionModified

# The analysis settings an adapter may default (separation spec 7.2): facts about the assay and
# its dependence structure. Every other settable key belongs to the feature spec.
ADAPTER_DEFAULT_KEYS = frozenset({"evidence", "null", "n_folds", "bin_widths", "min_total",
                                  "depth_fractions", "design_space", "prices"})


@runtime_checkable
class Adapter(Protocol):
    name: str
    version: str
    param_defaults: Mapping[str, Any]
    analysis_defaults: Mapping[str, Any]

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> Any:
        """The assay's raw inputs (everything but the counts)."""

    def units(self, raw: Any, params: Mapping[str, Any]) -> tuple[list[UnitRecord], list]:
        """(records sorted by id, drops). The records' `meta` never holds an outcome
        (invariant I-2)."""

    def count_tables(self, manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
        """(replicate, channel, LongCounts), one per declared file."""

    def mechanistic(self, raw: Any, records: Sequence[UnitRecord]) -> Mapping[str, Any]:
        """`ReplicatedCounts.mechanistic` (empty unless the adapter declares a model)."""


def unit_contract(adapter: Adapter) -> str:
    """What a feature spec or learned set must match to be used with this adapter's datasets
    (separation spec 4.4): "builtin:<name>:<version>", or for a stored adapter "stored:" + the
    hash of its inputs, units, channels, drop reasons, param declarations and drop-rule logic."""
    if getattr(adapter, "kind", None) == "stored":
        from .utils.discovered import data_contract_hash
        return "stored:" + data_contract_hash(adapter.spec, adapter.definition.logic)
    return f"builtin:{adapter.name}:{adapter.version}"

# --- The registry: built-in adapters, then stored ones (docs/ADAPTER_BUILDER_SPEC_CHANGES.md) ---

DEFAULT_HOME = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))), "adapter_store")
_REGISTRY: dict[str, Adapter] = {}
_store: dict[str, Any] = {"home": None, "hooks": None}
_override: contextvars.ContextVar[Adapter | None] = contextvars.ContextVar("override",
                                                                           default=None)


def register(adapter: Adapter) -> Adapter:
    """Add a built-in adapter; ValueError if its name is taken or it sets an analysis default
    that belongs to feature specs (separation spec 7.2)."""
    foreign = sorted(set(adapter.analysis_defaults) - ADAPTER_DEFAULT_KEYS)
    if foreign:
        raise ValueError(f"adapter {adapter.name}: analysis defaults {foreign} belong to "
                         "feature specs")
    if adapter.name in _REGISTRY:
        raise ValueError(f"an adapter named {adapter.name!r} is already registered")
    _REGISTRY[adapter.name] = adapter
    return adapter


def use_store(home: str | None, hooks: Any = None) -> None:
    """Serve stored adapters from `home` (None: the ADAPTER_HOME environment variable, else
    `adapter_store/` at the repository root), running their Starlark hooks through `hooks`
    (a load.adapter.HookCaller; None: in the calling process)."""
    _store.update(home=home, hooks=hooks)


def repository() -> Any:
    """The AdapterRepository of the stored adapters."""
    from .load.repository import AdapterRepository
    return AdapterRepository(_store["home"] or os.environ.get("ADAPTER_HOME") or DEFAULT_HOME)


@contextlib.contextmanager
def override(adapter: Adapter) -> Iterator[Adapter]:
    """Within the block, `get(adapter.name)` returns `adapter` (a draft under validation) in
    this context, ahead of the built-in and stored adapters."""
    token = _override.set(adapter)
    try:
        yield adapter
    finally:
        _override.reset(token)


def builtins() -> list[str]:
    """The built-in adapter names, sorted."""
    return sorted(_REGISTRY)


def get(name: str, version: str | None = None) -> Adapter:
    """The adapter `name`: the override, else the built-in adapter (`version` None or its
    version), else the stored one (`version`, or the latest). UnknownAdapter naming the built-in
    and stored adapters; DefinitionModified or SpecError for a damaged stored definition."""
    found = _override.get()
    if found is not None and found.name == name and version in (None, str(found.version)):
        return found
    if name in _REGISTRY:
        adapter = _REGISTRY[name]
        if version not in (None, str(adapter.version)):
            raise UnknownAdapter(f"{name} {version}", [f"{name} {adapter.version}"])
        return adapter
    repo = repository()
    if name not in repo.names():
        raise UnknownAdapter(name, known())
    from .load.adapter import SpecAdapter
    ref = repo.ref(name, version)
    adapter = SpecAdapter.from_definition(repo.open(ref.name, ref.version),
                                          reserved=builtins(), hooks=_store["hooks"])
    if (adapter.name, adapter.version) != (ref.name, ref.version):
        problem = (f"adapter {ref.name} {ref.version}: adapter.yaml declares {adapter.name} "
                   f"{adapter.version}")
        raise DefinitionModified([problem])
    return adapter


def for_manifest(manifest: Manifest) -> Adapter:
    """The adapter a manifest names, at the version it resolved to (`manifest.load`)."""
    return get(manifest.adapter, manifest.adapter_version)


def known() -> list[str]:
    """The built-in and stored adapter names (and an override's), sorted."""
    found = _override.get()
    extra = [found.name] if found is not None else []
    return sorted({*_REGISTRY, *repository().names(), *extra})
