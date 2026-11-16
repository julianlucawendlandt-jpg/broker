"""Layer 4: `python -m service [--host 127.0.0.1] [--port 8765] [--max-concurrent-runs 1]
[--executor process|inline] [--no-local-paths] [--cors-origin URL ...] [--max-upload-mb 500]
[--adapter-home DIR] [--worker-cpu-seconds 600] [--worker-memory-mb 4096]
[--worker-wall-seconds 900] [--worker-max-result-mb 2048] [--discovery-max-mb 4096]
[--discovery-test-modules]`.

Runs the API with uvicorn until interrupted; the workspace is removed at shutdown.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import uvicorn

from .app import create_app
from .config import EXECUTORS, ServiceConfig


def parse_args(argv: Sequence[str] | None = None) -> ServiceConfig:
    defaults = ServiceConfig()
    parser = argparse.ArgumentParser(prog="python -m service",
                                     description="Run the analysis service API.")
    parser.add_argument("--host", default=defaults.host)
    parser.add_argument("--port", type=int, default=defaults.port)
    parser.add_argument("--max-concurrent-runs", type=int, default=defaults.max_concurrent_runs)
    parser.add_argument("--executor", choices=EXECUTORS, default=defaults.executor)
    parser.add_argument("--no-local-paths", action="store_true",
                        help="refuse POST /datasets with a server path (uploads still work)")
    parser.add_argument("--cors-origin", action="append", metavar="URL",
                        help=f"an allowed origin; repeat for several (default: "
                             f"{' '.join(defaults.cors_origins)})")
    parser.add_argument("--max-upload-mb", type=float, default=defaults.max_upload_mb)
    parser.add_argument("--adapter-home", default=defaults.adapter_home, metavar="DIR",
                        help="the stored adapters (default: $ADAPTER_HOME, else adapter_store/ "
                             "at the repository root)")
    for name in ("cpu_seconds", "memory_mb", "wall_seconds", "max_result_mb"):
        parser.add_argument(f"--worker-{name.replace('_', '-')}", type=float,
                            default=getattr(defaults, f"worker_{name}"),
                            help="a limit of the workers that run stored adapters")
    parser.add_argument("--discovery-max-mb", type=float, default=defaults.discovery_max_mb,
                        help="the size limit of a draft's discovery data")
    parser.add_argument("--discovery-test-modules", action="store_true",
                        help="offer the discovery test doubles (test_fixed, test_random_kmer, "
                             "test_planted_oracle)")
    args = parser.parse_args(argv)
    return ServiceConfig(host=args.host, port=args.port,
                         max_concurrent_runs=args.max_concurrent_runs, executor=args.executor,
                         allow_local_paths=not args.no_local_paths,
                         cors_origins=tuple(args.cors_origin or defaults.cors_origins),
                         max_upload_mb=args.max_upload_mb, adapter_home=args.adapter_home,
                         worker_cpu_seconds=args.worker_cpu_seconds,
                         worker_memory_mb=args.worker_memory_mb,
                         worker_wall_seconds=args.worker_wall_seconds,
                         worker_max_result_mb=args.worker_max_result_mb,
                         discovery_max_mb=args.discovery_max_mb,
                         discovery_test_modules=args.discovery_test_modules)


def main(argv: Sequence[str] | None = None) -> int:
    config = parse_args(argv)
    uvicorn.run(create_app(config), host=config.host, port=config.port) # TODO: Investigate why orphaned process (tested on windows) blocks port 8765
    return 0


if __name__ == "__main__":      # also guards the re-import as __mp_main__ in worker processes
    sys.exit(main())
