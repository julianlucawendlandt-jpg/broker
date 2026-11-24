"""Data module: the two boundaries of the recoverability core (docs/DATA_SPEC_CHANGES.md).

Into the core: a manifest and its files become one validated `core.types.ReplicatedCounts` plus
the `AnalysisSpec`s to run on it, and a plan file becomes a `Scenario` and `PlanSpec`
(experiment planning v1). Out of the core: every `ResultSet` becomes fixed-schema tables and a
run record, every `PlanResult` plan tables and a plan record. The core never imports this
package.

Layers (each imports only from layers below it, and from `core.types` / `core.rng`):

    0 contracts
    1 manifest, counts, featurekit, qc
    2 adapters.base, adapters.ribo, adapters.mpra, adapters.utils (stored-adapter specs,
      definitions, the Starlark runtime), adapters.load (stored adapters: SpecAdapter and
      the repository)
    3 assemble, conformance
    4 specs, plans, adapters.build (drafts, validation, previews, publishing)
    5 export
    6 store, pipeline (the only module that calls `core.planner.run`), plan (the only module
      that calls `core.prospective`)

The n8n connector (`data.n8n`, docs/EVAL_CORE.md) feeds the evaluation core (`evalcore`)
instead of the recoverability core: n8n.mapping and n8n.fetch (1), n8n.build (3), n8n.export
(5), n8n.__main__ (6).

`features.py` and `synthetic.py` are legacy modules kept only for the parity test DA-03.
"""
__version__ = "0.1.0"
