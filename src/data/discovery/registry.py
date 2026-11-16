"""The discovery modules by name (discovery spec 2.1) and their certification (section 11.4).

`DISCOVERY_MODULES` holds the production modules: those that passed the acceptance gate of the
discovery modules spec (section 8). `PENDING_MODULES` are built and unit-tested but await that
gate; like the test doubles they are offered only with `testing=True` (the service's
`--discovery-test-modules`), so the calibration harness and the end-to-end test can run them.
Moving a module from PENDING_MODULES to DISCOVERY_MODULES registers it. A module's
`certified_schemes` come from `certification.json` for its exact version, so a version bump
drops certification until the harness runs again.
"""
from __future__ import annotations

import dataclasses
import json
import os
from typing import Any

from ..adapters.utils.discovery import DiscoveryModule, DiscoveryModuleInfo
from ..contracts import DataError
from . import testing as doubles
from .gapped_pair import GappedPairModule
from .kmer_assoc import KmerAssocModule

CERTIFICATION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certification.json")
DISCOVERY_MODULES: dict[str, DiscoveryModule] = {}
PENDING_MODULES = (KmerAssocModule, GappedPairModule)
# Schemes a certification record never offers: adaptive and blind are offered by rule (blind for
# a module that never sees profiles), insample is for the calibration harness only.
RULE_SCHEMES = frozenset({"adaptive", "blind", "insample"})


class DiscoveryModuleUnknown(DataError):
    def __init__(self, name: str, known: list[str]):
        self.name, self.known = name, list(known)
        super().__init__(f"no discovery module {name!r}; modules: {', '.join(known) or 'none'}")

    def __reduce__(self) -> tuple:
        return type(self), (self.name, self.known)


def certification(path: str = CERTIFICATION) -> dict[str, Any]:
    """{module: {version: {scheme: {passed, data, commit, date}}}}, data {null data: {passed,
    p_hat, ci, n_runs}} (passed: on each null data); {} without a file."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def certified(info: DiscoveryModuleInfo, record: dict[str, Any] | None = None
              ) -> DiscoveryModuleInfo:
    """The info with `certified_schemes`: the schemes beyond RULE_SCHEMES that passed for its
    name and version."""
    found = (certification() if record is None else record).get(info.name, {}).get(
        info.version, {})
    return dataclasses.replace(info, certified_schemes=frozenset(
        scheme for scheme, result in found.items()
        if result.get("passed") is True and scheme not in RULE_SCHEMES))


def _testing_modules() -> list[DiscoveryModule]:
    return [doubles.FixedDiscoveryModule([doubles.FIXED_SET]),
            doubles.RandomKmerDiscoveryModule(), doubles.PlantedOracleDiscoveryModule(),
            *(module() for module in PENDING_MODULES)]


def modules(*, testing: bool = False) -> dict[str, DiscoveryModule]:
    """Every offered module by name, each with its certified schemes."""
    found = list(DISCOVERY_MODULES.values()) + (_testing_modules() if testing else [])
    record = certification()
    for module in found:
        module.info = certified(module.info, record)
    return {m.info.name: m for m in found}


def get_discovery_module(name: str, *, testing: bool = False) -> DiscoveryModule:
    """The module offered under `name`; DiscoveryModuleUnknown otherwise."""
    found = modules(testing=testing)
    if name not in found:
        raise DiscoveryModuleUnknown(name, sorted(found))
    return found[name]
