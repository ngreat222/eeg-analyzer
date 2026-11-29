"""Build and include BIAP's relocatable Windows x64 EEG model runtime.

Run on Windows with uv installed:
    python scripts/build_brain_runtime.py --build D:/build/biap-brain-runtime
Set BIAP_BRAIN_RUNTIME to reuse that verified directory for subsequent builds.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parent
EMBED = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip"
# SHA2_256 published in the archive's python.org Sigstore bundle.
EMBED_SHA256 = "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0"
LOCK = SCRIPTS / "brain-requirements-win64.txt"
MANIFEST = "runtime-packages.json"


def check_runtime(root):
    root = Path(root)
    python = root / "python.exe"
    tested = subprocess.check_output(
        [str(python), "-I", "-B", str(SCRIPTS / "verify_brain_runtime.py")], encoding="utf8")
    report = json.loads(tested)
    report["interpreter_source"] = EMBED
    report["interpreter_sha256"] = EMBED_SHA256
    (root / MANIFEST).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")


def build_windows_runtime(destination):
    if os.name != "nt":
        raise RuntimeError("Build this Windows x64 runtime on Windows.")
    dest = Path(destination).resolve()
    if dest.exists():
        check_runtime(dest)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent, prefix=".biap-runtime-") as temp:
        temp = Path(temp)
        archive = temp / "python-embed.zip"
        with urlopen(EMBED, timeout=120) as stream, archive.open("wb") as f:
            shutil.copyfileobj(stream, f)
        with archive.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != EMBED_SHA256:
                raise ValueError("Python embedded distribution digest mismatch")
        root = temp / "brain-runtime"
        with ZipFile(archive) as z:
            z.extractall(root)
        (root / "python313._pth").write_text(
            "python313.zip\n.\nLib/site-packages\nimport site\n", encoding="ascii")
        subprocess.run(["uv", "pip", "install", "--no-config", "--python", str(root / "python.exe"),
                        "--target", str(root / "Lib/site-packages"), "--only-binary", ":all:", "--require-hashes",
                        "--default-index", "https://pypi.org/simple", "-r", str(LOCK)], check=True)
        check_runtime(root)
        root.rename(dest)


def include_windows_runtime(bundle):
    bundle = Path(bundle).resolve()
    destination = bundle / "brain-runtime"
    configured = os.environ.get("BIAP_BRAIN_RUNTIME")
    if not configured:
        build_windows_runtime(destination)
        return
    source = Path(configured).resolve()
    if source == destination:
        check_runtime(source)
        return
    if not (source / MANIFEST).is_file():
        raise RuntimeError(f"Run build_brain_runtime.py --build \"{source}\" to verify the model runtime.")
    # pyinstaller creates a fresh bundle. Do not mix dependencies from different builds.
    if destination.exists():
        raise FileExistsError(f"Destination already contains a model runtime: {destination}")
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    check_runtime(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--build", type=Path)
    options.add_argument("--include", type=Path)
    args = parser.parse_args()
    if args.build:
        build_windows_runtime(args.build)
    else:
        include_windows_runtime(args.include)
