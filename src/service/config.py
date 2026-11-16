"""Layer 0: the service's settings (the options of `python -m service`)."""
from __future__ import annotations

from dataclasses import dataclass

EXECUTORS = ("process", "inline")


@dataclass(frozen=True)
class ServiceConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    max_concurrent_runs: int = 1          # each run is CPU-heavy
    executor: str = "process"             # "inline" runs jobs in a thread (tests)
    allow_local_paths: bool = True        # POST /datasets with a path on this machine
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)   # the Vite dev server
    max_upload_mb: float = 500.0          # total size of one upload
    workspace: str | None = None          # None: a new temporary folder, removed at shutdown
    adapter_home: str | None = None       # stored adapters; None: $ADAPTER_HOME, else
                                          # adapter_store/ at the repository root
    worker_cpu_seconds: float = 600.0     # limits of a worker running stored-adapter work
    worker_memory_mb: float = 4096.0
    worker_wall_seconds: float = 900.0
    worker_max_result_mb: float = 2048.0
    discovery_max_mb: float = 4096.0      # a draft's discovery data
    discovery_test_modules: bool = False  # offer the discovery test doubles (tests, demos)

    def __post_init__(self) -> None:
        object.__setattr__(self, "cors_origins", tuple(self.cors_origins))
        problems = []
        if self.executor not in EXECUTORS:
            problems.append(f"executor {self.executor!r} not in {EXECUTORS}")
        if self.max_concurrent_runs < 1:
            problems.append("max_concurrent_runs must be >= 1")
        if not self.max_upload_mb > 0:
            problems.append("max_upload_mb must be > 0")
        problems += [f"{name} must be > 0" for name in ("worker_cpu_seconds", "worker_memory_mb",
                                                        "worker_wall_seconds",
                                                        "worker_max_result_mb",
                                                        "discovery_max_mb")
                     if not getattr(self, name) > 0]
        if problems:
            raise ValueError("; ".join(problems))

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 2 ** 20)

    @property
    def discovery_max_bytes(self) -> int:
        return int(self.discovery_max_mb * 2 ** 20)
