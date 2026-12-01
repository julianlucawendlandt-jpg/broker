"""Analysis service: a local HTTP API over the data module and the core (docs/API_SPEC_CHANGES.md).

The service adds no statistics: every number comes from `core.planner.run` and every table row
from `data.export` / `data.qc`.

Uploaded and pulled files persist (docs/STORAGE.md): each upload or API pull becomes an
immutable snapshot, its files stored once under their digest in DATA_ROOT and listed in
PostgreSQL with the sources and pulls. Datasets and runs still do not persist: they live in
memory, and after a restart a client registers a snapshot again (normally a build-cache hit).

Modules are layered; each imports only from layers at or below its own:

    0 models, config, errors
    1 convert, registry, secrets
    2 runner, jobs, snapshots, pulls, janitor
    3 runtime, app
    4 openapi, tools, __main__
"""
__version__ = "0.3.0"
