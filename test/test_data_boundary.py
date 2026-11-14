"""The boundaries between the core, the data module and the service, and their layering.

Added (docs/DATA_SPEC_CHANGES.md, DS-01): the core never imports the data module; each data
module imports only from layers below it, and from the core only `core.types` and `core.rng`
(plus `core.planner` in the pipeline, and `core.__version__` in export).

API spec CT-03 (docs/API_SPEC_CHANGES.md): the core and the data module import neither the
service nor its web libraries; each service module imports only from layers below it, and from
the core and the data module only public names.

Adapter builder spec section 2 (docs/ADAPTER_BUILDER_SPEC_CHANGES.md): `adapters.utils` imports
neither `load` nor `build`, `load` never imports `build`, nothing under `data.adapters` starts a
process, and nothing outside `data.adapters.utils` imports `starlark`."""
from __future__ import annotations

import ast
import os

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

LAYER = {"contracts": 0, "manifest": 1, "counts": 1, "featurekit": 1, "qc": 1,
         "adapters.base": 2, "adapters.ribo": 2, "adapters.mpra": 2, "adapters": 2,
         **{f"adapters.utils{m}": 2 for m in ("", ".errors", ".tables", ".spec", ".definition",
                                              ".builtins", ".starlark_rt")},
         **{f"adapters.load{m}": 2 for m in ("", ".adapter", ".repository")},
         "assemble": 3, "conformance": 3, "specs": 4,
         **{f"adapters.build{m}": 4 for m in ("", ".drafts", ".validate", ".preview", ".publish")},
         "export": 5, "store": 6, "pipeline": 6}
CORE_ALLOWED = {"core.types", "core.rng"}
CORE_EXTRA = {"pipeline": {"core.planner"}, "export": {"core"}}
# manifest.load reads the adapter registry inside the function (DS-02), never at import time.
LAZY_UPWARD = {("manifest", "adapters")}

SERVICE_LAYER = {"models": 0, "config": 0, "errors": 0, "convert": 1, "registry": 1,
                 "runner": 2, "jobs": 2, "app": 3, "openapi": 4, "__main__": 4}
WEB = ("service", "fastapi", "pydantic", "starlette", "uvicorn", "multipart", "httpx")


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
            elif node.module in ("core", "data", "service"):      # from core import planner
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
