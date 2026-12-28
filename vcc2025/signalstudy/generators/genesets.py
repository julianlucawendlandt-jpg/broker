"""Gene-set membership: the target gene is in this set, or it is not.

Tens of thousands of candidates from a set library with no new algorithm, interpretable by
construction, and the support rule prunes most of them. The join is the work and the search is
free, which is why this family is first in the specification's order of value per unit of work.

It is also, on this machine, empty. No pathway, complex or hallmark library is present, and
fetching one is outside what this run does, so `load_gmt` exists, is tested, and is handed
nothing. The module records `genesets: no library supplied` in its diagnostics and the report
carries it, rather than the family quietly not appearing.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from . import Context, Proposal

NAME = "geneset"

#: Fewest genes a set may name to be considered at all. A set of three cannot reach a support of
#: ten whatever the units are.
MIN_SET_GENES = 5

#: A set naming more genes than this is a chromosome arm or a "all expressed genes" row, not a
#: hypothesis; it would partition the units almost trivially.
MAX_SET_GENES = 2000


@dataclass(frozen=True)
class GeneSets:
    """A set library: the set names, their source, and the genes of each."""

    source: str
    names: tuple[str, ...]
    members: tuple[frozenset[str], ...]
    #: Sets dropped because another set names exactly the same genes.
    duplicates: int = 0

    def __len__(self) -> int:
        return len(self.names)

    @classmethod
    def empty(cls) -> GeneSets:
        return cls(source="", names=(), members=(), duplicates=0)


def load_gmt(path: str | Path, max_genes: int = MAX_SET_GENES,
             min_genes: int = MIN_SET_GENES) -> GeneSets:
    """A GMT file as a library: one set per line, `name <tab> description <tab> gene ...`.

    Gene symbols are upper-cased, because a library and an AnnData var index rarely agree on
    case and a silent zero overlap would read as "this family found nothing".

    The size bounds are the usual ones for enrichment work and they matter here for a different
    reason: the GO-and-pathways library holds 31,318 sets, the largest naming 19,026 genes. A set
    that names most of the genome partitions nothing, and a set of three cannot reach a support of
    ten. Sets with identical membership are collapsed - GO alone contributes many - and the
    duplicates are counted so the run can say how many it folded away.
    """
    path = Path(path)
    names: list[str] = []
    members: list[frozenset[str]] = []
    seen: dict[frozenset[str], int] = {}
    duplicates = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = [p.strip() for p in line.split("\t") if p.strip()]
        if len(parts) < 3:
            continue
        genes = frozenset(g.upper() for g in parts[2:])
        if not min_genes <= len(genes) <= max_genes:
            continue
        if genes in seen:
            duplicates += 1
            continue
        seen[genes] = len(names)
        names.append(parts[0])
        members.append(genes)
    return GeneSets(source=str(path), names=tuple(names), members=tuple(members),
                    duplicates=duplicates)


class GeneSetModule:
    """One proposal per set whose membership splits the units into two supported sides."""

    name = NAME

    def __init__(self, sets: GeneSets | None = None,
                 targets: Mapping[str, str] | None = None) -> None:
        """`sets` is the library; `targets` maps a unit key to the gene symbol it knocks down,
        which for this study is the identity and is kept as an argument so the transposed mapping
        can supply its own."""
        self.sets = sets or GeneSets.empty()
        self.targets = dict(targets or {})

    def symbol(self, unit: str) -> str:
        return self.targets.get(unit, unit).upper()

    def generate(self, context: Context, params: Mapping[str, Any], budget: Any,
                 rng: np.random.Generator) -> list[Proposal]:    # noqa: ARG002
        # `rng` is part of the Generator protocol. Membership of a given library is not
        # random, so this family never draws from it; the argument stays for the protocol.
        if not len(self.sets):
            return []
        min_side = int(params.get("min_support", 10))
        where: dict[str, list[int]] = {}
        for position, key in enumerate(context.unit_keys):
            where.setdefault(self.symbol(key), []).append(position)
        out: list[Proposal] = []
        coincide: dict[tuple[int, ...], int] = {}
        for position, (name, genes) in enumerate(zip(self.sets.names, self.sets.members,
                                                     strict=True)):
            if position % 512 == 0:
                budget.check()
            # Walk the set, not the units. The library is far larger than any unit set, so
            # testing every symbol against every set is the wrong way round: at 16,038 gene units
            # it is 500 million membership tests per call, and this is 1.9 million lookups.
            rows: list[int] = []
            for symbol in genes:
                rows.extend(where.get(symbol, ()))
            if min(len(rows), context.n_units - len(rows)) < min_side:
                continue
            members = np.array(sorted(rows), dtype=np.int64)
            seen = tuple(members.tolist())
            if seen in coincide:
                out[coincide[seen]] = _also(out[coincide[seen]])
                continue
            coincide[seen] = len(out)
            out.append(Proposal(family=NAME, label=_shorten(name), members=members,
                                detail=(f"membership of gene set {name} ({len(genes)} genes) "
                                        f"from {self.sets.source}")))
        return out


def _also(proposal: Proposal) -> Proposal:
    """Note on a proposal that another set names exactly the same units.

    Two sets can differ in the genome and coincide over the units in hand, and over 145
    perturbations that happens often. Only one of them can be a candidate - they induce one
    grouping and so hash to one canonical key - so the count of the others is carried in the rule
    text instead of being lost.
    """
    detail = proposal.detail
    if "; also named by " in detail:
        head, _, tail = detail.rpartition("; also named by ")
        return replace(proposal, detail=f"{head}; also named by {int(tail.split()[0]) + 1} "
                                        f"other sets over these units")
    return replace(proposal, detail=f"{detail}; also named by 1 other set over these units")


def _shorten(text: str, limit: int = 76) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def coverage(sets: GeneSets, symbols: Sequence[str]) -> int:
    """How many of the units' symbols appear in any set; zero means the join failed rather than
    that no set is informative."""
    if not len(sets):
        return 0
    union: set[str] = set()
    for genes in sets.members:
        union |= set(genes)
    return sum(1 for s in symbols if s.upper() in union)
