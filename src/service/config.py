"""Layer 0: the service's settings (the options of `python -m service`).

The data root and the database URL default to the DATA_ROOT and DATABASE_URL environment
variables; the key that encrypts source secrets comes only from SECRETS_KEY (service.secrets),
never from a setting or a flag.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

EXECUTORS = ("process", "inline")
REPOSITORY = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MB = 2 ** 20


def _default_data_root() -> str:
    return os.environ.get("DATA_ROOT") or os.path.join(REPOSITORY, "var")


def _default_database_url() -> str | None:
    return os.environ.get("DATABASE_URL") or None


POSITIVE = ("max_snapshot_mb", "max_file_mb", "staging_ttl_hours", "gc_interval_minutes",
            "pull_wall_seconds", "pull_max_mb", "http_timeout_seconds", "http_max_response_mb",
            "worker_cpu_seconds", "worker_memory_mb", "worker_wall_seconds",
            "worker_max_result_mb")


@dataclass(frozen=True)
class ServiceConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    max_concurrent_runs: int = 1          # each run is CPU-heavy
    executor: str = "process"             # "inline" runs jobs in a thread (tests)
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)   # the Vite dev server
    data_root: str = field(default_factory=_default_data_root)  # everything the service keeps
    database_url: str | None = field(default_factory=_default_database_url, repr=False)
    max_snapshot_mb: float = 500.0        # one snapshot; also fixtures and adapter imports
    max_file_mb: float = 500.0            # one file of a snapshot
    staging_ttl_hours: float = 24.0       # a PENDING upload expires after this
    gc_interval_minutes: float = 15.0     # the janitor's period
    keep_pull_snapshots: int = 5          # COMMITTED pull snapshots kept per source
    verify_blobs: bool = True             # re-hash every blob copied into a work folder
    max_concurrent_pulls: int = 2
    pull_wall_seconds: float = 3600.0     # one pull
    pull_max_mb: float = 2048.0           # bytes one pull fetches, all responses together
    http_timeout_seconds: float = 60.0    # one request of a pull
    http_max_response_mb: float = 256.0   # one response of a pull
    allow_private_hosts: bool = False     # pulls from loopback and private addresses
    allow_insecure_http: bool = False     # pulls over http (development only)
    adapter_home: str | None = None       # stored adapters; None: $ADAPTER_HOME, else
                                          # DATA_ROOT/adapters
    learned_home: str | None = None       # learned sets; None: $LEARNED_HOME, else
                                          # DATA_ROOT/learned
    discovery_home: str | None = None     # discovery runs; None: $DISCOVERY_HOME, else
                                          # DATA_ROOT/discovery
    featurespec_home: str | None = None   # stored feature specs; None: $FEATURESPEC_HOME,
                                          # else DATA_ROOT/featurespecs
    worker_cpu_seconds: float = 600.0     # limits of a worker running stored-adapter work
    worker_memory_mb: float = 4096.0
    worker_wall_seconds: float = 900.0
    worker_max_result_mb: float = 2048.0
    discovery_test_modules: bool = False  # offer the discovery test doubles (tests, demos)

    def __post_init__(self) -> None:
        object.__setattr__(self, "cors_origins", tuple(self.cors_origins))
        problems = []
        if self.executor not in EXECUTORS:
            problems.append(f"executor {self.executor!r} not in {EXECUTORS}")
        for name in ("max_concurrent_runs", "max_concurrent_pulls", "keep_pull_snapshots"):
            if getattr(self, name) < 1:
                problems.append(f"{name} must be >= 1")
        problems += [f"{name} must be > 0" for name in POSITIVE if not getattr(self, name) > 0]
        if not self.data_root:
            problems.append("data_root must be set")
        if problems:
            raise ValueError("; ".join(problems))

    def resolved_adapter_home(self) -> str:
        """adapter_home, else $ADAPTER_HOME, else DATA_ROOT/adapters."""
        return (self.adapter_home or os.environ.get("ADAPTER_HOME")
                or os.path.join(os.path.abspath(self.data_root), "adapters"))

    def resolved_learned_home(self) -> str:
        """learned_home, else $LEARNED_HOME, else DATA_ROOT/learned."""
        return (self.learned_home or os.environ.get("LEARNED_HOME")
                or os.path.join(os.path.abspath(self.data_root), "learned"))

    def resolved_discovery_home(self) -> str:
        """discovery_home, else $DISCOVERY_HOME, else DATA_ROOT/discovery."""
        return (self.discovery_home or os.environ.get("DISCOVERY_HOME")
                or os.path.join(os.path.abspath(self.data_root), "discovery"))

    def resolved_featurespec_home(self) -> str:
        """featurespec_home, else $FEATURESPEC_HOME, else DATA_ROOT/featurespecs."""
        return (self.featurespec_home or os.environ.get("FEATURESPEC_HOME")
                or os.path.join(os.path.abspath(self.data_root), "featurespecs"))

    @property
    def max_snapshot_bytes(self) -> int:
        return int(self.max_snapshot_mb * MB)

    @property
    def max_file_bytes(self) -> int:
        return int(self.max_file_mb * MB)

    @property
    def pull_max_bytes(self) -> int:
        return int(self.pull_max_mb * MB)

    @property
    def http_max_response_bytes(self) -> int:
        return int(self.http_max_response_mb * MB)
