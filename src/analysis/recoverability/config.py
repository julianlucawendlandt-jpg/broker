import csv
import datetime
import hashlib
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VERSION = "v1"
RESULTS = os.path.join(ROOT, "results", "recoverability", VERSION)
RESULTS = os.path.abspath(os.environ.get("UTR_RESULTS", RESULTS))
PANEL_DIR = os.path.join(ROOT, "cache", "recoverability")

SUBDIRS = ("qc", "resolution", "effects", "nulls", "depth", "synthetic",
           "chain")

# Register datasets here (see panel.py for the expected record format):
#   DATASETS[key] = {"species": <fold-set name>, "replicates": {"rep1": {}, "rep2": {}}}
DATASETS = {}

RESOLUTION_BINS = (1, 3, 5, 10, 20, 50)
MODEL_BINS = (1, 5, 10, 20)
DEPTH_STRATA = ((20, 49), (50, 99), (100, 199), (200, None))
QC_THRESHOLDS = (5, 20, 50, 100, 200)
SEEDS = (0, 1, 2)
N_BOOT = 1000
N_NULL = 100
MIN_LEADER_LEN = 20
CDS_EXTENSION = 30
FOLD_WINDOW = 40
N_FOLDS = {"human": 5, "yeast": 4}

STANDARD_COLUMNS = ("dataset", "replicate", "split", "seed", "bin_width",
                    "model", "n_transcripts", "n_reads", "metric", "value")


def cuda_available():
    if os.environ.get("UTR_BACKEND", "auto") == "scipy":
        return False
    import shutil
    if shutil.which("nvidia-smi") is None:
        return False
    try:
        import torch
        return bool(torch.version.cuda) and torch.cuda.is_available()
    except Exception:
        return False


def backend():
    choice = os.environ.get("UTR_BACKEND", "auto").lower()
    if choice in ("scipy", "torch"):
        return choice
    return "torch" if cuda_available() else "scipy"


def gpu_memory_gb():
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return float(out.strip().splitlines()[0]) / 1024
    except Exception:
        return 0.0


def resources():
    cpus = os.cpu_count() or 1
    ram = None
    try:
        import psutil
        ram = psutil.virtual_memory().total / 2 ** 30
    except Exception:
        try:
            with open("/proc/meminfo") as fh:
                ram = int(fh.readline().split()[1]) / 2 ** 20
        except Exception:
            ram = 8.0
    gpu = cuda_available()
    return {"cpus": cpus, "ram_gb": float(ram), "gpu": gpu,
            "gpu_mem_gb": gpu_memory_gb() if gpu else 0.0}


def default_workers(gb_per_worker=1.6, gpu_gb_per_worker=5.0):
    if os.environ.get("UTR_WORKERS"):
        return max(1, int(os.environ["UTR_WORKERS"]))
    r = resources()
    n = min(r["cpus"], int(r["ram_gb"] // gb_per_worker) - 1)
    if r["gpu"] and backend() == "torch" and r["gpu_mem_gb"] > 0:
        n = min(n, int(r["gpu_mem_gb"] // gpu_gb_per_worker))
    return max(1, n)


def results_path(*parts):
    p = os.path.join(RESULTS, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def ensure_layout():
    for d in SUBDIRS:
        os.makedirs(os.path.join(RESULTS, d), exist_ok=True)
    os.makedirs(PANEL_DIR, exist_ok=True)


def write_tsv(rows, path, extra_first=()):
    rows = list(rows)
    keys = list(extra_first) + [c for c in STANDARD_COLUMNS if c not in extra_first]
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: _fmt(r.get(k, "")) for k in keys})
    return path


def read_tsv(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def _fmt(v):
    if isinstance(v, float):
        return "{:.6g}".format(v)
    return "" if v is None else v


def git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, check=True)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                               capture_output=True, text=True).stdout.strip()
        return out.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


def md5sum(path, chunk=1 << 22):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


MANIFEST = os.path.join(RESULTS, "manifest.json")


def load_manifest():
    if os.path.exists(MANIFEST):
        with open(MANIFEST) as fh:
            return json.load(fh)
    return {}


class file_lock(object):
    def __init__(self, path):
        self.lock = path + ".lock"

    def __enter__(self):
        import time
        os.makedirs(os.path.dirname(self.lock) or ".", exist_ok=True)
        for _ in range(36000):
            try:
                os.close(os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.lock) > 600:
                        os.remove(self.lock)
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
        raise TimeoutError("could not acquire " + self.lock)

    def __exit__(self, *exc):
        try:
            os.remove(self.lock)
        except OSError:
            pass


def merge_tsv(path, rows, keep_old):
    with file_lock(path):
        old = read_tsv(path) if os.path.exists(path) else []
        write_tsv([r for r in old if keep_old(r)] + list(rows), path)
    return path


def update_manifest(section, value, merge=False):
    import time
    os.makedirs(RESULTS, exist_ok=True)
    lock = MANIFEST + ".lock"
    for _ in range(6000):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 600:
                    os.remove(lock)
                    continue
            except OSError:
                pass
            time.sleep(0.1)
    try:
        m = load_manifest()
        m.setdefault("version", VERSION)
        if merge and isinstance(m.get(section), dict) and isinstance(value, dict):
            m[section].update(value)
        else:
            m[section] = value
        m.setdefault("history", []).append({
            "section": section, "git_commit": git_commit(),
            "time": datetime.datetime.now().isoformat(timespec="seconds")})
        tmp = MANIFEST + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(m, fh, indent=2, sort_keys=False, default=str)
        os.replace(tmp, MANIFEST)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass
    return m


def measured(name, default=None):
    return load_manifest().get(name, default)


def require_env():
    import sys
    if os.environ.get("UTR_ALLOW_ANY_ENV") == "1":
        return
    prefix = sys.prefix.rstrip("/\\")
    if os.environ.get("CONDA_DEFAULT_ENV") == "base" or prefix.endswith(("miniconda3", "anaconda3")):
        sys.exit("\nRunning in conda's base environment ({}).  Results from base were shown to "
                 "be wrong.\nRun `conda activate utrscan` first.\n".format(sys.executable))
