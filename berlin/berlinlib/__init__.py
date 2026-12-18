"""Shared, use-case-agnostic infrastructure for the Berlin open-data use cases.

Nothing in this package knows about a single use case: it reads files, computes calendars and
sun positions, and turns long count records into the core's `ReplicatedCounts`. Every decision
that maps a Berlin dataset onto the recoverability framework lives in the use case's own
package (`uc1_radverkehr`, `uc2_feuerwehr`, ...).

Modules are layered; each imports only from layers below it:

    0 errors
    1 cache, tables, calendar_de, solar, timeaxis
    2 dwd, geo
    3 panel
    4 verdicts, report

The recoverability core (`core`) and the evaluation core (`evalcore`) are imported, never
modified: `panel` builds the core's input types and `report` renders its result types.
"""
__version__ = "1.0.0"
