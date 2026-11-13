"""Analysis service: a local HTTP API over the data module and the core (docs/API_SPEC_CHANGES.md).

The service adds no statistics: every number comes from `core.planner.run` and every table row
from `data.export` / `data.qc`. Nothing persists; datasets, runs and uploads live in memory or in
a temporary workspace folder.

Modules are layered; each imports only from layers below it:

    0 models, config, errors
    1 convert, registry
    2 runner, jobs
    3 app
    4 openapi, __main__
"""
__version__ = "0.2.0"
