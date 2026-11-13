"""Layer 2: the Adapter protocol and the adapter registry.

An adapter is the only place that knows an assay. `assemble.build` calls its six stages in this
order and nothing else of it: read, units, count_tables, features, catalog, mechanistic.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from ..contracts import FeatureSet, HypothesisDef, LongCounts, Manifest, UnitRecord, UnknownAdapter


@runtime_checkable
class Adapter(Protocol):
    name: str
    version: str
    param_defaults: Mapping[str, Any]
    analysis_defaults: Mapping[str, Any]

    def read(self, manifest: Manifest, params: Mapping[str, Any]) -> Any:
        """The assay's raw inputs (everything but the counts)."""

    def units(self, raw: Any, params: Mapping[str, Any]) -> tuple[list[UnitRecord], list]:
        """(records sorted by id, drops)."""

    def count_tables(self, manifest: Manifest) -> list[tuple[str, str, LongCounts]]:
        """(replicate, channel, LongCounts), one per declared file."""

    def features(self, raw: Any, records: Sequence[UnitRecord],
                 params: Mapping[str, Any]) -> FeatureSet:
        """Covariates, hypotheses and strata for exactly these records (never from counts)."""

    def catalog(self, params: Mapping[str, Any], available: Any) -> list[HypothesisDef]:
        """The hypotheses whose components, extra baseline and stratum are all available.
        `available` is any container supporting `in` (a set of names; the service passes one
        that contains every name, to list everything the adapter can offer)."""

    def mechanistic(self, raw: Any, records: Sequence[UnitRecord]) -> Mapping[str, Any]:
        """`ReplicatedCounts.mechanistic` (empty unless the adapter declares a model)."""


_REGISTRY: dict[str, Adapter] = {}


def register(adapter: Adapter) -> Adapter:
    """Add an adapter; ValueError if its name is taken."""
    if adapter.name in _REGISTRY:
        raise ValueError(f"an adapter named {adapter.name!r} is already registered")
    _REGISTRY[adapter.name] = adapter
    return adapter


def get(name: str) -> Adapter:
    """The adapter registered as `name`; UnknownAdapter listing the known names."""
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownAdapter(name, known()) from None


def known() -> list[str]:
    """The registered adapter names, sorted."""
    return sorted(_REGISTRY)
