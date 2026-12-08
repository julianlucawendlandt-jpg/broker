"""The boundaries between the core, the data module and the service, and their layering.

Added (docs/DATA_SPEC_CHANGES.md, DS-01): the core never imports the data module; each data
module imports only from layers below it, and from the core only `core.types` and `core.rng`
(plus `core.planner` in the pipeline, and `core.__version__` in export).

API spec CT-03 (docs/API_SPEC_CHANGES.md): the core and the data module import neither the
service nor its web libraries; each service module imports only from layers below it, and from
the core and the data module only public names.

Adapter builder spec section 2 (docs/ADAPTER_BUILDER_SPEC_CHANGES.md): `adapters.utils` imports
neither `load` nor `build`, `load` never imports `build`, nothing under `data.adapters` starts a
process, and nothing outside `data.adapters.utils` imports `starlark`.

Experiment planning v1 (DP-09): `data.plans` imports only `core.types` from the core, and
`data.plan` is the only data module that imports `core.prospective` (CORE_EXTRA); no data
module imports `core.scenario`.

Persistent storage spec A1 (docs/STORAGE.md): `core`, `evalcore` and `data` never import
`storage`, `sources` or `service`; `storage` imports the standard library, SQLAlchemy, Alembic
and psycopg only; `sources` imports the standard library, httpx and `data.steps` only; neither
imports the other or the service."""
from __future__ import annotations

import ast
import os
import sys

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

LAYER = {"contracts": 0, "manifest": 1, "counts": 1, "featurekit": 1, "qc": 1,
         "adapters.base": 2, "adapters.ribo": 2, "adapters.mpra": 2, "adapters.workflow": 2,
         "adapters": 2, "steps": 1,
         **{f"adapters.utils{m}": 2 for m in ("", ".errors", ".tables", ".spec", ".definition",
                                              ".builtins", ".starlark_rt", ".unitset", ".learned",
                                              ".discovery")},
         **{f"adapters.load{m}": 2 for m in ("", ".adapter", ".repository")},
         **{f"discovery{m}": 2 for m in ("", ".registry", ".testing", ".objectives",
                                         ".patterns", ".kmer_assoc", ".gapped_pair")},
         # Separation spec 2.3: feature specs and learned sets sit beside the adapters.
         **{f"features{m}": 2 for m in ("", ".base", ".load", ".presets", ".presets.ribo",
                                        ".presets.mpra", ".presets.workflow")},
         "learned": 2,
         "assemble": 3, "materialize": 3, "explore": 3, "conformance": 3, "specs": 4,
         "plans": 4, "features.build": 4, "discovery_runs": 4,
         **{f"adapters.build{m}": 4 for m in ("", ".drafts", ".validate", ".preview", ".publish")},
         "adapters.convert_v2": 4,
         "export": 5, "store": 6, "pipeline": 6, "plan": 6, "stepdiscovery": 4}
CORE_ALLOWED = {"core.types", "core.rng"}
CORE_EXTRA = {"pipeline": {"core.planner"}, "export": {"core"},
              "plan": {"core", "core.prospective"}}
# manifest.load reads the adapter registry inside the function (DS-02), never at import time.
LAZY_UPWARD = {("manifest", "adapters")}

SERVICE_LAYER = {"models": 0, "config": 0, "errors": 0, "convert": 1, "registry": 1,
                 "secrets": 1, "runner": 2, "jobs": 2, "snapshots": 2, "pulls": 2, "janitor": 2,
                 "runtime": 3, "app": 3, "openapi": 4, "tools": 4, "__main__": 4}
WEB = ("service", "fastapi", "pydantic", "starlette", "uvicorn", "multipart", "httpx")
PACKAGES = ("core", "evalcore", "data", "storage", "sources", "service")
# Persistent storage spec section 3: what each acquisition package may import besides the
# standard library and itself.
ACQUISITION_ALLOWED = {"storage": ("sqlalchemy", "alembic", "psycopg"),
                       "sources": ("httpx", "data.steps")}


def _imports(path: str, package: str) -> list[tuple[str, bool]]:
    """(absolute module name, at module level) of every import in a file."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    top = {id(n) for n in tree.body}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(a.name, id(node) in top) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[:len(base) - node.level + 1]
                mod = ".".join(base + ([node.module] if node.module else []))
                names = [mod] if node.module else [f"{mod}.{a.name}" for a in node.names]
            elif node.module in PACKAGES:                  # from core import planner
                names = [f"{node.module}.{a.name}" for a in node.names]
            else:
                names = [node.module or ""]
            out += [(n, id(node) in top) for n in names]
    return out


def _modules(pkg: str):
    root = os.path.join(SRC, pkg)
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, f), SRC)[:-3].replace(os.sep, ".")
                package = rel.rsplit(".", 1)[0] if not f == "__init__.py" else rel[:-9]
                yield os.path.join(dirpath, f), rel, package


def test_core_never_imports_the_data_module():
    bad = [(rel, name) for path, rel, package in _modules("core")
           for name, _ in _imports(path, package)
           if name == "data" or name.startswith("data.")]
    assert bad == []


def test_evalcore_imports_only_core_kernels():
    """The evaluation core (docs/EVAL_CORE.md) imports neither the data module nor the service,
    and from the recoverability core only its types, rng and numerics."""
    allowed = {"core.types", "core.rng", "core.numerics"}
    bad = [(rel, name) for path, rel, package in _modules("evalcore")
           for name, _ in _imports(path, package)
           if name.split(".")[0] in ("data", "service", *WEB)
           or (name.split(".")[0] == "core" and name not in allowed)]
    assert bad == []


def test_data_layers_import_downward():
    bad = []
    for path, rel, package in _modules("data"):
        short = rel.removeprefix("data.").removesuffix(".__init__")
        if short not in LAYER:
            continue                 # data/__init__.py and the legacy files
        for name, top in _imports(path, package):
            if name.startswith("core"):
                allowed = CORE_ALLOWED | CORE_EXTRA.get(short, set())
                if name not in allowed:
                    bad.append((short, name))
            elif name.startswith("data."):
                target = name.removeprefix("data.")
                while target not in LAYER and "." in target:
                    target = target.rsplit(".", 1)[0]
                if target not in LAYER:
                    continue        # data.__version__
                if LAYER[target] > LAYER[short] and not (
                        (short, target.split(".")[0]) in LAZY_UPWARD and not top):
                    bad.append((short, name))
    assert bad == []


def test_dp09_planning_import_rules():
    core_imports = {rel: {n for n, _ in _imports(path, package) if n.split(".")[0] == "core"}
                    for path, rel, package in _modules("data")}
    assert core_imports["data.plans"] == {"core.types"}
    assert [rel for rel, names in core_imports.items() if "core.prospective" in names] == [
        "data.plan"]
    assert [rel for rel, names in core_imports.items() if "core.scenario" in names] == []


def test_adapter_subpackages_follow_the_import_rules():
    """utils imports neither load nor build; load never imports build; nothing under
    data.adapters starts a process; only data.adapters.utils imports starlark."""
    forbidden = {"data.adapters.utils": ("data.adapters.load", "data.adapters.build"),
                 "data.adapters.load": ("data.adapters.build",)}
    processes = ("multiprocessing", "subprocess", "concurrent")
    bad = []
    for pkg in ("core", "data", "service"):
        for path, rel, package in _modules(pkg):
            for name, _ in _imports(path, package):
                root = name.split(".")[0]
                if root == "starlark" and not rel.startswith("data.adapters.utils."):
                    bad.append((rel, name))
                if root in processes and rel.startswith("data.adapters."):
                    bad.append((rel, name))
                bad += [(rel, name) for sub, banned in forbidden.items()
                        if rel.startswith(sub + ".") and name.startswith(banned)]
    assert bad == []


def test_bd01_discovery_import_rules():
    """Discovery spec 2.2: data.adapters never imports data.discovery; data.discovery imports
    only data.adapters.utils (and data.contracts) of the data module, and nothing of the core."""
    bad = []
    for path, rel, package in _modules("data"):
        for name, _ in _imports(path, package):
            if rel.startswith("data.adapters.") and name.startswith("data.discovery"):
                bad.append((rel, name))
            allowed = ("data.adapters.utils", "data.contracts", "data.discovery")
            if rel.startswith("data.discovery.") and (
                    name.split(".")[0] == "core"
                    or (name.startswith("data.") and not name.startswith(allowed))):
                bad.append((rel, name))
    assert bad == []


def test_bd04_learned_data_is_never_code():
    """Discovery spec I-3: the artifact and contract modules never evaluate, unpickle or import
    anything dynamically."""
    banned = {"eval", "exec", "compile", "__import__"}
    for name in ("learned", "discovery", "unitset"):
        path = os.path.join(SRC, "data", "adapters", "utils", f"{name}.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        calls = {n.func.id for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert not calls & banned, name
        imported = {name for name, _ in _imports(path, "data.adapters.utils")}
        assert not {m for m in imported if m.split(".")[0] in ("pickle", "importlib", "marshal")}


def test_bd05_objectives_import_numpy_and_adapter_utils_only():
    """Discovery modules spec IA-6: the discovery loss imports numpy and data.adapters.utils
    only (besides the standard library)."""
    path = os.path.join(SRC, "data", "discovery", "objectives.py")
    found = {name for name, _ in _imports(path, "data.discovery")}
    allowed = ("numpy", "data.adapters.utils")
    assert [n for n in found if n.split(".")[0] not in sys.stdlib_module_names
            and not n.startswith(allowed)] == []


def test_ct03_core_and_data_never_import_the_service_or_web_libraries():
    bad = [(rel, name) for pkg in ("core", "data") for path, rel, package in _modules(pkg)
           for name, _ in _imports(path, package)
           if name.split(".")[0] in WEB]
    assert bad == []


def test_service_layers_import_downward():
    bad = []
    for path, rel, package in _modules("service"):
        short = rel.removeprefix("service.")
        if short == "__init__":
            continue
        for name, _ in _imports(path, package):
            if not name.startswith("service."):
                continue
            target = name.removeprefix("service.").split(".")[0]
            if target in SERVICE_LAYER and SERVICE_LAYER[target] > SERVICE_LAYER[short]:
                bad.append((short, name))
    assert sorted(SERVICE_LAYER) == sorted(
        rel.removeprefix("service.") for _, rel, _ in _modules("service")
        if rel != "service.__init__")
    assert bad == []


def test_service_uses_only_public_core_and_data_names():
    """No `_name` is imported from, or read as an attribute of, a core or data module."""
    bad = []
    for path, rel, _ in _modules("service"):
        tree = ast.parse(open(path, encoding="utf-8").read())
        bound = set()           # local names of imported core and data modules
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
                    "core", "data"):
                bad += [(rel, f"{node.module}.{a.name}") for a in node.names
                        if a.name.startswith("_") and a.name != "__version__"]
                bound |= {a.asname or a.name for a in node.names}
            elif isinstance(node, ast.Import):
                bound |= {(a.asname or a.name).split(".")[0] for a in node.names
                          if a.name.split(".")[0] in ("core", "data")}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in bound and node.attr.startswith("_")
                    and node.attr != "__version__"):
                bad.append((rel, f"{node.value.id}.{node.attr}"))
    assert bad == []


def _allowed(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == p or name.startswith(p + ".") for p in prefixes)


def test_a1_storage_and_sources_stay_apart():
    """Persistent storage spec A1: core, evalcore and data import neither storage, sources nor
    the service; storage and sources import only the standard library, themselves and their
    allowed libraries, so never each other, the service, the core or the rest of data."""
    bad = [(rel, name) for pkg in ("core", "evalcore", "data") for path, rel, package in
           _modules(pkg) for name, _ in _imports(path, package)
           if name.split(".")[0] in ("storage", "sources", "service")]
    for pkg, allowed in ACQUISITION_ALLOWED.items():
        for path, rel, package in _modules(pkg):
            for name, _ in _imports(path, package):
                root = name.split(".")[0]
                if root in sys.stdlib_module_names or root == "__future__":
                    continue
                if not _allowed(name, (pkg, *allowed)):
                    bad.append((rel, name))
    assert bad == []


def test_a1_the_walk_sees_every_package():
    """The rules above are not vacuous: every package has modules, and the walk resolves
    `from sources import x` and relative imports to absolute names."""
    assert all(list(_modules(pkg)) for pkg in PACKAGES)
    found = {name for path, _, package in _modules("sources") for name, _ in
             _imports(path, package)}
    assert "data.steps" in found and "sources.base" in found
    service = {name for path, _, package in _modules("service") for name, _ in
               _imports(path, package)}
    assert any(n.startswith("storage") for n in service)
    assert any(n.startswith("sources") for n in service)
