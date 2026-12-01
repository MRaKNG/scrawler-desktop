"""Choose an installed PyTorch environment before starting the desktop window."""

import argparse
import json
import os
import subprocess

from compute import BACKENDS, GPU_BACKENDS, PREFERENCE, ROOT, RUNTIME, backend_arguments


START_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def preferred_backend():
    try:
        backend = json.loads(PREFERENCE.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return "auto"
    return backend if isinstance(backend, str) and backend in BACKENDS else "auto"


def installed_backends():
    return {backend: python for backend in ("cpu", *GPU_BACKENDS)
            if (python := RUNTIME / backend / "Scripts" / "python.exe").is_file()}


def choose_backend(requested, installed, gpu_index=None):
    gpu_options = list(GPU_BACKENDS) if requested == "auto" else [requested]
    candidates = [(backend, backend) for backend in gpu_options if backend in GPU_BACKENDS]
    if requested in ("auto", "cpu"):
        # Accelerator wheels can also run on CPU, including existing ROCm-only installs.
        candidates.extend((environment, "cpu") for environment in installed)
    failures = []
    for environment, backend in candidates:
        if environment not in installed:
            continue
        python = installed[environment]
        command = [str(python), str(ROOT / "compute.py"), "--backend", backend]
        if gpu_index is not None:
            command.extend(("--gpu-index", str(gpu_index)))
        try:
            check = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                                   env=dict(os.environ, PYTHONIOENCODING="utf-8"), creationflags=START_FLAGS, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"{BACKENDS[backend]} · {exc}")
            continue
        if check.returncode == 0:
            return python, backend, check.stdout.strip()
        failures.append(f"{BACKENDS[backend]} · {check.stderr.strip() or f'код {check.returncode}'}")
    if failures:
        raise RuntimeError("\n".join(failures))
    backend = requested if requested in GPU_BACKENDS else "cpu"
    raise RuntimeError(f"Установите окружение командой python setup.py --backend {backend}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    backend_arguments(parser)
    parser.add_argument("--check", action="store_true", help="Report the selected device without starting the window")
    args = parser.parse_args()
    if args.gpu_index is not None and (args.gpu_index < 0 or args.backend not in GPU_BACKENDS):
        parser.error("--gpu-index requires a nonnegative index and an explicit GPU backend")
    requested = args.backend or preferred_backend()
    installed = installed_backends()
    notice = ""
    try:
        try:
            python, backend, label = choose_backend(requested, installed, args.gpu_index)
        except RuntimeError:
            if args.backend or requested in ("auto", "cpu"):
                raise
            python, backend, label = choose_backend("cpu", installed)
            notice = f"{BACKENDS[requested]} недоступен. Используется CPU."
        if args.check:
            print(label)
            if notice:
                print(notice)
            return
        command = [str(python.with_name("pythonw.exe")), str(ROOT / "app.py"), "--backend", backend]
        if args.gpu_index is not None:
            command.extend(("--gpu-index", str(args.gpu_index)))
        if notice:
            command.extend(("--startup-notice", notice))
        subprocess.Popen(command, cwd=ROOT)
    except (OSError, RuntimeError) as exc:
        if args.check:
            parser.exit(1, f"{exc}\n")
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Scrawler Desktop", str(exc), parent=root)
        root.destroy()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
