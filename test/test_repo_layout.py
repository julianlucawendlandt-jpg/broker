"""The repository holds two independent projects (frontend spec section 11): RI-01 to RI-10.

They read files and run no build, except RI-05 and RI-08 (slow), which install and build the
Python package. The Node version is 26, not the spec's 24 (docs/FRONTEND_SPEC_CHANGES.md).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
NODE_MAJOR = "26"
SCRIPTS = {"dev", "build", "preview", "typecheck", "lint", "format", "format:check", "test",
           "test:e2e", "api:gen", "api:check", "fixtures"}
GITIGNORED = ["frontend/node_modules/", "frontend/dist/", "frontend/coverage/",
              "frontend/playwright-report/", "frontend/test-results/", "frontend/.vite/"]
EXACT = re.compile(r"^\d+\.\d+\.\d+(-[\w.]+)?$")


def repo_files() -> list[str]:
    """Every file of the repository, tracked or not, without the git-ignored ones."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines() if (ROOT / p).is_file()]


def package_json() -> dict:
    return json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))


def lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


def test_ri01_one_node_project_with_npm():
    names = [(p, p.rsplit("/", 1)[-1]) for p in repo_files()]
    assert [p for p, n in names if n == "package.json"] == ["frontend/package.json"]
    assert [p for p, n in names if n == "package-lock.json"] == ["frontend/package-lock.json"]
    assert [p for p, n in names if n in ("yarn.lock", "pnpm-lock.yaml")] == []


def test_ri02_pinned_package_manager_engine_and_versions():
    pkg = package_json()
    assert pkg["packageManager"].startswith("npm@")
    assert pkg["engines"]["node"] == f">={NODE_MAJOR} <{int(NODE_MAJOR) + 1}"
    versions = {**pkg["dependencies"], **pkg["devDependencies"]}
    assert versions
    assert {name: v for name, v in versions.items() if not EXACT.match(v)} == {}


def test_ri03_nvmrc_and_npmrc():
    assert (FRONTEND / ".nvmrc").read_text(encoding="utf-8").strip() == NODE_MAJOR
    npmrc = lines(FRONTEND / ".npmrc")
    assert "engine-strict=true" in npmrc
    assert "save-exact=true" in npmrc


def test_ri04_fixed_scripts_without_cross_calls():
    scripts = package_json()["scripts"]
    assert set(scripts) == SCRIPTS
    for name, command in scripts.items():
        for word in ("..", "python", "pip"):
            assert word not in command, f"script {name} contains {word!r}"


@pytest.mark.slow
def test_ri05_web_stack_is_optional(tmp_path):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    venv = tmp_path / "venv"
    subprocess.run([uv, "venv", "--quiet", str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run([uv, "pip", "install", "--quiet", "--python", str(python), str(ROOT)],
                   check=True)
    probe = "import core, data\ntry:\n import fastapi\nexcept ImportError:\n print('ok')"
    run = subprocess.run([str(python), "-c", probe], capture_output=True, text=True,
                         cwd=tmp_path, check=False)  # the assertions show what failed
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "ok"


def test_ri06_contract_file_is_deterministic():
    from service.app import create_app

    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    def schema() -> bytes:
        return subprocess.run([sys.executable, "-m", "service.openapi"], capture_output=True,
                              check=True, env=env).stdout

    first, second = schema(), schema()
    assert first == second
    assert first.endswith(b"\n") and not first.endswith(b"\n\n")
    assert json.loads(first) == create_app().openapi()


def test_ri07_python_never_names_or_calls_the_frontend():
    sources = [p for p in repo_files() if p.startswith("src/")]
    assert [p for p in sources if "frontend" in (ROOT / p).read_text("utf-8", "replace")] == []
    command = re.compile(r"""["'](npm|npx|node)["']|\b(npm|npx) (run|ci|install)\b""")
    this = Path(__file__).relative_to(ROOT).as_posix()
    python = [p for p in repo_files()
              if p.endswith(".py") and p != this and not p.startswith("frontend/")]
    assert [p for p in python if command.search((ROOT / p).read_text("utf-8", "replace"))] == []


@pytest.mark.slow
def test_ri08_python_packages_hold_no_frontend(tmp_path):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    subprocess.run([uv, "build", "--quiet", "--out-dir", str(tmp_path), str(ROOT)], check=True)
    (sdist,) = tmp_path.glob("*.tar.gz")
    (wheel,) = tmp_path.glob("*.whl")
    with tarfile.open(sdist) as tar:
        in_sdist = [m.split("/", 1)[-1] for m in tar.getnames()]  # without "<name>-<version>/"
    with zipfile.ZipFile(wheel) as whl:
        in_wheel = whl.namelist()
    assert [p for p in in_sdist + in_wheel if p.startswith("frontend")] == []


def test_ri09_ignore_files():
    gitignore = lines(ROOT / ".gitignore")
    assert [e for e in GITIGNORED if e not in gitignore] == []
    assert "frontend/" in lines(ROOT / ".dockerignore")
    docker = [p for p in repo_files()
              if re.search(r"(^|/)(Dockerfile[^/]*|[^/]*compose[^/]*\.ya?ml)$", p)]
    assert [p for p in docker if "frontend" in (ROOT / p).read_text("utf-8", "replace")] == []


def workflow_jobs(text: str) -> dict[str, str]:
    """The jobs of a workflow file by name, each as its block of text."""
    jobs = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):[ \t]*$", jobs, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_ri10_ci_jobs():
    jobs = workflow_jobs((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    assert {"python", "frontend", "contract"} <= set(jobs)
    steps = [s.strip() for s in re.findall(r"^\s+- (?:run|uses|name): (.+)$", jobs["contract"],
                                           flags=re.MULTILINE)]
    assert steps[-1] == ("git diff --exit-code -- frontend/openapi.json "
                         "frontend/src/api/generated")
