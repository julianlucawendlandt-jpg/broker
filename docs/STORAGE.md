# Persistent storage: operating the service

The analysis service keeps every file it receives. An upload or an API pull becomes a
**snapshot**: a set of files with `manifest.toml` at its root, immutable once committed. A
dataset is built from a copy of a committed snapshot. This document is for whoever runs the
service; the API changes are in `API_SPEC_CHANGES.md` (section F).

What persists and what does not:

| Persists | Does not persist |
| --- | --- |
| snapshots and their files, sources (with their encrypted secrets), pulls | registered datasets, runs and their results, builder jobs |
| published adapters and drafts | |

After a restart the registry is empty. A client registers a snapshot again
(`POST /api/v1/datasets {"snapshot_id": ...}`), which is normally a read of the build cache. A
manifest that does not pin `adapter_version` is built with the newest published version at each
registration; the warning `ADAPTER_VERSION_NOT_PINNED` says so.

## 1. Running it

The service needs PostgreSQL 16 or later and a data folder.

```
docker compose up -d postgres
export DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/statistical
export DATA_ROOT=/srv/statistical          # default: var/ in the repository
export SECRETS_KEY=...                     # optional, see below
cd src && python -m service
```

`--data-root` and `--database-url` override the environment. The database schema is created or
migrated at start. The other settings (`python -m service --help`):

| Flag | Default | |
| --- | --- | --- |
| `--max-snapshot-mb` | 500 | total of one snapshot; also draft fixtures and adapter imports |
| `--max-file-mb` | 500 | one file |
| `--staging-ttl-hours` | 24 | an uncommitted upload expires after this |
| `--gc-interval-minutes` | 15 | period of the janitor |
| `--keep-pull-snapshots` | 5 | committed pull snapshots kept per source |
| `--no-verify-blobs` | off | skip re-hashing files when they are copied for a build |
| `--max-concurrent-pulls` | 2 | |
| `--pull-wall-seconds` | 3600 | time limit of one pull |
| `--pull-max-mb` | 2048 | bytes one pull may fetch, all responses together |
| `--http-timeout-seconds` | 60 | one request |
| `--http-max-response-mb` | 256 | one response |
| `--allow-private-hosts` | off | let sources reach private and loopback addresses (a self-hosted n8n on the local network) |
| `--allow-insecure-http` | off | let sources use `http://`; development only |

**Start-up** happens when the application starts serving (its lifespan), not when it is
created: `create_app()` has no side effects, so `python -m service.openapi` needs neither a
database nor a data root. At start the service checks the data root, takes `DATA_ROOT/.lock`,
empties `tmp/` and `work/`, migrates the database, reads `SECRETS_KEY`, marks pulls and commits
that a previous process left unfinished as failed (`INTERRUPTED`, `COMMIT_INTERRUPTED`), and
starts the janitor. Any failure stops it with a message.

### `SECRETS_KEY`

Source secrets (API keys) are encrypted with this Fernet key before they reach the database,
and never returned by the API. Generate one with

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

and keep it in the environment only, never in a file of the repository. Without it the service
runs, but setting a source's secret fails with 503 `SECRETS_UNAVAILABLE`, and a pull of a
source that has one fails with that code in its `error`. A malformed key stops the start. **Losing the key loses every stored
secret:** set the secrets again with `PATCH /api/v1/sources/{id}`.

Not supported yet: rotating the key (`MultiFernet`), and one secret shared by several sources
(each source stores its own copy).

### Tests

The tests that need the database read `TEST_DATABASE_URL`, a server they may create databases
on, and are skipped without it:

```
docker compose up -d postgres
export TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres
```

## 2. Layout

Everything lives under `DATA_ROOT`, on one filesystem (moves are atomic renames; the service
refuses to start when its folders are on different devices):

```
DATA_ROOT/
  .layout                                    {"layout": 1}; another number refuses to start
  .lock                                      held by the one process using this root
  blobs/<tenant>/<d[0:2]>/<d[2:4]>/<digest>  committed file bytes, read-only, written once
  staging/<snapshot_id>/files/<relpath>      files of a pending upload
  work/<work_id>/<relpath>                   a snapshot copied for one build
  builds/<snapshot_id>/<key>/                build cache of that snapshot
  adapters/                                  adapter home: published adapters and .drafts/
  tmp/                                       temporary files
```

A file is stored once per digest (BLAKE2b-128 of its bytes), however many snapshots hold it. The
database holds the snapshots (with their file lists), the sources and the pulls.

**Moving existing adapters.** The adapter home is `--adapter-home`, else `$ADAPTER_HOME`, else
`DATA_ROOT/adapters`. To keep the adapters of the old default `adapter_store/`, stop the service
and copy the folder, `.drafts/` included, to `DATA_ROOT/adapters/`. The service never moves it
itself.

## 3. Getting data in

- **Upload in one call:** `POST /api/v1/datasets/upload` (multipart, as before) stores, commits
  and registers a snapshot; a failed call leaves nothing behind.
- **File by file:** `POST /api/v1/snapshots`, then `PUT /api/v1/snapshots/{id}/files/{relpath}`
  per file (the body is the file), then `POST /api/v1/snapshots/{id}/commit`, then
  `POST /api/v1/datasets {"snapshot_id": ...}`. The commit loads the manifest on the staged
  files; a refused manifest leaves the snapshot pending, with the problems in its `error`.
  Uncommitted uploads expire after `--staging-ttl-hours`.
- **Pull from an API:** create a source, then start pulls of it (section 4).

Relative paths follow one rule set on every system: `\` is read as `/`; no empty, `.` or `..`
segment, no `:`, no control characters, no segment ending in a space or a dot, at most 255
bytes per segment, 1024 per path and 32 segments; two names that differ only in case cannot
both be in one snapshot.

## 4. Sources and pulls

A source is a saved API connection: a connector, its config, an optional secret and a manifest
template. `POST /api/v1/sources/{id}/pulls` runs it in the background; `GET /api/v1/pulls/{id}`
and its `/events` stream report the progress. A pull that succeeds commits a snapshot holding
the connector's output and the manifest.

- **`n8n`**: the executions of one workflow, with n8n's API key as the secret. The config is
  described in `EVAL_CORE.md` section 5; `examples/n8n/` holds request bodies for the testbeds
  (add `"secret"`). n8n deletes finished executions after its retention period, so every pull
  merges with the previous one, and **must run more often than that period**. An
  `n8n-snapshot/1` file of the removed `python -m data.n8n pull` becomes the first snapshot of a
  source with `python -m service.tools import-n8n-snapshot` (section 6).
- **`rest`**: one file, or pages of JSON records (`sources/rest.py` documents the config).
  - **Authentication:** `bearer`, `header` (a header name) or `query` (a query parameter name).
    Prefer a header: a secret in the query string ends up in the API's own access logs. The
    service never logs header values and writes `***` for the query secret in its errors.
  - **`keep_pages`** (default true) also stores every response body verbatim under
    `pages/<pull id>/`, so the records can be re-derived and audited. Since every pull then
    adds new files, such a pull is never `unchanged`: set it to false for data minimisation,
    and to have a pull that fetched nothing new reported as `unchanged` (its snapshot is then
    the parent's, and nothing new is stored).
  - **`mode: append`** (with a `key`) keeps the records of earlier pulls and adds the new keys.
    A record the API changed after it was first pulled **keeps its first version**; use
    `replace` (the default) when records change.

**Lineage.** A merging source (n8n, or rest in append mode) builds each pull on the previous
one. After a change of a config field the pull acquires with, the next pull is refused with 409
`LINEAGE_CHANGED`: start it with `{"new_lineage": true}` to begin again from nothing, knowing
that records the API no longer serves cannot come back. Changing only how records are read (for n8n: the
version mode, `success.equals`, the stages) needs no new lineage.

**Egress.** A source may reach only public `https://` addresses unless the operator allows more
(`--allow-private-hosts`, `--allow-insecure-http`). Redirects are followed by hand, each
target checked again, and a redirect to another host drops the secret.

**Pruning.** The newest snapshot of a lineage holds everything pulled so far, so the janitor
deletes committed pull snapshots beyond the newest `--keep-pull-snapshots` per source (never
one in use).

## 5. Deleting data

`DELETE /api/v1/snapshots/{id}` removes the snapshot and its build cache at once; it is refused
with 409 `SNAPSHOT_IN_USE` while a dataset is built from it, a registration of it is in
progress or a pull builds on it (delete the dataset first). `DELETE /api/v1/datasets/{id}`
removes only the registration and its runs. **The bytes of a deleted snapshot are removed by
the next janitor pass** (at most `--gc-interval-minutes` later), unless another committed
snapshot holds the same file. **Backups keep deleted data until they are rotated.**

The janitor runs once at start and then every `--gc-interval-minutes`: it expires uncommitted
uploads (`EXPIRED`), removes stale staging folders, prunes pull snapshots, and deletes every
blob no committed snapshot references.

## 6. Tools

`python -m service.tools` works on the storage of a **stopped** service (it takes
`DATA_ROOT/.lock`). It reads `--data-root` and `--database-url` like the service, and exits 0
on success, 1 when it found problems and 2 on invalid input.

| Command | |
| --- | --- |
| `verify [--digests]` | every file of every committed snapshot has its blob, of the right size (with `--digests`, also the right digest, which reads every byte); prints each problem |
| `gc` | one collector pass: unreferenced blobs and the build caches of deleted snapshots |
| `import-n8n-snapshot --source <id> FILE` | an `n8n-snapshot/1` file as the first committed snapshot of an n8n source without snapshots, after checking its content hash |

## 7. Backups and restore

**Back up** the database, `DATA_ROOT/blobs/` and `DATA_ROOT/adapters/`. **Leave out**
`staging/`, `work/`, `tmp/` and `builds/` (the cache rebuilds itself).

1. Dump the database first: `pg_dump --format=custom`.
2. Then copy `blobs/` and `adapters/` (e.g. with restic). Blobs never change after they are
   written, so the copy cannot be torn. Blobs added after the dump are unreferenced in a
   restore, and the collector removes them.

Point-in-time recovery of the database (WAL archiving, a managed provider's backups) can
replace the nightly dump; the rule stays that the database backup must be at least as old as
the start of the file copy.

**Known gap:** a blob the collector deletes between the dump and the file copy is missing from
the backup. That affects only snapshots deleted after the dump, and `verify` lists them.

**Restore:** stop the service, restore the database and the folders, run
`python -m service.tools verify`, start the service.

## 8. Known limits

- **One process per data root.** `DATA_ROOT/.lock` refuses a second service or a tool while one
  runs; several workers behind one root are not supported.
- **Datasets and runs live in memory.** After a restart, register the snapshots again.
- **DNS rebinding.** A source's host is checked when it is resolved, but the HTTP client resolves
  it again when it connects, so a DNS answer that changes in between is not caught. Closing this
  needs an egress proxy.
- **Secrets:** no key rotation and no shared secrets yet (section 1).
- **Relative paths** follow Windows' rules everywhere (section 3), so a folder valid on Linux
  can still be refused.
- **One tenant.** Every row carries `tenant_id = "default"` until authentication exists.
