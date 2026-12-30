"""Explicit, offline-afterwards installation of the model and its runtime.

Everything downloaded is pinned by SHA-256. llama.cpp is built from its source
because the official Linux binaries need a newer C library than some hosts have.
Nothing outside the model directory changes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

LLAMA_VERSION = "v1.2.0"
LLAMA_BUILD = "13368"
LLAMA_COMMIT = "7b923e60af99239b876f33c192b736623ab573cf"
MODEL_REVISION = "8d43d974efc48399cb58957ad49c8b26bf5a109c"
MODEL_FILE = "Qwen3.5-4B-Q4_K_M.gguf"
WEIGHTS_REVISION = "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"
MANIFEST = "manifest.json"

# Hashes published by PyPI for the manylinux2014 wheels, aarch64 and x86_64.
BUILD_TOOLS = """\
cmake==4.5.2 \
--hash=sha256:604b73941c2aea0996cdde82b60aaf010fc2b2af20a576d0ad1c60aa8f0accc2 \
--hash=sha256:5e0d6b0a0e2a1feef1d9e6d5b902cc50778adffd5f1b0117981a50da08cb01cb
ninja==1.13.2 \
--hash=sha256:d775a5e43e9088f507a6250d57fcf5678eb31268c545feb5064ffeee33735622 \
--hash=sha256:65a24341b5ac09fcadcc37082660be40a94174e51a937fabf6e2cae26225fa2c
"""


class SetupError(Exception):
    """Installation is missing, incomplete or not what was pinned."""


@dataclass(frozen=True)
class Download:
    url: str
    name: str
    size: int
    sha256: str


SOURCE = Download(
    f"https://github.com/ggml-org/llama.cpp/archive/{LLAMA_COMMIT}.tar.gz",
    f"llama.cpp-{LLAMA_VERSION}.tar.gz",
    41_303_644,
    "f9de435f3b356d0be32198a3db551c100dcf2f6a4c85afb9c0f69a986a422fc0",
)
MODEL = Download(
    f"https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/{MODEL_REVISION}/{MODEL_FILE}",
    MODEL_FILE,
    3_032_091_584,
    "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
)
# The licence of the original weights, which the GGUF repository names as well.
LICENCE = Download(
    f"https://huggingface.co/Qwen/Qwen3.5-4B/resolve/{WEIGHTS_REVISION}/LICENSE",
    "LICENSE.model",
    11_544,
    "bbedc3fda3305820b977265f01b8619d87570a6739de3a5582c3464840f1e57a",
)


@dataclass(frozen=True)
class Installed:
    server: Path
    model: Path


def installed(directory: Path) -> Installed:
    """Find a finished installation. Of the large model only the size is checked at
    each start; ``install`` checked its hash."""
    found = Installed(directory / "bin" / "llama-server", directory / MODEL.name)
    try:
        complete = found.model.stat().st_size == MODEL.size and _is_current(directory)
    except OSError:
        complete = False
    if not complete:
        raise SetupError(f"no complete installation of this version in {directory};"
                         " run hearth-ember setup")  # fmt: skip
    return found


def _is_current(directory: Path) -> bool:
    """The manifest names the pinned versions, and the server is the one it was made for."""
    try:
        manifest = json.loads((directory / MANIFEST).read_text())
        return bool(
            manifest["llama"] == LLAMA_COMMIT
            and manifest["model"]["sha256"] == MODEL.sha256
            and manifest["server_sha256"] == _digest(directory / "bin" / "llama-server")
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def install(directory: Path, jobs: int) -> None:
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)
    work = directory / "build"
    work.mkdir(mode=0o700, exist_ok=True)
    archive = _fetch(SOURCE, work)
    model = _fetch(MODEL, directory)
    server = directory / "bin" / "llama-server"
    if not _is_current(directory):  # never keep a binary of unknown origin
        built = _build(archive, work, jobs)
        server.parent.mkdir(mode=0o755, exist_ok=True)
        partial = server.with_suffix(".partial")
        shutil.copyfile(built, partial)
        partial.chmod(0o555)
        partial.rename(server)
        shutil.copyfile(work / "source" / "LICENSE", directory / "LICENSE.llama.cpp")
        (directory / "LICENSE.llama.cpp").chmod(0o444)
    for file in (model, _fetch(LICENCE, directory)):
        file.chmod(0o444)
    text = json.dumps(
        {
            "llama": LLAMA_COMMIT,
            "llama_version": LLAMA_VERSION,
            "server_sha256": _digest(server),
            "model": {"file": MODEL.name, "url": MODEL.url, "sha256": MODEL.sha256},
        },
        indent=2,
    )
    partial = directory / f"{MANIFEST}.partial"
    partial.write_text(text + "\n")
    partial.chmod(0o644)
    partial.rename(directory / MANIFEST)
    shutil.rmtree(work)


def _fetch(item: Download, directory: Path) -> Path:
    target = directory / item.name
    if target.exists() and _digest(target) == item.sha256:
        return target
    partial = directory / f"{item.name}.partial"
    print(f"hearth-ember: downloading {item.name}", file=sys.stderr, flush=True)
    digest, size = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(item.url, timeout=60) as response, open(partial, "wb") as out:
            while block := response.read(1 << 20):
                size += len(block)
                if size > item.size:
                    break
                digest.update(block)
                out.write(block)
    except (OSError, urllib.error.URLError) as error:
        partial.unlink(missing_ok=True)
        raise SetupError(f"cannot download {item.name}: {type(error).__name__}") from None
    if size != item.size or digest.hexdigest() != item.sha256:
        partial.unlink()
        raise SetupError(f"{item.name} is not the pinned file")
    partial.chmod(0o644)
    partial.rename(target)
    return target


def _digest(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _build(archive: Path, work: Path, jobs: int) -> Path:
    gcc, gxx = _compilers()
    source, build, tools = work / "source", work / "out", work / "tools"
    for stale in (source, build, tools):
        shutil.rmtree(stale, ignore_errors=True)
    with tarfile.open(archive) as bundle:
        bundle.extractall(work / "unpacked", filter="data")
    (work / "unpacked" / f"llama.cpp-{LLAMA_COMMIT}").rename(source)
    requirements = work / "requirements.txt"
    requirements.write_text(BUILD_TOOLS)
    _run([sys.executable, "-m", "venv", str(tools)])
    _run(
        [str(tools / "bin" / "python"), "-I", "-m", "pip", "install", "--quiet",
         "--disable-pip-version-check", "--require-hashes", "--only-binary", ":all:",
         "-r", str(requirements)]
    )  # fmt: skip
    print("hearth-ember: building llama.cpp, this takes some minutes", file=sys.stderr, flush=True)
    options = {
        "CMAKE_BUILD_TYPE": "Release", "CMAKE_C_COMPILER": gcc, "CMAKE_CXX_COMPILER": gxx,
        "CMAKE_MAKE_PROGRAM": str(tools / "bin" / "ninja"),
        "BUILD_SHARED_LIBS": "OFF", "GGML_NATIVE": "ON", "LLAMA_OPENSSL": "OFF",
        "LLAMA_BUILD_UI": "OFF", "LLAMA_USE_PREBUILT_UI": "OFF",  # both would download
        "LLAMA_BUILD_TESTS": "OFF", "LLAMA_BUILD_EXAMPLES": "OFF", "LLAMA_BUILD_APP": "OFF",
        "LLAMA_BUILD_NUMBER": LLAMA_BUILD, "LLAMA_BUILD_COMMIT": LLAMA_COMMIT[:9],
    }  # fmt: skip
    cmake = str(tools / "bin" / "cmake")
    defines = [f"-D{name}={value}" for name, value in options.items()]
    _run([cmake, "-S", str(source), "-B", str(build), "-G", "Ninja", *defines])
    _run([cmake, "--build", str(build), "--target", "llama-server", "--parallel", str(jobs)])
    return build / "bin" / "llama-server"


def _compilers() -> tuple[str, str]:
    """The host's own, or an already installed gcc-toolset."""
    places = [os.environ.get("PATH", "")]
    places += map(str, sorted(Path("/opt/rh").glob("gcc-toolset-*/root/usr/bin"), reverse=True))
    for place in places:
        gcc, gxx = shutil.which("gcc", path=place), shutil.which("g++", path=place)
        if gcc and gxx:
            return gcc, gxx
    raise SetupError("no C++ compiler found; install g++ or a gcc-toolset")


def _run(command: list[str]) -> None:
    done = subprocess.run(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    if done.returncode != 0:
        print(done.stdout.decode(errors="replace")[-4000:], file=sys.stderr)
        raise SetupError(f"{Path(command[0]).name} failed")
