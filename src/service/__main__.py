"""Layer 4: `python -m service [--host 127.0.0.1] [--port 8765] [--max-concurrent-runs 1]
[--executor process|inline] [--cors-origin URL ...] [--data-root DIR] [--database-url URL]
[--max-snapshot-mb 500] [--max-file-mb 500] [--staging-ttl-hours 24]
[--gc-interval-minutes 15] [--keep-pull-snapshots 5] [--no-verify-blobs]
[--max-concurrent-pulls 2] [--pull-wall-seconds 3600] [--pull-max-mb 2048]
[--http-timeout-seconds 60] [--http-max-response-mb 256] [--allow-private-hosts]
[--allow-insecure-http] [--adapter-home DIR] [--worker-cpu-seconds 600]
[--worker-memory-mb 4096] [--worker-wall-seconds 900] [--worker-max-result-mb 2048]
[--discovery-test-modules]`.

Runs the API with uvicorn until interrupted. The data root defaults to $DATA_ROOT, the database
URL to $DATABASE_URL; the key for source secrets comes only from $SECRETS_KEY (docs/STORAGE.md).
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import uvicorn

from .app import create_app
from .config import EXECUTORS, ServiceConfig

# (flag, ServiceConfig field, type, help) of the storage and pull settings
NUMBERS = (
    ("--max-snapshot-mb", "max_snapshot_mb", float,
     "total size of one snapshot; also fixtures and adapter imports"),
    ("--max-file-mb", "max_file_mb", float, "size of one file of a snapshot"),
    ("--staging-ttl-hours", "staging_ttl_hours", float, "an uncommitted upload expires after"),
    ("--gc-interval-minutes", "gc_interval_minutes", float, "the period of the clean-up"),
    ("--keep-pull-snapshots", "keep_pull_snapshots", int, "pull snapshots kept per source"),
    ("--max-concurrent-pulls", "max_concurrent_pulls", int, "pulls running at once"),
    ("--pull-wall-seconds", "pull_wall_seconds", float, "the time limit of one pull"),
    ("--pull-max-mb", "pull_max_mb", float, "what one pull may fetch, all responses together"),
    ("--http-timeout-seconds", "http_timeout_seconds", float, "one request of a pull"),
    ("--http-max-response-mb", "http_max_response_mb", float, "one response of a pull"),
)


def parse_args(argv: Sequence[str] | None = None) -> ServiceConfig:
    defaults = ServiceConfig()
    parser = argparse.ArgumentParser(prog="python -m service",
                                     description="Run the analysis service API.")
    parser.add_argument("--host", default=defaults.host)
    parser.add_argument("--port", type=int, default=defaults.port)
    parser.add_argument("--max-concurrent-runs", type=int, default=defaults.max_concurrent_runs)
    parser.add_argument("--executor", choices=EXECUTORS, default=defaults.executor)
    parser.add_argument("--cors-origin", action="append", metavar="URL",
                        help=f"an allowed origin; repeat for several (default: "
                             f"{' '.join(defaults.cors_origins)})")
    parser.add_argument("--data-root", default=defaults.data_root, metavar="DIR",
                        help="where snapshots, build caches and adapters are kept (default: "
                             "$DATA_ROOT, else var/ at the repository root)")
    parser.add_argument("--database-url", default=defaults.database_url, metavar="URL",
                        help="postgresql+psycopg://user@host/db (default: $DATABASE_URL; prefer "
                             "the variable for a URL with a password)")
    for flag, name, kind, text in NUMBERS:
        parser.add_argument(flag, type=kind, default=getattr(defaults, name), help=text)
    parser.add_argument("--no-verify-blobs", action="store_true",
                        help="do not re-hash stored files copied for a build (sizes are still "
                             "checked)")
    parser.add_argument("--allow-private-hosts", action="store_true",
                        help="let pulls reach loopback and private addresses (a self-hosted "
                             "API on the local network)")
    parser.add_argument("--allow-insecure-http", action="store_true",
                        help="let pulls use http (development only)")
    parser.add_argument("--learned-home", default=defaults.learned_home, metavar="DIR",
                        help="the learned sets (default: $LEARNED_HOME, else learned/ in "
                             "the data root)")
    parser.add_argument("--discovery-home", default=defaults.discovery_home, metavar="DIR",
                        help="the discovery runs (default: $DISCOVERY_HOME, else discovery/ "
                             "in the data root)")
    parser.add_argument("--featurespec-home", default=defaults.featurespec_home,
                        metavar="DIR",
                        help="the stored feature specs (default: $FEATURESPEC_HOME, else "
                             "featurespecs/ in the data root)")
    parser.add_argument("--adapter-home", default=defaults.adapter_home, metavar="DIR",
                        help="the stored adapters (default: $ADAPTER_HOME, else adapters/ in "
                             "the data root)")
    for name in ("cpu_seconds", "memory_mb", "wall_seconds", "max_result_mb"):
        parser.add_argument(f"--worker-{name.replace('_', '-')}", type=float,
                            default=getattr(defaults, f"worker_{name}"),
                            help="a limit of the workers that run stored adapters")
    parser.add_argument("--discovery-test-modules", action="store_true",
                        help="offer the discovery test doubles (test_fixed, test_random_kmer, "
                             "test_planted_oracle)")
    args = parser.parse_args(argv)
    return ServiceConfig(host=args.host, port=args.port,
                         max_concurrent_runs=args.max_concurrent_runs, executor=args.executor,
                         cors_origins=tuple(args.cors_origin or defaults.cors_origins),
                         data_root=args.data_root, database_url=args.database_url,
                         **{name: getattr(args, name) for _, name, _, _ in NUMBERS},
                         verify_blobs=not args.no_verify_blobs,
                         allow_private_hosts=args.allow_private_hosts,
                         allow_insecure_http=args.allow_insecure_http,
                         adapter_home=args.adapter_home, learned_home=args.learned_home,
                         discovery_home=args.discovery_home,
                         featurespec_home=args.featurespec_home,
                         worker_cpu_seconds=args.worker_cpu_seconds,
                         worker_memory_mb=args.worker_memory_mb,
                         worker_wall_seconds=args.worker_wall_seconds,
                         worker_max_result_mb=args.worker_max_result_mb,
                         discovery_test_modules=args.discovery_test_modules)


def main(argv: Sequence[str] | None = None) -> int:
    config = parse_args(argv)
    uvicorn.run(create_app(config), host=config.host, port=config.port) # TODO: Investigate why orphaned process (tested on windows) blocks port 8765
    return 0


if __name__ == "__main__":      # also guards the re-import as __mp_main__ in worker processes
    sys.exit(main())
