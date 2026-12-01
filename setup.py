"""Install Scrawler Desktop in the workspace under .local/scrawler-desktop."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile

from compute import GPU_BACKENDS, ROOT, RUNTIME
from engine import PRESET_DIR, REVISION, SOURCE
from reference_catalog import ASSETS, SYNTHINK, load_catalog, verified_asset


AMD_INDEX = "https://stable.repo.amd.com/rocm/whl-next/"
PYTORCH_INDEX = "https://download.pytorch.org/whl/"
WEIGHTS = "https://huggingface.co/levossadtchi/Scrawler-open/resolve/877ff5905a1d6fe4e2097d78c97046040ee15eae/"


def run(*args, cwd=None, env=None):
    subprocess.run([str(arg) for arg in args], cwd=cwd, env=env, check=True)


def download(url, path):
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    run("curl.exe", "--fail", "--location", "--retry", "2", "--output", partial, url)
    partial.replace(path)


def install_catalog():
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        path = PRESET_DIR / name
        try:
            verified_asset(path, name)
        except (OSError, ValueError):
            partial = path.with_suffix(path.suffix + ".part")
            run("curl.exe", "--fail", "--location", "--retry", "2", "--max-time", "20", "--output", partial, SYNTHINK + name)
            verified_asset(partial, name)
            partial.replace(path)
    load_catalog.cache_clear()
    print(f"Synthink reference catalog: {len(load_catalog(PRESET_DIR).presets)} presets.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-only", action="store_true", help="Install the Synthink handwriting samples only")
    parser.add_argument("--backend", choices=("cpu", *GPU_BACKENDS), default="cpu", help="PyTorch build to install")
    parser.add_argument("--amd-target", help="ROCm GPU architecture, e.g. gfx1101 (default: all packaged architectures)")
    parser.add_argument("--cuda-runtime", choices=("cu126", "cu130"), help="NVIDIA CUDA build (default: cu126)")
    args = parser.parse_args()
    if args.amd_target and (args.backend != "rocm" or not re.fullmatch(r"gfx[0-9a-f]{3,4}", args.amd_target)):
        parser.error("--amd-target requires --backend rocm and a GPU identifier such as gfx1101")
    if args.cuda_runtime and args.backend != "cuda":
        parser.error("--cuda-runtime requires --backend cuda")
    if args.catalog_only:
        install_catalog()
        return
    if os.name != "nt" or sys.version_info[:2] != (3, 14):
        raise RuntimeError("Run setup using Windows Python 3.14 x64 with Tcl/Tk.")
    for command in ("uv", "curl.exe", "node", "npm.cmd"):
        if not shutil.which(command):
            raise RuntimeError(f"Required program was not found: {command}")
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if not (SOURCE / "download_weights.py").is_file():
        archive = RUNTIME / "source.zip"
        download(f"https://codeload.github.com/Levos06/Scrawler-open/zip/{REVISION}", archive)
        with zipfile.ZipFile(archive) as package:
            package.extractall(RUNTIME)
    environment = RUNTIME / args.backend
    if args.backend == "rocm":
        index = AMD_INDEX
        torch_package = f"torch[device-{args.amd_target or 'all'}]==2.15.0+rocm10.2.0"
    else:
        variant = (args.cuda_runtime or "cu126") if args.backend == "cuda" else args.backend
        version = "2.14.1" if args.backend == "cuda" else "2.15.0"
        index = PYTORCH_INDEX + variant
        torch_package = f"torch=={version}+{variant}"
    python = environment / "Scripts" / "python.exe"
    cache = "rocm-cache" if args.backend == "rocm" else "torch-cache"
    uv_env = dict(os.environ, UV_CACHE_DIR=str(RUNTIME / cache), UV_LINK_MODE="copy", UV_HTTP_TIMEOUT="90")
    if not python.is_file():
        run("uv", "venv", "--python", sys.executable, environment, env=uv_env)
    run("uv", "pip", "install", "--python", python, "--index", index,
        torch_package, "numpy==2.5.3", "pillow==12.3.0", env=uv_env)
    paths = set(re.findall(r'"(ckpt[^"*]+\.pt)"', (SOURCE / "download_weights.py").read_text(encoding="utf-8")))
    for path in sorted(paths):
        download(WEIGHTS + path, SOURCE / path)
    mathjax = SOURCE / "tools" / "mathjax"
    # Keep the upstream MathJax API and install the patched XML dependencies.
    lock = mathjax / "package-lock.json"
    expected_lock = (ROOT / "mathjax-package-lock.json").read_bytes()
    if not lock.is_file() or lock.read_bytes() != expected_lock:
        lock.write_bytes(expected_lock)
    run("npm.cmd", "ci", "--no-audit", "--no-fund", cwd=mathjax,
        env=dict(os.environ, npm_config_cache=str(RUNTIME / "npm-cache")))
    try:
        install_catalog()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"The optional Synthink catalog is unavailable: {exc}", file=sys.stderr)
    run(python, ROOT / "compute.py", "--backend", args.backend, cwd=ROOT, env=dict(os.environ, PYTHONUTF8="1"))
    print("Ready. Open Scrawler Desktop.vbs from the project folder.")


if __name__ == "__main__":
    main()
