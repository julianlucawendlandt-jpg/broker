"""Layer 6: the discovery module.

One module returns the pre-registered candidates and the discovered ones in one `CandidateSet`,
as the specification requires, so that the orchestrator screens, de-duplicates and ranks them
together. Provenance lives in the key prefix: `hand:<attribute>` and `disc:<family>:<digest>`.
The digest is a content hash of the member set, which is what makes a discovered candidate's key
reproducible for the exact same partition and different for any other.

Three rules this module keeps, each of which the run would otherwise get wrong:

* **A pre-registered candidate is emitted unconditionally.** It is not subject to the minimum
  gain and not dropped by the module's own redundancy walk. A frozen list whose members
  disappear when they score badly is not a frozen list, and "this property carries no signal" is
  a result. Two pre-registered candidates that duplicate each other both reach the orchestrator,
  which records the second as REDUNDANT against the first.
* **A discovered candidate that duplicates a pre-registered one is dropped here.** The
  orchestrator's walk ranks by score and breaks ties by key, and `disc:` sorts before `hand:`,
  so leaving it to the orchestrator would discard the pre-registered candidate and keep the
  rediscovery of it. The module's walk offers the pre-registered candidates first, which is the
  only place the preference can be expressed.
* **The grouping scored is the artifact's own values.** Never the generator's member array: the
  artifact is what the orchestrator screens and correlates, so it has to be what the score was
  computed on. `grouping.labels_for` is the single door.

`merge` matches candidates across strength subsamples by overlap of their member sets rather
than by key equality, because a cluster, a factor band or a subgroup re-derived on a different
set of units is the same candidate with a different member set and therefore a different
content-addressed key. Without it every discovered family would measure strength 0 and be marked
WEAK while being perfectly stable.
"""
from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from core.types import content_hash
from data.adapters.utils.discovery import (
    Budget,
    Candidate,
    CandidateSet,
    DiscoveryData,
    DiscoveryModuleInfo,
    MergedCandidate,
    RedundancyFilter,
    redundancy_order,
)
from data.discovery.patterns import schema_property

from . import attributes as pre
from . import grouping
from .encoding import Layout
from .errors import EncodingError
from .generators import Context, Generator, Proposal
from .generators.clusters import ClusterModule, Embedding
from .generators.factorisation import FactorisationModule
from .generators.genesets import GeneSetModule, GeneSets
from .generators.subgroups import SubgroupModule

NAME, VERSION = "vcc_signal", "0.1.0"
HAND_PREFIX, DISC_PREFIX = "hand:", "disc:"

PARAMS_SCHEMA: Mapping[str, Any] = {"type": "object", "additionalProperties": False, "properties": {
    "min_support": schema_property("integer", "Fewest units a group may hold", minimum=1,
                                   maximum=10_000),
    "min_gain": schema_property("number", "Smallest gain per read (nats) a discovered candidate "
                                "needs, exclusive", minimum=0.0, maximum=1.0),
    "dedupe_rho": schema_property("number", "A discovered candidate correlating above this "
                                  "|Spearman rho| with a kept one is not returned", minimum=0.5,
                                  maximum=1.0),
    "subgroup_depth": schema_property("integer", "Conditions a conjunction may hold; 0 turns "
                                      "subgroup discovery off", minimum=0, maximum=3),
    "subgroup_beam": schema_property("integer", "Conjunctions carried to the next depth",
                                     minimum=1, maximum=400),
    "n_components": schema_property("integer", "Factorisation components; 0 turns "
                                    "factorisation off", minimum=0, maximum=32),
    "component_bands": schema_property("integer", "Quantile bands per component", minimum=2,
                                       maximum=10),
    "factor_genes": schema_property("integer", "Most abundant bins the factorisation is fitted "
                                    "on", minimum=50, maximum=50_000),
    "cluster_k": schema_property("integer", "Largest k tried when clustering an embedding",
                                 minimum=2, maximum=32),
    "merge_jaccard": schema_property("number", "Overlap at or above which two discovered "
                                     "candidates are the same for strength", minimum=0.5,
                                     maximum=1.0),
}}

DEFAULTS: Mapping[str, Any] = {
    "min_support": pre.MIN_SUPPORT, "min_gain": 0.0, "dedupe_rho": 0.95,
    "subgroup_depth": 3, "subgroup_beam": 24, "n_components": 6, "component_bands": 4,
    "factor_genes": 2000, "cluster_k": 6, "merge_jaccard": 0.8,
}

DESCRIPTION = ("Properties of the knocked-down gene as groupings of perturbations: the "
               "pre-registered attribute list and the subgroup, factorisation, gene-set and "
               "embedding-cluster families, scored by the cross-replicate gain per read.")
SCORE_DESCRIPTION = "Cross-replicate gain per read (nats) of this grouping over the pooled baseline"


class SignalModule:
    """The study's `DiscoveryModule`.

    The layout, the gene sets and the embedding are constructor arguments rather than params,
    because the params schema the framework checks admits only numbers, booleans and enumerated
    strings, and because all three are inputs to the run rather than knobs on it. They are
    recorded in the run's provenance by the manifest, not by the params.
    """

    def __init__(self, layout: Layout, *, gene_sets: GeneSets | None = None,
                 embedding: Embedding | None = None,
                 targets: Mapping[str, str] | None = None) -> None:
        self.info = DiscoveryModuleInfo(
            name=NAME, version=VERSION, uses_profiles=True,
            artifact_kinds=frozenset({"kmer_set"}), params_schema=PARAMS_SCHEMA,
            defaults=DEFAULTS, description=DESCRIPTION, score_description=SCORE_DESCRIPTION)
        self.layout = layout
        self.gene_sets = gene_sets or GeneSets.empty()
        self.embedding = embedding or Embedding.empty()
        self.generators: tuple[Generator, ...] = (
            SubgroupModule(), FactorisationModule(),
            GeneSetModule(self.gene_sets, targets), ClusterModule(self.embedding))
        #: How each emitted candidate's grouping was built, by key. `Candidate` has no field
        #: for it and the run folder is written by the orchestrator, so the run's rule texts
        #: would otherwise be lost; `run` persists this alongside the run as the provenance of
        #: the discovered candidates. A reused run never calls `extract`, so it stays empty and
        #: the report falls back to the family and the member count.
        self.details: dict[str, str] = {}
        #: Each discovered candidate's member set, as unit keys. `merge` compares member sets
        #: tens of thousands of times per step, and deriving them from barcodes on every
        #: comparison is quadratic in the units: at 16,000 gene units it was the whole cost of
        #: the run.
        self._members: dict[str, frozenset[str]] = {}
        #: The unit universe each emitted key was derived from, so `merge` can compare two
        #: member sets on the units both subsamples held rather than penalising a candidate for
        #: the units the subsample never saw.
        self._universe: dict[str, frozenset[str]] = {}

    # --- extract -------------------------------------------------------------------------

    def extract(self, data: DiscoveryData, params: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> CandidateSet:
        started = time.monotonic()
        settings = {**DEFAULTS, **params}
        context = self._context(data)
        hand = self._hand(context)
        proposals, per_family = self._propose(context, settings, budget, rng)
        found = self._score(context, proposals, settings)
        kept = self._select(hand, found, context, settings, budget, rng)
        universe = frozenset(context.unit_keys)
        for candidate in kept:
            self._universe.setdefault(candidate.canonical_key, universe)
            if not candidate.canonical_key.startswith(HAND_PREFIX):
                self._members.setdefault(candidate.canonical_key, self.layout.keys_of(
                    self.layout.barcode.members_of(candidate.artifact)))
        return CandidateSet(tuple(kept), {
            "n_units": context.n_units, "n_bins": context.n_bins,
            "n_hand": len(hand), "n_proposed": len(proposals), "n_scored": len(found),
            "n_returned": len(kept), "n_unnameable": getattr(self, "_skipped", 0),
            "n_duplicate_groupings": getattr(self, "_collided", 0),
            "n_set_duplicates": self.gene_sets.duplicates,
            **{f"n_{family}": count for family, count in per_family.items()},
            "gene_sets": self.gene_sets.source or "no library supplied",
            "embedding": self.embedding.source or "no embedding supplied",
            "seconds": round(time.monotonic() - started, 3)})

    def _context(self, data: DiscoveryData) -> Context:
        if data.counts is None:
            raise ValueError("this module needs the profiles; it cannot run blind")
        sequences = tuple(data.sequences)
        levels = {f.name: self.layout.levels_of(f.name, sequences)
                  for f in self.layout.fields}
        return Context(unit_keys=tuple(str(k) for k in data.unit_keys), sequences=sequences,
                       layout=self.layout, counts=np.asarray(data.counts, dtype=np.int64),
                       levels=levels)

    def _hand(self, context: Context) -> list[Candidate]:
        """One candidate per encoded attribute, emitted whatever it scores."""
        out = []
        for field in self.layout.fields:
            artifact = field.artifact
            labels = grouping.labels_for(artifact, context.sequences, self.layout.alphabet)
            result = grouping.gain(context.counts, labels)
            sizes = grouping.group_sizes(labels)
            key = f"{HAND_PREFIX}{field.name}"
            self.details.setdefault(key, _field_detail(field))
            out.append(Candidate(
                canonical_key=key, artifact=artifact,
                label=_shorten(f"{field.name} ({len(sizes)} groups)"),
                score=_finite(result.gain_per_read),
                support=int(sum(size for label, size in sizes.items() if label > 0))))
        return out

    def _propose(self, context: Context, settings: Mapping[str, Any], budget: Budget,
                 rng: np.random.Generator) -> tuple[list[Proposal], dict[str, int]]:
        proposals: list[Proposal] = []
        per_family: dict[str, int] = {}
        for generator in self.generators:
            budget.check()
            found = generator.generate(context, settings, budget, rng)
            per_family[generator.name] = len(found)
            proposals += found
        return proposals, per_family

    def _score(self, context: Context, proposals: Sequence[Proposal],
               settings: Mapping[str, Any]) -> list[tuple[Proposal, Candidate, np.ndarray]]:
        """(proposal, candidate, the artifact's values) for every proposal whose partition is
        supported, scored in one batched call."""
        min_support = int(settings["min_support"])
        viable = [p for p in proposals
                  if min(len(p.members), context.n_units - len(p.members)) >= min_support]
        if not viable:
            return []
        artifacts, scored, skipped = [], [], 0
        for proposal in viable:
            try:
                artifacts.append(self._artifact(context, proposal))
            except EncodingError:
                skipped += 1           # a partition too large for a kmer_set to name
                continue
            scored.append(proposal)
        self._skipped = skipped
        if not artifacts:
            return []
        viable = scored
        values = self._barcode_values(context, artifacts)
        labels = np.stack([grouping.labels_of(row) for row in values])
        gains = grouping.batch_gain(context.counts, labels.astype(np.float64))
        out: list[tuple[Proposal, Candidate, np.ndarray]] = []
        taken: set[str] = set()
        collided = 0
        for proposal, artifact, row, label, score in zip(viable, artifacts, values, labels,
                                                          gains, strict=True):
            sizes = grouping.group_sizes(label)
            key = self._key(proposal, artifact)
            if key in taken:
                # EC-01 forbids two candidates sharing a canonical key, and the key is a content
                # hash of the member set, so two proposals that induce the same grouping are one
                # candidate. Families collide across each other as well as within: a gene set and
                # a conjunction can name the same units. The first in proposal order wins, which
                # is deterministic because the generators run in a fixed order, and the rule text
                # of the one that won is the one already recorded.
                collided += 1
                continue
            taken.add(key)
            self.details.setdefault(key, proposal.detail)
            out.append((proposal,
                        Candidate(canonical_key=key, artifact=artifact,
                                  label=_shorten(f"{proposal.family}: {proposal.label}"),
                                  score=_finite(score), support=int(sizes.get(1, 0))),
                        row))
        self._collided = collided
        return out

    def _barcode_values(self, context: Context, artifacts: Sequence[Mapping[str, Any]]
                        ) -> np.ndarray:
        """Every discovered artifact's values, taken from the units' codes.

        The first artifact is also scored the orchestrator's way, through `score_artifact`, and
        the two must agree exactly. That check is what lets the rest of the call take the
        shortcut: if the barcode slot were ever misplaced, the shortcut and the orchestrator
        would disagree about every candidate and the run would be ranked on one thing and
        screened on another.
        """
        codes = self.layout.barcode.codes_in(context.sequences)
        out = np.stack([self.layout.barcode.values(codes, a) for a in artifacts])
        slow = grouping.values_of(artifacts[0], context.sequences, self.layout.alphabet)
        if not np.array_equal(out[0], slow):
            raise EncodingError("a barcode artifact's values do not match score_artifact's; the "
                                "barcode slot and the artifact's window have come apart")
        return out

    def _artifact(self, context: Context, proposal: Proposal) -> dict[str, Any]:
        """The proposal's member set as a barcode artifact, naming the smaller side.

        Naming the smaller side makes the artifact canonical for the partition rather than for
        the generator's choice of which side to call "in", so two families that find the same
        split produce the same member set and the redundancy walk can see that they did.
        """
        inside = {int(m) for m in proposal.members}
        outside = set(range(context.n_units)) - inside
        chosen = inside if len(inside) <= len(outside) else outside
        keys = [context.unit_keys[j] for j in sorted(chosen)]
        return self.layout.barcode.artifact(self.layout.codes_of(keys))

    def _key(self, proposal: Proposal, artifact: Mapping[str, Any]) -> str:
        members = sorted(self.layout.barcode.members_of(artifact))
        return f"{DISC_PREFIX}{proposal.family}:{content_hash(members)[:16]}"

    def _select(self, hand: Sequence[Candidate],
                found: Sequence[tuple[Proposal, Candidate, np.ndarray]], context: Context,
                settings: Mapping[str, Any], budget: Budget,
                rng: np.random.Generator) -> list[Candidate]:
        """The returned set: every pre-registered candidate, then the discovered ones that clear
        the minimum gain and duplicate neither a pre-registered candidate nor a better
        discovered one, up to the budget's cap."""
        walk = RedundancyFilter(context.n_units, float(settings["dedupe_rho"]), rng)
        for candidate in hand:
            walk.offer(candidate.canonical_key,
                       grouping.values_of(candidate.artifact, context.sequences,
                                          self.layout.alphabet))
        kept = list(hand)
        positive = [(c, v) for _, c, v in found if c.score > float(settings["min_gain"])]
        order = redundancy_order([c.score for c, _ in positive],
                                 [c.canonical_key for c, _ in positive])
        for step, j in enumerate(order):
            if len(kept) >= budget.max_candidates:
                break
            if step % 256 == 0:
                budget.check()
            candidate, values = positive[j]
            if walk.offer(candidate.canonical_key, values).kept:
                kept.append(candidate)
        return kept

    # --- merge ---------------------------------------------------------------------------

    def merge(self, sets: Sequence[CandidateSet]) -> list[MergedCandidate]:
        """Group the candidates of several sets into one entry per candidate.

        Exact key equality first, which is all a pre-registered candidate needs. Then, for the
        discovered ones, greedy matching by Jaccard overlap of member sets restricted to the
        units both sides were derived from, best overlap first, each candidate used once. A
        family never matches another family: two different rules that happen to carve out the
        same perturbations are two findings, not one.
        """
        threshold = float(DEFAULTS["merge_jaccard"])
        by_key: dict[str, dict[int, Candidate]] = {}
        labels: dict[str, str] = {}
        leftover: list[tuple[int, Candidate]] = []
        for index, candidate_set in enumerate(sets):
            for candidate in candidate_set.candidates:
                if candidate.canonical_key.startswith(HAND_PREFIX):
                    by_key.setdefault(candidate.canonical_key, {}).setdefault(index, candidate)
                    labels.setdefault(candidate.canonical_key, candidate.label)
                else:
                    leftover.append((index, candidate))
        for key, index, candidate in self._matched(leftover, threshold):
            by_key.setdefault(key, {}).setdefault(index, candidate)
            labels.setdefault(key, candidate.label)
        return [MergedCandidate(canonical_key=key, label=labels[key],
                                found_in=tuple(sorted(members)), members=dict(members))
                for key, members in by_key.items()]

    def _matched(self, leftover: Sequence[tuple[int, Candidate]], threshold: float
                 ) -> list[tuple[str, int, Candidate]]:
        """(the key the candidate is grouped under, its set, the candidate) for every discovered
        candidate.

        Matching is against the **reference set only**, which is set 0. `measure_strength` asks
        one question of the merge - for each candidate of the reference set, how many of the
        subsample sets contain it - and reads only `members[0]`, so a group that holds no
        reference candidate can never affect a strength. Comparing the subsample sets with each
        other as well is therefore work whose result is discarded, and it is quadratic: at 16,000
        gene units it turned one step into seven minutes of set arithmetic. Candidates that match
        no reference stand alone, which keeps EC-07 satisfied and costs nothing.

        Within one subsample set the assignment is one-to-one and greedy by overlap, because
        EC-07 allows a group at most one member from each set.
        """
        by_set: dict[int, list[Candidate]] = {}
        for index, candidate in leftover:
            by_set.setdefault(index, []).append(candidate)
        reference = sorted(by_set.pop(0, []), key=lambda c: c.canonical_key)
        out = [(c.canonical_key, 0, c) for c in reference]
        if not reference:
            return out + [(c.canonical_key, j, c) for j, found in sorted(by_set.items())
                          for c in found]
        base = self._universe_of(reference[0])
        for index, found in sorted(by_set.items()):
            out += self._match_set(index, sorted(found, key=lambda c: c.canonical_key),
                                   reference, base, threshold)
        return out

    def _match_set(self, index: int, found: Sequence[Candidate],
                   reference: Sequence[Candidate], base: frozenset[str],
                   threshold: float) -> list[tuple[str, int, Candidate]]:
        """One subsample set's candidates assigned to reference candidates of the same family."""
        universe = self._universe_of(found[0]) if found else frozenset()
        within = (base & universe) if (base and universe) else None
        refs = [(c.canonical_key, _family_of(c.canonical_key),
                 self._restrict(self._members_of(c), within)) for c in reference]
        scored: list[tuple[float, str, int, int]] = []
        for position, candidate in enumerate(found):
            members = self._restrict(self._members_of(candidate), within)
            family = _family_of(candidate.canonical_key)
            for at, (key, ref_family, ref_members) in enumerate(refs):
                if ref_family != family:
                    continue
                overlap = _jaccard(members, ref_members)
                if overlap >= threshold:
                    scored.append((-overlap, key, position, at))
        taken_ref: set[int] = set()
        taken: set[int] = set()
        out: list[tuple[str, int, Candidate]] = []
        for _, key, position, at in sorted(scored):
            if position in taken or at in taken_ref:
                continue
            taken.add(position)
            taken_ref.add(at)
            out.append((key, index, found[position]))
        out += [(c.canonical_key, index, c) for position, c in enumerate(found)
                if position not in taken]
        return out

    def _members_of(self, candidate: Candidate) -> frozenset[str]:
        """A discovered candidate's member set as unit keys, from the cache this module filled
        when it emitted the candidate, else decoded from its artifact."""
        found = self._members.get(candidate.canonical_key)
        if found is None:
            found = self.layout.keys_of(self.layout.barcode.members_of(candidate.artifact))
            self._members[candidate.canonical_key] = found
        return found

    def _universe_of(self, candidate: Candidate) -> frozenset[str]:
        return self._universe.get(candidate.canonical_key, frozenset())

    @staticmethod
    def _restrict(members: frozenset[str], within: frozenset[str] | None) -> frozenset[str]:
        return members if within is None else members & within


def _field_detail(field: Any) -> str:
    """How a pre-registered candidate's grouping was built, for the report."""
    if field.kind == "quantile":
        cuts = ", ".join(f"{c:.6g}" for c in field.cut_points)
        return (f"{field.levels} quantile groups of {field.name}, upper cut points [{cuts}], "
                f"sizes {list(field.group_sizes)}")
    if field.kind == "categorical":
        return (f"{field.levels} unordered levels of {field.name} "
                f"({', '.join(field.level_labels)}), sizes {list(field.group_sizes)}")
    return f"{field.levels} levels of {field.name}, sizes {list(field.group_sizes)}"


def _family_of(key: str) -> str:
    parts = key.split(":")
    return parts[1] if len(parts) > 2 else ""


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    """|A n B| / |A u B| over member sets of unit keys.

    Both sides are restricted to the units the two subsamples share before they get here. That
    restriction is what makes the comparison fair: a candidate derived on 93 of 116 units cannot
    name the 23 it never saw, and judging it against one that could would measure the subsampling
    rather than the rule. It is applied once per set rather than once per comparison, because the
    units a pair of subsamples share do not depend on which candidates are being compared.
    """
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _finite(value: float) -> float:
    """A score the contract accepts: EC-06 requires a finite number, and a grouping that scored
    no reads gives NaN."""
    return float(value) if np.isfinite(value) else 0.0


def _shorten(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"
