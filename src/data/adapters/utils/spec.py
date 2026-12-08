"""`adapter.yaml` (spec_version 1 and 2) and `featurespec.yaml` (spec_version 1): safe
loading, the AdapterSpec and FeatureSpecDecl models and the fast checks.

spec_version 2 (separation spec 8.1) is version 1 without `features`, `catalog` and
`discovery` (they moved to feature specs), with `analysis_defaults` limited to the adapter's
keys and the optional `default_features: {name, version}`. A `featurespec.yaml` (8.2) declares
params, features (optionally with `roles`), a catalog and the feature-owned analysis defaults
for one adapter's unit contract; it has no learned sources and no `origin`.

The fast checks need no Starlark (adapter builder spec, section 9.1):

- V-01 `load_yaml`: safe YAML (no tags, no merge keys, no duplicate keys; aliases are plain
  references) within the size limits;
- V-02 `parse`: the schema, every problem with its YAML path ("features[3].encode.levels");
- V-03 every param default satisfies its own type and range;
- V-04 references between params, unit fields, features, strata, catalog and drop reasons;
- V-05 every logic file exists and every hook names a valid identifier.

The model is frozen dataclasses, not Pydantic: the data module never imports the service's web
libraries (AB-01). A field the YAML omits is None, so `to_data` gives back exactly the YAML data;
the consumers apply the defaults. A tagged choice (`{hash: {...}}`, `{param: name}`, `flag`) is a
class with a `KEY`.
"""
from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

import yaml

from core.types import FrozenMap

from ...contracts import REASON, VERSION
from .errors import SpecError

SPEC_VERSION = 1                      # adapter.yaml before the separation
SPEC_VERSIONS = (1, 2)
FEATURESPEC_VERSION = 1
MOVED_TO_FEATURE_SPECS = ("features", "catalog", "discovery")      # not in spec_version 2
FEATURE_ROLES = ("covariate", "hypothesis")
FEATURE_SPEC_NAME = re.compile(r"[a-z][a-z0-9_.]{1,60}\Z")         # a preset's name has a dot
MAX_SPEC_BYTES = 1 << 20              # adapter.yaml + logic/ together (section 3.1)
MAX_NODES = 1_000_000                 # the loaded document, aliases expanded
NAME = re.compile(r"[a-z][a-z0-9_]{1,40}\Z")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
CATALOG_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")
LOGIC_FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.star\Z")
LEARNED_FILE = re.compile(r"learned/[a-z][a-z0-9_]{0,62}\.json\Z")
RUN_ID = re.compile(r"r_[0-9a-f]{12}\Z")
ORIGIN_STATUSES = ("STRONG", "WEAK")
PARAM_TYPES = ("int", "float", "bool", "str", "enum", "list_int", "list_float", "list_list_int")
FORMATS = {"csv": ",", "tsv": "\t"}
ROLES = ("covariate", "hypothesis", "stratum")
CATALOG_ROLES = ("hypothesis", "negative_control")
FRAMEWORK_REASONS = ("NO_READS",)
N_POSITIONS = "n_positions"
DIGITS = "digits"


# --- The model ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class ParamRef:
    """`{param: name}`: the value of a parameter, resolved after the manifest's params."""
    KEY: ClassVar[str] = "param"
    param: str


@dataclass(frozen=True)
class FieldRef:
    """`{field: name}`: a unit field (the unit key or an annotation field)."""
    KEY: ClassVar[str] = "field"
    field: str


Int = int | ParamRef


@dataclass(frozen=True)
class ParamDecl:
    type: str
    default: Any
    doc: str
    min: float | None = None
    max: float | None = None
    values: tuple | None = None

    @property
    def python_default(self) -> Any:
        """The default as an adapter's `param_defaults` holds it: a list becomes a tuple, a
        float param's default a float."""
        if self.type == "float":
            return float(self.default)
        return _thaw_lists(self.default)


@dataclass(frozen=True)
class CountsDecl:
    format: str
    layout: str
    unit_field: str
    unit_column: str
    position_columns: str | tuple | None = None          # wide
    position_map: ParamRef | None = None                  # wide
    normalize_unit: str | None = None
    position_column: str | None = None                    # long
    count_column: str | None = None                       # long


@dataclass(frozen=True)
class AnnotationDecl:
    role: str
    format: str
    key_column: str
    fields: tuple


@dataclass(frozen=True)
class InputsDecl:
    counts: CountsDecl
    annotations: tuple | None = None


@dataclass(frozen=True)
class HashId:
    KEY: ClassVar[str] = "hash"
    of: str
    purpose: str


@dataclass(frozen=True)
class HashBuckets:
    KEY: ClassVar[str] = "hash_buckets"
    of: str
    purpose: str
    n: Int


@dataclass(frozen=True)
class MissingReplicate:
    KEY: ClassVar[str] = "missing_replicate"
    reason: str


@dataclass(frozen=True)
class MinReads:
    KEY: ClassVar[str] = "min_reads"
    n: Int
    reason: str


@dataclass(frozen=True)
class DropHook:
    KEY: ClassVar[str] = "starlark"
    function: str


@dataclass(frozen=True)
class Subsample:
    KEY: ClassVar[str] = "subsample"
    max: Int
    of: str
    purpose: str
    reason: str


@dataclass(frozen=True)
class UnitsDecl:
    id: HashId | FieldRef
    group: HashBuckets | FieldRef
    length: str | FieldRef
    anchor: Int | FieldRef
    drop_rules: tuple | None = None


@dataclass(frozen=True)
class PositionIndex:
    KEY: ClassVar[str] = "position_index"


@dataclass(frozen=True)
class FeatureHook:
    KEY: ClassVar[str] = "starlark"
    function: str
    input: str


@dataclass(frozen=True)
class Permute:
    KEY: ClassVar[str] = "permute"
    of: str
    seed: tuple


@dataclass(frozen=True)
class Window:
    KEY: ClassVar[str] = "window"
    of: str
    alphabet: str
    last: Int | None = None
    first: Int | None = None


@dataclass(frozen=True)
class Learned:
    """`{learned: {file, of}}`: a learned artifact scored on the unit field `of` (discovery spec
    section 5); written by discovery, never by hand."""
    KEY: ClassVar[str] = "learned"
    file: str
    of: str


@dataclass(frozen=True)
class Origin:
    """`origin: {run, key, status}`: the discovery run that wrote an entry. An entry without it
    is hand-written (discovery spec 6.2)."""
    run: str
    key: str
    status: str


@dataclass(frozen=True)
class Flag:
    KEY: ClassVar[str] = "flag"
    BARE: ClassVar[bool] = True                 # written as the plain string "flag"


@dataclass(frozen=True)
class Categorical:
    KEY: ClassVar[str] = "categorical"
    levels: Int | None = None                   # codes before crossing; derived when omitted


@dataclass(frozen=True)
class MultiCategorical:
    KEY: ClassVar[str] = "multi_categorical"
    levels: Int | None = None


@dataclass(frozen=True)
class Continuous:
    KEY: ClassVar[str] = "continuous"
    standardize: bool


@dataclass(frozen=True)
class When:
    """Build the feature only when the param's value is (`one_of`) or is not (`none_of`) one of
    the listed values (AB-04)."""
    param: str
    one_of: tuple | None = None
    none_of: tuple | None = None

    def holds(self, params: Mapping[str, Any]) -> bool:
        value = params[self.param]
        return value in self.one_of if self.one_of is not None else value not in self.none_of


@dataclass(frozen=True)
class FeatureDecl:
    name: str
    role: str
    source: PositionIndex | FeatureHook | Permute | Window | Learned
    encode: Flag | Categorical | MultiCategorical | Continuous
    doc: str
    cross_with_position: bool | None = None
    when: When | None = None
    origin: Origin | None = None
    roles: tuple | None = None              # featurespec.yaml only: the allowed roles (7.3)

    @property
    def crossed(self) -> bool:
        return bool(self.cross_with_position)

    @property
    def unit_level(self) -> bool:
        """One value per unit (crossed with the position), not one per position."""
        return self.crossed


@dataclass(frozen=True)
class TrendPlant:
    KEY: ClassVar[str] = "trend"


@dataclass(frozen=True)
class PlantHook:
    KEY: ClassVar[str] = "starlark"
    function: str


@dataclass(frozen=True)
class CatalogDecl:
    name: str
    components: tuple
    description: str
    plant: TrendPlant | PlantHook
    stratum: str | None = None
    extra_baseline: tuple | None = None
    role: str | None = None
    origin: Origin | None = None


@dataclass(frozen=True)
class AdapterSpec:
    spec_version: int
    name: str
    version: str
    description: str
    unit: str
    positions: str
    inputs: InputsDecl
    units: UnitsDecl
    features: tuple
    catalog: tuple
    params: FrozenMap | None = None              # name -> ParamDecl, in YAML order
    analysis_defaults: FrozenMap | None = None
    channels: tuple | None = None
    drop_reasons: tuple | None = None
    logic: tuple | None = None
    discovery: FrozenMap | None = None           # the applied discovery run (utils.discovered)
    default_features: FeatureRef | None = None   # spec_version 2: the default feature spec

    @property
    def param_decls(self) -> Mapping[str, ParamDecl]:
        return self.params or {}

    @property
    def channel_names(self) -> tuple[str, ...]:
        return self.channels or ("main",)

    @property
    def declared_reasons(self) -> tuple[str, ...]:
        return self.drop_reasons or ()

    @property
    def logic_files(self) -> tuple[str, ...]:
        return self.logic or ()

    def feature(self, name: str) -> FeatureDecl:
        return next(f for f in self.features if f.name == name)

    def hooks(self) -> Iterator[tuple[str, str, int]]:
        """(YAML path, function, number of arguments) of every Starlark hook."""
        for k, rule in enumerate((self.units.drop_rules or ())):
            if isinstance(rule, DropHook):
                yield f"units.drop_rules[{k}].starlark.function", rule.function, 2
        for k, f in enumerate(self.features):
            if isinstance(f.source, FeatureHook):
                yield f"features[{k}].source.starlark.function", f.source.function, 1
        for k, c in enumerate(self.catalog):
            if isinstance(c.plant, PlantHook):
                yield f"catalog[{k}].plant.starlark.function", c.plant.function, 1


@dataclass(frozen=True)
class FeatureRef:
    """`default_features: {name, version}` of a spec_version 2 adapter."""
    name: str
    version: str


@dataclass(frozen=True)
class AdapterRef:
    """`adapter: {name, unit_contract}` of a feature spec: the unit contract
    (`adapters.base.unit_contract`) of the adapter version it was validated against."""
    name: str
    unit_contract: str


@dataclass(frozen=True)
class FeatureSpecDecl:
    """`featurespec.yaml` (separation spec 8.2)."""
    spec_version: int
    name: str
    version: str
    description: str
    adapter: AdapterRef
    features: tuple
    catalog: tuple
    params: FrozenMap | None = None
    analysis_defaults: FrozenMap | None = None
    logic: tuple | None = None

    @property
    def param_decls(self) -> Mapping[str, ParamDecl]:
        return self.params or {}

    @property
    def logic_files(self) -> tuple[str, ...]:
        return self.logic or ()

    def feature(self, name: str) -> FeatureDecl:
        return next(f for f in self.features if f.name == name)

    def hooks(self) -> Iterator[tuple[str, str, int]]:
        """(YAML path, function, number of arguments) of every Starlark hook."""
        for k, f in enumerate(self.features):
            if isinstance(f.source, FeatureHook):
                yield f"features[{k}].source.starlark.function", f.source.function, 1
        for k, c in enumerate(self.catalog):
            if isinstance(c.plant, PlantHook):
                yield f"catalog[{k}].plant.starlark.function", c.plant.function, 1


def adapter_default_keys() -> frozenset:
    """The analysis defaults an adapter owns (separation spec 7.2)."""
    from ..base import ADAPTER_DEFAULT_KEYS
    return ADAPTER_DEFAULT_KEYS


def to_data(obj: Any) -> Any:
    """The plain YAML data of a model object (round trip of `parse`)."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        cls = type(obj)
        if getattr(cls, "BARE", False):
            return cls.KEY
        body = {f.name: to_data(getattr(obj, f.name)) for f in dataclasses.fields(obj)
                if getattr(obj, f.name) is not None}
        key = getattr(cls, "KEY", None)
        if key is None:
            return body
        if cls in (ParamRef, FieldRef):
            return {key: next(iter(body.values()))}
        return {key: body}
    if isinstance(obj, Mapping):
        return {k: to_data(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_data(v) for v in obj]
    return obj


def _freeze(value: Any) -> Any:
    """Lists as tuples and mappings as FrozenMaps, recursively."""
    if isinstance(value, Mapping):
        return FrozenMap({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze(v) for v in value)
    return value


def _thaw_lists(value: Any) -> Any:
    """A frozen value as an adapter default holds it: the outer sequence a tuple, inner
    sequences lists (as `assemble.resolve_params` leaves a manifest's list of lists)."""
    if isinstance(value, tuple):
        return tuple(list(v) if isinstance(v, tuple) else v for v in value)
    return value


# --- V-01: safe YAML ---------------------------------------------------------------------------

class _Loader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate and merge keys."""


def _mapping(loader: _Loader, node: yaml.MappingNode) -> dict:
    out: dict = {}
    for key_node, value_node in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            raise yaml.constructor.ConstructorError(
                None, None, "merge keys (<<) are not allowed", key_node.start_mark)
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str):
            raise yaml.constructor.ConstructorError(
                None, None, f"key {key!r} is not a string", key_node.start_mark)
        if key in out:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark)
        out[key] = loader.construct_object(value_node, deep=True)
    return out


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _too_large(data: Any, cap: int) -> bool:
    """Whether the document has more than `cap` nodes with every alias expanded."""
    stack, n = [data], 0
    while stack:
        item = stack.pop()
        n += 1
        if n > cap:
            return True
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def load_yaml(text: str) -> Any:
    """The YAML data of `adapter.yaml`; SpecError (V-01) for a file over MAX_SPEC_BYTES, invalid
    YAML, any tag (`!!python/...`, `!!str`, `!x`), a merge key, a duplicate or non-string key
    and a document over MAX_NODES nodes. Nothing in the text is ever executed."""
    if len(text.encode("utf-8")) > MAX_SPEC_BYTES:
        raise SpecError([f"adapter.yaml is larger than {MAX_SPEC_BYTES} bytes"])
    try:
        for event in yaml.parse(text, Loader=_Loader):
            tag = getattr(event, "tag", None)
            if tag is not None:
                mark = event.start_mark
                raise SpecError([f"line {mark.line + 1}: YAML tags are not allowed ({tag})"])
        data = yaml.load(text, Loader=_Loader)        # noqa: S506 - _Loader is a SafeLoader
    except yaml.YAMLError as err:
        raise SpecError([f"invalid YAML: {err}"]) from None
    if _too_large(data, MAX_NODES):
        raise SpecError([f"adapter.yaml expands to more than {MAX_NODES} nodes"])
    return data


# --- V-02: the schema --------------------------------------------------------------------------

_END = r"\Z"


def _at(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


class _Parser:
    """Turns YAML data into the model, collecting every problem (V-02) and the param
    references that V-04 checks."""

    def __init__(self, featurespec: bool = False) -> None:
        self.problems: list[str] = []
        self.param_refs: list[tuple[str, str, tuple[str, ...]]] = []   # (path, param, types)
        self.in_featurespec = featurespec          # parsing featurespec.yaml

    def bad(self, path: str, message: str) -> None:
        self.problems.append(f"{path}: {message}" if path else message)

    # --- Building blocks -----------------------------------------------------------------------

    def map(self, value: Any, path: str, required: Sequence[str],
            optional: Sequence[str] = ()) -> dict | None:
        if not isinstance(value, dict):
            self.bad(path, "must be a mapping")
            return None
        for key in value:
            if key not in required and key not in optional:
                self.bad(_at(path, key), "unknown key")
        for key in required:
            if key not in value:
                self.bad(_at(path, key), "missing key")
        return value

    def choice(self, value: Any, path: str,
               options: Mapping[str, Callable[[Any, str], Any]]) -> Any:
        """`{key: body}` with exactly one key of `options`; the parsed body."""
        if not (isinstance(value, dict) and len(value) == 1 and next(iter(value)) in options):
            self.bad(path, "must be one of " + ", ".join(f"{{{k}: ...}}" for k in options))
            return None
        key, body = next(iter(value.items()))
        return options[key](body, _at(path, key))

    def str(self, value: Any, path: str, pattern: re.Pattern | None = None,
            choices: Sequence[str] | None = None) -> str | None:
        if not isinstance(value, str):
            self.bad(path, "must be a string")
            return None
        if choices is not None and value not in choices:
            self.bad(path, f"{value!r} not in {list(choices)}")
            return None
        if pattern is not None and not pattern.match(value):
            self.bad(path, f"{value!r} does not match {pattern.pattern.removesuffix(_END)}")
            return None
        return value

    def bool(self, value: Any, path: str) -> bool | None:
        if not isinstance(value, bool):
            self.bad(path, "must be true or false")
            return None
        return value

    def int(self, value: Any, path: str, minimum: int | None = None) -> int | None:
        if isinstance(value, bool) or not isinstance(value, int):
            self.bad(path, "must be an integer")
            return None
        if minimum is not None and value < minimum:
            self.bad(path, f"{value} is below {minimum}")
            return None
        return value

    def number(self, value: Any, path: str) -> float | None:
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(
                value):
            self.bad(path, "must be a finite number")
            return None
        return value

    def strs(self, value: Any, path: str, pattern: re.Pattern | None = None,
             non_empty: bool = False) -> tuple | None:
        if not isinstance(value, list):
            self.bad(path, "must be a list")
            return None
        if non_empty and not value:
            self.bad(path, "must not be empty")
        items = [self.str(v, _at(path, k), pattern) for k, v in enumerate(value)]
        if None in items:
            return None
        for k, v in enumerate(items):
            if items.index(v) != k:
                self.bad(_at(path, k), f"{v!r} is repeated")
        return tuple(items)

    def param_ref(self, value: Any, path: str, types: tuple[str, ...]) -> ParamRef | None:
        body = self.map(value, path, ("param",))
        if body is None or "param" not in body:
            return None
        name = self.str(body["param"], _at(path, "param"), IDENTIFIER)
        if name is None:
            return None
        self.param_refs.append((path, name, types))
        return ParamRef(name)

    def int_or_param(self, value: Any, path: str, minimum: int) -> Int | None:
        if isinstance(value, dict):
            return self.param_ref(value, path, ("int",))
        return self.int(value, path, minimum)

    def field_ref(self, body: Any, path: str) -> FieldRef | None:
        name = self.str(body, path, IDENTIFIER)
        return None if name is None else FieldRef(name)

    def function(self, body: Any, path: str, extra: Sequence[str] = ()) -> dict | None:
        """A hook body {function, ...}: the function a valid identifier (V-05)."""
        b = self.map(body, path, ("function", *extra))
        if b is not None and "function" in b:
            self.str(b["function"], _at(path, "function"), IDENTIFIER)
        return b

    # --- Sections ------------------------------------------------------------------------------

    def param(self, value: Any, path: str) -> ParamDecl | None:
        b = self.map(value, path, ("type", "default", "doc"), ("min", "max", "values"))
        if b is None or not {"type", "default", "doc"} <= set(b):
            return None
        kind = self.str(b["type"], _at(path, "type"), choices=PARAM_TYPES)
        doc = self.str(b["doc"], _at(path, "doc"))
        lo = None if "min" not in b else self.number(b["min"], _at(path, "min"))
        hi = None if "max" not in b else self.number(b["max"], _at(path, "max"))
        values = None
        if "values" in b:
            values = self.strs(b["values"], _at(path, "values"), non_empty=True)
            if kind is not None and kind != "enum":
                self.bad(_at(path, "values"), "only an enum has values")
        elif kind == "enum":
            self.bad(_at(path, "values"), "missing key")
        if kind in ("bool", "str", "enum") and ("min" in b or "max" in b):
            self.bad(path, f"a {kind} param has no min or max")
        if lo is not None and hi is not None and lo > hi:
            self.bad(path, f"min {lo} is above max {hi}")
        if None in (kind, doc) or ("min" in b and lo is None) or ("max" in b and hi is None):
            return None
        decl = ParamDecl(type=kind, default=_freeze(b["default"]), doc=doc, min=lo, max=hi,
                         values=values)
        for problem in param_value_problems(decl, decl.default):
            self.bad(_at(path, "default"), problem)                    # V-03
        return decl

    def counts(self, value: Any, path: str) -> CountsDecl | None:
        common = ("format", "layout", "unit_field", "unit_column")
        b = self.map(value, path, common, ("position_columns", "position_map", "normalize_unit",
                                           "position_column", "count_column"))
        if b is None or not set(common) <= set(b):
            return None
        layout = self.str(b["layout"], _at(path, "layout"), choices=("wide", "long"))
        need = {"wide": ("position_columns",), "long": ("position_column", "count_column")}
        forbid = {"wide": ("position_column", "count_column"),
                  "long": ("position_columns", "position_map")}
        if layout is not None:
            for key in need[layout]:
                if key not in b:
                    self.bad(_at(path, key), f"missing key (layout {layout})")
            for key in forbid[layout]:
                if key in b:
                    self.bad(_at(path, key), f"not allowed with layout {layout}")
        out = {"format": self.str(b["format"], _at(path, "format"), choices=tuple(FORMATS)),
               "layout": layout,
               "unit_field": self.str(b["unit_field"], _at(path, "unit_field"), IDENTIFIER),
               "unit_column": self.str(b["unit_column"], _at(path, "unit_column"))}
        if "position_columns" in b:
            pc = b["position_columns"]
            out["position_columns"] = (pc if pc == DIGITS else
                                       self.strs(pc, _at(path, "position_columns"),
                                                 non_empty=True))
        if "position_map" in b:
            out["position_map"] = self.param_ref(b["position_map"], _at(path, "position_map"),
                                                 ("list_list_int",))
        if "normalize_unit" in b:
            out["normalize_unit"] = self.str(b["normalize_unit"], _at(path, "normalize_unit"),
                                             choices=("upper_t",))
        for key in ("position_column", "count_column"):
            if key in b:
                out[key] = self.str(b[key], _at(path, key))
        if any(out[k] is None for k in out) or len(self.problems_at(path)) > 0:
            return None
        return CountsDecl(**out)

    def problems_at(self, path: str) -> list[str]:
        return [p for p in self.problems if p.startswith(path + ".") or p.startswith(path + ":")]

    def annotation(self, value: Any, path: str) -> AnnotationDecl | None:
        b = self.map(value, path, ("role", "format", "key_column", "fields"))
        if b is None or len(b) != 4 or self.problems_at(path):
            return None
        out = AnnotationDecl(role=self.str(b["role"], _at(path, "role")),
                             format=self.str(b["format"], _at(path, "format"),
                                             choices=tuple(FORMATS)),
                             key_column=self.str(b["key_column"], _at(path, "key_column")),
                             fields=self.strs(b["fields"], _at(path, "fields"), IDENTIFIER,
                                              non_empty=True))
        return None if None in dataclasses.astuple(out) else out

    def inputs(self, value: Any, path: str) -> InputsDecl | None:
        b = self.map(value, path, ("counts",), ("annotations",))
        if b is None or "counts" not in b:
            return None
        counts = self.counts(b["counts"], _at(path, "counts"))
        annotations = None
        if "annotations" in b:
            items = b["annotations"]
            if not isinstance(items, list):
                self.bad(_at(path, "annotations"), "must be a list")
                return None
            annotations = tuple(self.annotation(a, _at(_at(path, "annotations"), k))
                                for k, a in enumerate(items))
            if None in annotations:
                return None
        return None if counts is None else InputsDecl(counts=counts, annotations=annotations)

    def drop_rule(self, value: Any, path: str) -> Any:
        def missing(body: Any, p: str) -> MissingReplicate | None:
            b = self.map(body, p, ("reason",))
            return None if b is None or "reason" not in b else _maybe(
                MissingReplicate, reason=self.str(b["reason"], _at(p, "reason"), REASON))

        def min_reads(body: Any, p: str) -> MinReads | None:
            b = self.map(body, p, ("n", "reason"))
            return None if b is None or len(b) != 2 else _maybe(
                MinReads, n=self.int_or_param(b["n"], _at(p, "n"), 0),
                reason=self.str(b["reason"], _at(p, "reason"), REASON))

        def hook(body: Any, p: str) -> DropHook | None:
            b = self.function(body, p)
            return None if b is None or "function" not in b else _maybe(
                DropHook, function=_valid(b["function"]))

        def subsample(body: Any, p: str) -> Subsample | None:
            b = self.map(body, p, ("max", "of", "purpose", "reason"))
            return None if b is None or len(b) != 4 else _maybe(
                Subsample, max=self.int_or_param(b["max"], _at(p, "max"), 0),
                of=self.str(b["of"], _at(p, "of"), IDENTIFIER),
                purpose=self.purpose(b["purpose"], _at(p, "purpose")),
                reason=self.str(b["reason"], _at(p, "reason"), REASON))

        return self.choice(value, path, {"missing_replicate": missing, "min_reads": min_reads,
                                         "starlark": hook, "subsample": subsample})

    def purpose(self, value: Any, path: str) -> str | None:
        p = self.str(value, path)
        if p is not None and not (p.isascii() and 0 < len(p) <= 16):
            self.bad(path, "must be 1 to 16 ASCII characters")
            return None
        return p

    def units(self, value: Any, path: str) -> UnitsDecl | None:
        b = self.map(value, path, ("id", "group", "length", "anchor"), ("drop_rules",))
        if b is None or not {"id", "group", "length", "anchor"} <= set(b):
            return None

        def hash_id(body: Any, p: str) -> HashId | None:
            h = self.map(body, p, ("of", "purpose"))
            return None if h is None or len(h) != 2 else _maybe(
                HashId, of=self.str(h["of"], _at(p, "of"), IDENTIFIER),
                purpose=self.purpose(h["purpose"], _at(p, "purpose")))

        def buckets(body: Any, p: str) -> HashBuckets | None:
            h = self.map(body, p, ("of", "purpose", "n"))
            return None if h is None or len(h) != 3 else _maybe(
                HashBuckets, of=self.str(h["of"], _at(p, "of"), IDENTIFIER),
                purpose=self.purpose(h["purpose"], _at(p, "purpose")),
                n=self.int_or_param(h["n"], _at(p, "n"), 1))

        uid = self.choice(b["id"], _at(path, "id"), {"hash": hash_id, "field": self.field_ref})
        group = self.choice(b["group"], _at(path, "group"),
                            {"hash_buckets": buckets, "field": self.field_ref})
        length = b["length"]
        if isinstance(length, str):
            if length != N_POSITIONS:
                self.bad(_at(path, "length"), f"must be {N_POSITIONS} or {{field: ...}}")
                length = None
        else:
            length = self.choice(length, _at(path, "length"), {"field": self.field_ref})
        anchor = (self.int_or_param(b["anchor"], _at(path, "anchor"), 0)
                  if not (isinstance(b["anchor"], dict) and "field" in b["anchor"]) else
                  self.choice(b["anchor"], _at(path, "anchor"), {"field": self.field_ref}))
        rules = None
        if "drop_rules" in b:
            if not isinstance(b["drop_rules"], list):
                self.bad(_at(path, "drop_rules"), "must be a list")
                return None
            rules = tuple(self.drop_rule(r, _at(_at(path, "drop_rules"), k))
                          for k, r in enumerate(b["drop_rules"]))
            if None in rules:
                return None
        if None in (uid, group, length, anchor):
            return None
        return UnitsDecl(id=uid, group=group, length=length, anchor=anchor, drop_rules=rules)

    def source(self, value: Any, path: str) -> Any:
        def position_index(body: Any, p: str) -> PositionIndex | None:
            return None if self.map(body, p, ()) is None else PositionIndex()

        def hook(body: Any, p: str) -> FeatureHook | None:
            b = self.function(body, p, ("input",))
            return None if b is None or len(b) != 2 else _maybe(
                FeatureHook, function=_valid(b["function"]),
                input=self.str(b["input"], _at(p, "input"), choices=("unit",)))

        def permute(body: Any, p: str) -> Permute | None:
            b = self.map(body, p, ("of", "seed"))
            return None if b is None or len(b) != 2 else _maybe(
                Permute, of=self.str(b["of"], _at(p, "of"), IDENTIFIER),
                seed=self.strs(b["seed"], _at(p, "seed"), non_empty=True))

        def window(body: Any, p: str) -> Window | None:
            b = self.map(body, p, ("of", "alphabet"), ("last", "first"))
            if b is None or not {"of", "alphabet"} <= set(b):
                return None
            if ("last" in b) == ("first" in b):
                self.bad(p, "needs exactly one of last, first")
                return None
            side = "last" if "last" in b else "first"
            width = _keep(self.int_or_param(b[side], _at(p, side), 1))
            return _maybe(Window, of=self.str(b["of"], _at(p, "of"), IDENTIFIER),
                          alphabet=self.str(b["alphabet"], _at(p, "alphabet"), choices=("dna",)),
                          **{side: width})

        def learned(body: Any, p: str) -> Learned | None:
            b = self.map(body, p, ("file", "of"))
            return None if b is None or len(b) != 2 else _maybe(
                Learned, file=self.str(b["file"], _at(p, "file"), LEARNED_FILE),
                of=self.str(b["of"], _at(p, "of"), IDENTIFIER))

        return self.choice(value, path, {"position_index": position_index, "starlark": hook,
                                         "permute": permute, "window": window,
                                         "learned": learned})

    def encode(self, value: Any, path: str) -> Any:
        if value == Flag.KEY:
            return Flag()

        def levels(cls: type) -> Callable[[Any, str], Any]:
            def parse(body: Any, p: str) -> Any:
                b = self.map(body, p, (), ("levels",))
                if b is None:
                    return None
                if "levels" not in b:
                    return cls()
                n = self.int_or_param(b["levels"], _at(p, "levels"), 1)
                return None if n is None else cls(levels=n)
            return parse

        def continuous(body: Any, p: str) -> Continuous | None:
            b = self.map(body, p, ("standardize",))
            return None if b is None or "standardize" not in b else _maybe(
                Continuous, standardize=self.bool(b["standardize"], _at(p, "standardize")))

        if isinstance(value, str):
            self.bad(path, "must be flag or one of {categorical: ...}, {multi_categorical: ...}, "
                           "{continuous: ...}")
            return None
        return self.choice(value, path, {"categorical": levels(Categorical),
                                         "multi_categorical": levels(MultiCategorical),
                                         "continuous": continuous})

    def when(self, value: Any, path: str) -> When | None:
        b = self.map(value, path, ("param",), ("one_of", "none_of"))
        if b is None or "param" not in b:
            return None
        if ("one_of" in b) == ("none_of" in b):
            self.bad(path, "needs exactly one of one_of, none_of")
            return None
        name = self.str(b["param"], _at(path, "param"), IDENTIFIER)
        key = "one_of" if "one_of" in b else "none_of"
        if not isinstance(b[key], list) or not b[key]:
            self.bad(_at(path, key), "must be a non-empty list")
            return None
        if name is None:
            return None
        self.param_refs.append((_at(path, "param"), name, PARAM_TYPES))
        return When(param=name, **{key: _freeze(b[key])})

    def origin(self, value: Any, path: str) -> Origin | None:
        b = self.map(value, path, ("run", "key", "status"))
        return None if b is None or len(b) != 3 else _maybe(
            Origin, run=self.str(b["run"], _at(path, "run"), RUN_ID),
            key=self.str(b["key"], _at(path, "key")),
            status=self.str(b["status"], _at(path, "status"), choices=ORIGIN_STATUSES))

    def feature(self, value: Any, path: str) -> FeatureDecl | None:
        optional = (("cross_with_position", "when", "roles") if self.in_featurespec else
                    ("cross_with_position", "when", "origin"))
        if self.in_featurespec and isinstance(value, dict):
            if "origin" in value:
                self.bad(_at(path, "origin"), "not allowed in a feature spec (learned features "
                         "come only from learned sets)")
                value = {k: v for k, v in value.items() if k != "origin"}
            source = value.get("source")
            if isinstance(source, dict) and "learned" in source:
                self.bad(_at(path, "source.learned"), "not allowed in a feature spec (learned "
                         "features come only from learned sets)")
                return None
        b = self.map(value, path, ("name", "role", "source", "encode", "doc"), optional)
        if b is None or not {"name", "role", "source", "encode", "doc"} <= set(b):
            return None
        roles = None
        if "roles" in b:
            roles = _keep(self.strs(b["roles"], _at(path, "roles"), non_empty=True))
            if roles is not _FAILED:
                for k, r in enumerate(roles):
                    if r not in FEATURE_ROLES:
                        self.bad(_at(_at(path, "roles"), k), f"{r!r} not in "
                                 f"{list(FEATURE_ROLES)}")
                        roles = _FAILED
        return _maybe(
            FeatureDecl, name=self.str(b["name"], _at(path, "name"), IDENTIFIER),
            role=self.str(b["role"], _at(path, "role"), choices=ROLES),
            source=self.source(b["source"], _at(path, "source")),
            encode=self.encode(b["encode"], _at(path, "encode")),
            doc=self.str(b["doc"], _at(path, "doc")),
            cross_with_position=(None if "cross_with_position" not in b else
                                 _keep(self.bool(b["cross_with_position"],
                                                 _at(path, "cross_with_position")))),
            when=None if "when" not in b else _keep(self.when(b["when"], _at(path, "when"))),
            origin=(None if "origin" not in b else
                    _keep(self.origin(b["origin"], _at(path, "origin")))),
            roles=roles)

    def catalog_entry(self, value: Any, path: str) -> CatalogDecl | None:
        b = self.map(value, path, ("name", "components", "description", "plant"),
                     ("stratum", "extra_baseline", "role") if self.in_featurespec else
                     ("stratum", "extra_baseline", "role", "origin"))
        if b is None or not {"name", "components", "description", "plant"} <= set(b):
            return None

        def trend(body: Any, p: str) -> TrendPlant | None:
            return None if self.map(body, p, ()) is None else TrendPlant()

        def hook(body: Any, p: str) -> PlantHook | None:
            h = self.function(body, p)
            return None if h is None or "function" not in h else _maybe(
                PlantHook, function=_valid(h["function"]))

        return _maybe(
            CatalogDecl, name=self.str(b["name"], _at(path, "name"), CATALOG_NAME),
            components=self.strs(b["components"], _at(path, "components"), non_empty=True),
            description=self.str(b["description"], _at(path, "description")),
            plant=self.choice(b["plant"], _at(path, "plant"), {"trend": trend, "starlark": hook}),
            stratum=(None if "stratum" not in b else
                     _keep(self.str(b["stratum"], _at(path, "stratum")))),
            extra_baseline=(None if "extra_baseline" not in b else
                            _keep(self.strs(b["extra_baseline"], _at(path, "extra_baseline")))),
            role=(None if "role" not in b else
                  _keep(self.str(b["role"], _at(path, "role"), choices=CATALOG_ROLES))),
            origin=(None if "origin" not in b else
                    _keep(self.origin(b["origin"], _at(path, "origin")))))

    def items(self, value: Any, path: str, parse: Callable[[Any, str], Any]) -> tuple | None:
        if not isinstance(value, list):
            self.bad(path, "must be a list")
            return None
        out = tuple(parse(v, _at(path, k)) for k, v in enumerate(value))
        return None if None in out else out

    def params(self, b: Mapping[str, Any]) -> FrozenMap | None:
        if "params" not in b:
            return None
        if not isinstance(b["params"], dict):
            self.bad("params", "must be a mapping")
            return None
        decls = {}
        for name, decl in b["params"].items():
            if self.str(name, _at("params", name), IDENTIFIER) is not None:
                decls[name] = self.param(decl, _at("params", name))
        return FrozenMap(decls)

    def analysis(self, b: Mapping[str, Any], allowed: Callable[[str], str | None]
                 ) -> FrozenMap | None:
        """analysis_defaults; `allowed(key)` is why a key may not be set here (None: it may)."""
        if "analysis_defaults" not in b:
            return None
        if not isinstance(b["analysis_defaults"], dict):
            self.bad("analysis_defaults", "must be a mapping")
            return None
        for key in b["analysis_defaults"]:
            why = allowed(key)
            if why is not None:
                self.bad(_at("analysis_defaults", key), why)
        return _freeze(b["analysis_defaults"])

    def spec(self, data: Any) -> AdapterSpec | None:
        version = data.get("spec_version") if isinstance(data, dict) else None
        v2 = version == 2
        if v2:
            for key in MOVED_TO_FEATURE_SPECS:
                if key in data:
                    self.bad(key, "moved to feature specs in spec_version 2")
            data = {k: v for k, v in data.items() if k not in MOVED_TO_FEATURE_SPECS}
        required = ("spec_version", "name", "version", "description", "unit", "positions",
                    "inputs", "units") + (() if v2 else ("features", "catalog"))
        optional = ("params", "analysis_defaults", "channels", "drop_reasons", "logic") + (
            ("default_features",) if v2 else ("discovery",))
        b = self.map(data, "", required, optional)
        if b is None:
            return None
        if "spec_version" in b and b["spec_version"] not in SPEC_VERSIONS:
            self.bad("spec_version", f"{b['spec_version']!r} is not one of "
                     f"{list(SPEC_VERSIONS)}")
        params = self.params(b)
        keys = adapter_default_keys()
        analysis = self.analysis(b, (lambda k: None if k in keys else
                                     "belongs to a feature spec in spec_version 2")
                                 if v2 else (lambda k: None))
        default_features = None
        if "default_features" in b:
            ref = self.map(b["default_features"], "default_features", ("name", "version"))
            if ref is not None and len(ref) == 2:
                default_features = _keep(_maybe(
                    FeatureRef,
                    name=self.str(ref["name"], "default_features.name", FEATURE_SPEC_NAME),
                    version=self.str(ref["version"], "default_features.version", VERSION)))
        discovery = None
        if "discovery" in b:
            if not isinstance(b["discovery"], dict):
                self.bad("discovery", "must be a mapping")
            else:
                discovery = _freeze(b["discovery"])

        def get(key: str, parse: Callable[[Any, str], Any]) -> Any:
            return parse(b[key], key) if key in b else None

        out = {
            "spec_version": 2 if v2 else SPEC_VERSION,
            "name": get("name", lambda v, p: self.str(v, p, NAME)),
            "version": get("version", lambda v, p: self.str(v, p, VERSION)),
            "description": get("description", self.str),
            "unit": get("unit", self.str),
            "positions": get("positions", self.str),
            "inputs": get("inputs", self.inputs),
            "units": get("units", self.units),
            "features": () if v2 else get("features",
                                             lambda v, p: self.items(v, p, self.feature)),
            "catalog": () if v2 else get("catalog",
                                         lambda v, p: self.items(v, p, self.catalog_entry)),
            "params": params, "analysis_defaults": analysis, "discovery": discovery,
            "default_features": default_features,
            "channels": (None if "channels" not in b else
                         _keep(self.strs(b["channels"], "channels", IDENTIFIER,
                                         non_empty=True))),
            "drop_reasons": (None if "drop_reasons" not in b else
                             _keep(self.strs(b["drop_reasons"], "drop_reasons", REASON))),
            "logic": (None if "logic" not in b else
                      _keep(self.strs(b["logic"], "logic", LOGIC_FILE))),
        }
        if self.problems or default_features is _FAILED:
            return None
        return AdapterSpec(**out)

    def featurespec(self, data: Any) -> FeatureSpecDecl | None:
        required = ("spec_version", "name", "version", "description", "adapter", "features",
                    "catalog")
        b = self.map(data, "", required, ("params", "analysis_defaults", "logic"))
        if b is None:
            return None
        if "spec_version" in b and b["spec_version"] != FEATURESPEC_VERSION:
            self.bad("spec_version", f"{b['spec_version']!r} is not {FEATURESPEC_VERSION}")
        params = self.params(b)
        keys = adapter_default_keys()
        analysis = self.analysis(b, lambda k: (
            "belongs to the adapter" if k in keys else
            "cannot be set by a feature spec; a request chooses the hypotheses"
            if k == "hypotheses" else None))
        adapter = None
        if "adapter" in b:
            ref = self.map(b["adapter"], "adapter", ("name", "unit_contract"))
            if ref is not None and len(ref) == 2:
                adapter = _maybe(AdapterRef,
                                 name=self.str(ref["name"], "adapter.name", NAME),
                                 unit_contract=self.str(ref["unit_contract"],
                                                        "adapter.unit_contract"))

        def get(key: str, parse: Callable[[Any, str], Any]) -> Any:
            return parse(b[key], key) if key in b else None

        out = {
            "spec_version": FEATURESPEC_VERSION,
            "name": get("name", lambda v, p: self.str(v, p, NAME)),
            "version": get("version", lambda v, p: self.str(v, p, VERSION)),
            "description": get("description", self.str),
            "adapter": adapter,
            "features": get("features", lambda v, p: self.items(v, p, self.feature)),
            "catalog": get("catalog", lambda v, p: self.items(v, p, self.catalog_entry)),
            "params": params, "analysis_defaults": analysis,
            "logic": (None if "logic" not in b else
                      _keep(self.strs(b["logic"], "logic", LOGIC_FILE))),
        }
        if self.problems:
            return None
        return FeatureSpecDecl(**out)


class _Missing:
    """Marks an optional value whose parse failed (distinct from an omitted one, None)."""


_FAILED = _Missing()


def _keep(value: Any) -> Any:
    return _FAILED if value is None else value


def _valid(value: Any) -> Any:
    """A hook's function name if it is a valid identifier (the parser reported it otherwise)."""
    return value if isinstance(value, str) and IDENTIFIER.match(value) else None


def _maybe(cls: type, **kwargs: Any) -> Any:
    """cls(**kwargs), or None if a value failed to parse: None for a required field, _FAILED
    for an optional one."""
    required = {f.name for f in dataclasses.fields(cls)
                if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING}
    if any(v is _FAILED for v in kwargs.values()) or any(
            kwargs.get(k) is None for k in required):
        return None
    return cls(**kwargs)


# --- V-03: values of params --------------------------------------------------------------------

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return (isinstance(v, int | float) and not isinstance(v, bool)
            and math.isfinite(v))


def param_value_problems(decl: ParamDecl, value: Any) -> list[str]:
    """Every way `value` breaks the param's type, values, min or max (empty if none). A list
    or tuple counts as a list; min and max apply to every number of a list."""
    seq = (list, tuple)
    checks: dict[str, Callable[[Any], bool]] = {
        "int": _is_int, "float": _is_number, "bool": lambda v: isinstance(v, bool),
        "str": lambda v: isinstance(v, str), "enum": lambda v: isinstance(v, str),
        "list_int": lambda v: isinstance(v, seq) and all(_is_int(x) for x in v),
        "list_float": lambda v: isinstance(v, seq) and all(_is_number(x) for x in v),
        "list_list_int": lambda v: isinstance(v, seq) and all(
            isinstance(x, seq) and all(_is_int(y) for y in x) for x in v)}
    if not checks[decl.type](value):
        return [f"{_show(value)} is not a {decl.type}"]
    if decl.type == "enum" and value not in decl.values:
        return [f"{value!r} not in {list(decl.values)}"]
    if decl.type in ("int", "float"):
        numbers = [value]
    elif decl.type == "list_list_int":
        numbers = [y for x in value for y in x]
    elif decl.type.startswith("list_"):
        numbers = list(value)
    else:
        numbers = []
    problems = []
    if decl.min is not None and any(x < decl.min for x in numbers):
        problems.append(f"{_show(value)} is below min {_show(decl.min)}")
    if decl.max is not None and any(x > decl.max for x in numbers):
        problems.append(f"{_show(value)} is above max {_show(decl.max)}")
    return problems


def _show(value: Any) -> str:
    return repr(to_data(value))


# --- V-04: references --------------------------------------------------------------------------

def _reference_problems(spec: AdapterSpec, param_refs: Sequence[tuple[str, str, tuple]],
                        reserved: Collection[str]) -> list[str]:
    problems: list[str] = []
    bad = problems.append
    if spec.name in reserved:
        bad(f"name: {spec.name!r} is the name of a built-in adapter")
    params = spec.param_decls
    for path, name, types in param_refs:
        if name not in params:
            bad(f"{path}: unknown param {name!r}")
        elif params[name].type not in types:
            bad(f"{path}: param {name!r} has type {params[name].type}, not "
                f"{' or '.join(types)}")
    counts = spec.inputs.counts
    fields = [counts.unit_field] + [f for a in spec.inputs.annotations or () for f in a.fields]
    for f in sorted({f for f in fields if fields.count(f) > 1}):
        bad(f"inputs: unit field {f!r} is declared twice")
    roles = [a.role for a in spec.inputs.annotations or ()]
    for r in sorted({r for r in roles if roles.count(r) > 1}):
        bad(f"inputs.annotations: role {r!r} is declared twice")
    units = spec.units
    for path, ref in (("units.id", units.id), ("units.group", units.group),
                      ("units.length", units.length), ("units.anchor", units.anchor)):
        of = ref.field if isinstance(ref, FieldRef) else getattr(ref, "of", None)
        if of is not None and of not in fields:
            bad(f"{path}: unknown unit field {of!r}")
    reasons = spec.declared_reasons
    for r in reasons:
        if r in FRAMEWORK_REASONS:
            bad(f"drop_reasons: {r} is the framework's own reason")
    if "main" not in spec.channel_names:
        bad("channels: must include 'main'")
    for k, rule in enumerate(units.drop_rules or ()):
        path = f"units.drop_rules[{k}].{rule.KEY}"
        if getattr(rule, "reason", None) is not None and rule.reason not in reasons:
            bad(f"{path}.reason: {rule.reason!r} is not in drop_reasons")
        if isinstance(rule, Subsample) and rule.of not in fields:
            bad(f"{path}.of: unknown unit field {rule.of!r}")
        if isinstance(rule, Subsample) and k != len(units.drop_rules) - 1:
            bad(f"{path}: subsample must be the last drop rule")
    return problems + _feature_problems(spec, fields)


def unit_fields(spec: AdapterSpec) -> list[str]:
    """The unit fields an adapter's records carry: the counts' unit field and every annotation
    field."""
    counts = spec.inputs.counts
    return [counts.unit_field] + [f for a in spec.inputs.annotations or () for f in a.fields]


def _feature_problems(spec: Any, fields: Collection[str] | None) -> list[str]:
    """V-04 of the features, catalog and analysis defaults of an adapter (v1) or a feature
    spec; `fields`: the unit fields there are (None: unknown, not checked)."""
    problems: list[str] = []
    bad = problems.append
    seen: dict[str, FeatureDecl] = {}
    for k, f in enumerate(spec.features):
        path = f"features[{k}]"
        if f.name in seen:
            bad(f"{path}.name: feature {f.name!r} is declared twice")
        src, enc = f.source, f.encode
        if f.role == "stratum" and (not isinstance(enc, Categorical) or f.crossed):
            bad(f"{path}: a stratum must be categorical, not crossed")
        if isinstance(src, PositionIndex) and not (
                not f.crossed and type(enc) is Categorical and enc.levels is None):
            bad(f"{path}: a position_index feature is not crossed and encoded as categorical "
                "without levels (they are derived)")
        if isinstance(src, Window) and not (
                f.crossed and type(enc) is MultiCategorical and enc.levels is None):
            bad(f"{path}: a window feature is crossed and encoded as multi_categorical "
                "without levels (they are derived)")
        if isinstance(src, Window) and fields is not None and src.of not in fields:
            bad(f"{path}.source.window.of: unknown unit field {src.of!r}")
        if isinstance(src, FeatureHook) and isinstance(enc, Categorical | MultiCategorical) and (
                enc.levels is None):
            bad(f"{path}.encode: levels is required for a starlark feature")
        if isinstance(src, Learned):
            if not (f.role == "hypothesis" and f.crossed and f.when is None
                    and enc == Continuous(standardize=True)):
                bad(f"{path}: a learned feature is a crossed hypothesis without `when`, encoded "
                    "as continuous with standardize true")
            if src.file != f"learned/{f.name}.json":
                bad(f"{path}.source.learned.file: must be learned/{f.name}.json")
            if fields is not None and src.of not in fields:
                bad(f"{path}.source.learned.of: unknown unit field {src.of!r}")
        if isinstance(src, Permute):
            of = seen.get(src.of)
            if of is not None and isinstance(of.source, Learned):
                bad(f"{path}.source.permute.of: {src.of!r} is a learned feature")
            elif of is None or not of.unit_level:
                bad(f"{path}.source.permute.of: {src.of!r} is not an earlier unit-level "
                    "(crossed) feature")
            elif of.encode != enc or not f.crossed:
                bad(f"{path}: a permuted feature is crossed and encoded as {src.of!r}")
            elif of.when != f.when:
                bad(f"{path}.when: a permuted feature has the `when` of {src.of!r}")
        if f.when is not None and f.role != "hypothesis":
            bad(f"{path}.when: only a hypothesis may be conditional")
        if f.roles is not None and (f.role == "stratum" or f.role not in f.roles):
            bad(f"{path}.roles: a {f.role} lists its own role"
                if f.role != "stratum" else f"{path}.roles: a stratum has no roles")
        seen.setdefault(f.name, f)

    def role_of(name: str) -> str | None:
        return seen[name].role if name in seen else None

    names = [c.name for c in spec.catalog]
    for k, c in enumerate(spec.catalog):
        path = f"catalog[{k}]"
        if names.index(c.name) != k:
            bad(f"{path}.name: {c.name!r} is declared twice")
        for comp in c.components:
            if role_of(comp) != "hypothesis":
                bad(f"{path}.components: {comp!r} is not a hypothesis feature")
            elif isinstance(c.plant, TrendPlant) and not seen[comp].crossed:
                bad(f"{path}.plant: the trend plant needs crossed components, {comp!r} is not")
        for extra in c.extra_baseline or ():
            if role_of(extra) not in ("covariate", "hypothesis"):
                bad(f"{path}.extra_baseline: {extra!r} is not a feature")
        if c.stratum is not None and role_of(c.stratum) != "stratum":
            bad(f"{path}.stratum: {c.stratum!r} is not a stratum feature")
    analysis = spec.analysis_defaults or {}
    for name in analysis.get("baseline_covariates", ()) or ():
        if role_of(name) not in ("covariate", "hypothesis"):
            bad(f"analysis_defaults.baseline_covariates: {name!r} is not a feature")
    stratum = analysis.get("strata")
    if stratum is not None and role_of(stratum) != "stratum":
        bad(f"analysis_defaults.strata: {stratum!r} is not a stratum feature")
    return problems


def _featurespec_problems(fs: FeatureSpecDecl, param_refs: Sequence[tuple[str, str, tuple]],
                          adapter: AdapterSpec | Mapping[str, Any] | None) -> list[str]:
    """V-04 of a feature spec. The params a reference may name are the adapter's loader
    params and the spec's own (a feature param may not repeat a loader param); the unit fields
    are the adapter's. `adapter`: its AdapterSpec, a built-in adapter's param defaults (types
    and fields unknown, not checked), or None (only the spec's own params are known)."""
    problems: list[str] = []
    bad = problems.append
    if isinstance(adapter, AdapterSpec):
        loader: dict[str, Any] = dict(adapter.param_decls)
        fields: list[str] | None = unit_fields(adapter)
    else:
        loader, fields = dict.fromkeys(adapter or {}), None
    for name in fs.param_decls:
        if name in loader:
            bad(f"params.{name}: the adapter has a loader param of this name")
    params = {**loader, **fs.param_decls}
    for path, name, types in param_refs:
        if name not in params:
            bad(f"{path}: unknown param {name!r}")
        elif params[name] is not None and params[name].type not in types:
            bad(f"{path}: param {name!r} has type {params[name].type}, not "
                f"{' or '.join(types)}")
    return problems + _feature_problems(fs, fields)


# --- The fast checks ---------------------------------------------------------------------------

def parse(data: Any, *, reserved: Collection[str] = ()) -> AdapterSpec:
    """The AdapterSpec of YAML data; SpecError listing every problem of V-02 and V-03, then of
    V-04 (the reference checks need a spec that parsed). `reserved`: the names of the built-in
    adapters."""
    parser = _Parser()
    spec = parser.spec(data)
    if spec is None:
        raise SpecError(parser.problems)
    problems = _reference_problems(spec, parser.param_refs, reserved)
    if problems:
        raise SpecError(problems)
    return spec


def check(text: str, *, logic_files: Collection[str] | None = None,
          reserved: Collection[str] = ()) -> AdapterSpec:
    """V-01 to V-05 on the text of `adapter.yaml`. `logic_files`: the `.star` names present
    under logic/ (V-05 is skipped when None)."""
    spec = parse(load_yaml(text), reserved=reserved)
    _logic_problems(spec, logic_files)
    return spec


def _logic_problems(spec: Any, logic_files: Collection[str] | None) -> None:
    if logic_files is not None:
        missing = [f"logic[{k}]: logic/{name} does not exist"
                   for k, name in enumerate(spec.logic_files) if name not in logic_files]
        if missing:
            raise SpecError(missing)


def parse_featurespec(data: Any, adapter: AdapterSpec | Mapping[str, Any] | None = None, *,
                      references: bool = True) -> FeatureSpecDecl:
    """The FeatureSpecDecl of featurespec.yaml data; SpecError listing every problem of V-02
    and V-03, then of V-04 against `adapter` (see `_featurespec_problems`; skipped without
    `references`)."""
    parser = _Parser(featurespec=True)
    fs = parser.featurespec(data)
    if fs is None:
        raise SpecError(parser.problems)
    if not references:
        return fs
    problems = _featurespec_problems(fs, parser.param_refs, adapter)
    if problems:
        raise SpecError(problems)
    return fs


def check_featurespec(text: str, *, logic_files: Collection[str] | None = None,
                      adapter: AdapterSpec | Mapping[str, Any] | None = None
                      ) -> FeatureSpecDecl:
    """V-01 to V-05 on the text of `featurespec.yaml`; V-04 resolves references against the
    adapter (see `parse_featurespec`)."""
    fs = parse_featurespec(load_yaml(text), adapter)
    _logic_problems(fs, logic_files)
    return fs
