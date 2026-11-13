"""The boundary between the core and the data module, and the data module's layering.

Added (docs/DATA_SPEC_CHANGES.md, DS-01): the core never imports the data module; each data
module imports only from layers below it, and from the core only `core.types` and `core.rng`
(plus `core.planner` in the pipeline, and `core.__version__` in export)."""
from __future__ import annotations

import ast
import os

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

LAYER = {"contracts": 0, "manifest": 1, "counts": 1, "featurekit": 1, "qc": 1,
         "adapters.base": 2, "adapters.ribo": 2, "adapters": 2, "assemble": 3, "conformance": 3,
         "specs": 4, "export": 5, "store": 6, "pipeline": 6}
CORE_ALLOWED = {"core.types", "core.rng"}
CORE_EXTRA = {"pipeline": {"core.planner"}, "export": {"core"}}
# manifest.load reads the adapter registry inside the function (DS-02), never at import time.
LAZY_UPWARD = {("manifest", "adapters")}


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
            elif node.module in ("core", "data"):      # from core import planner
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
