"""Shared infrastructure for the VCC 2025 recoverability analysis.

Nothing in this package knows about a single phase: it reads the h5ad, holds the cell index,
splits cells, and hands complete pseudo-submissions to the official scorer. Every decision that
maps the Virtual Cell Challenge onto the recoverability framework lives in the phase packages
(`phase0_contract`, `phase1_ceiling`, `phase2_attribution`, `phase3_rescoring`, `gates`).

Modules are layered; each imports only from layers below it:

    0  errors
    1  seeds, tables, stats, manifest, checkpoint, parallel
    2  adata, index, splits, pseudobulk
    3  scorer, arena

The recoverability framework (`core`, `evalcore`) is imported, never modified. What is taken
from it, and what had to be written here instead, is listed at the top of `stats`.

The one hard rule of this package: `scorer` is the only module that produces a metric value,
and it only ever asks the pinned official `cell-eval` for one.
"""
__version__ = "1.0.0"
