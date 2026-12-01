"""Install Scrawler Desktop in the workspace under .local/scrawler-desktop."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from engine import PRESET_DIR, REVISION, RUNTIME, SOURCE
from reference_catalog import ASSETS, SYNTHINK, load_catalog, verified_asset


AMD_INDEX = "https://stable.repo.amd.com/rocm/whl-next/"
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
    if parser.parse_args().catalog_only:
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
    environment = RUNTIME / "rocm"
    python = environment / "Scripts" / "python.exe"
    uv_env = dict(os.environ, UV_CACHE_DIR=str(RUNTIME / "rocm-cache"), UV_LINK_MODE="copy", UV_HTTP_TIMEOUT="90")
    if not python.is_file():
        run("uv", "venv", "--python", sys.executable, environment, env=uv_env)
    run("uv", "pip", "install", "--python", python, "--index", AMD_INDEX,
        "torch[device-gfx1101]==2.15.0+rocm10.2.0", "numpy==2.5.3", "pillow==12.3.0", env=uv_env)
    paths = set(re.findall(r'"(ckpt[^"*]+\.pt)"', (SOURCE / "download_weights.py").read_text(encoding="utf-8")))
    for path in sorted(paths):
        download(WEIGHTS + path, SOURCE / path)
    mathjax = SOURCE / "tools" / "mathjax"
    # Keep the upstream MathJax API and install the patched XML dependencies.
    shutil.copyfile(Path(__file__).with_name("mathjax-package-lock.json"), mathjax / "package-lock.json")
    run("npm.cmd", "ci", "--no-audit", "--no-fund", cwd=mathjax,
        env=dict(os.environ, npm_config_cache=str(RUNTIME / "npm-cache")))
    try:
        install_catalog()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"The optional Synthink catalog is unavailable: {exc}", file=sys.stderr)
    run(python, "-c", "from engine import Engine; print(Engine().adapter)", cwd=Path(__file__).resolve().parent)
    print("Ready. Open Scrawler Desktop.vbs from the project folder.")


if __name__ == "__main__":
    main()
