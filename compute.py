"""PyTorch devices and the local environments used by Scrawler Desktop."""

import argparse
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".local" / "scrawler-desktop"
PREFERENCE = RUNTIME / "compute-settings.json"
GPU_BACKENDS = {"cuda": "NVIDIA CUDA", "rocm": "AMD ROCm", "xpu": "Intel XPU"}
BACKENDS = {"auto": "Автоматически", "cpu": "CPU", **GPU_BACKENDS}


def backend_arguments(parser):
    parser.add_argument("--backend", choices=BACKENDS, help="PyTorch backend (default: automatic)")
    parser.add_argument("--gpu-index", type=int, help="Zero-based adapter index in the selected GPU backend")


def select_device(torch, backend="auto", gpu_index=None):
    if gpu_index is not None and (gpu_index < 0 or backend == "cpu"):
        raise ValueError("Укажите неотрицательный индекс для режима GPU.")
    if torch.version.hip:
        installed_gpu = "rocm"
    elif torch.version.cuda:
        installed_gpu = "cuda"
    elif getattr(torch.version, "xpu", None):
        installed_gpu = "xpu"
    else:
        installed_gpu = None

    if backend != "cpu" and installed_gpu and backend in ("auto", installed_gpu):
        api_name = "xpu" if installed_gpu == "xpu" else "cuda"
        api = getattr(torch, api_name)
        if installed_gpu == "rocm" and os.name == "nt":
            # MIOpen search can stall on Windows. The ATen kernels still run on the GPU.
            torch.backends.cudnn.enabled = False
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
        failures = []
        count = api.device_count()
        if gpu_index is not None and gpu_index >= count:
            raise RuntimeError(f"GPU с индексом {gpu_index} отсутствует. Обнаружено устройств: {count}.")
        indices = range(count) if gpu_index is None else (gpu_index,)
        for index in indices:
            device = f"{api_name}:{index}"
            try:
                # Exercise operators used by Scrawler, including synchronization back to the host.
                with api.device(index):
                    probe = torch.eye(8, device=device)
                    line = torch.nn.functional.conv1d(probe[None, :1], probe.new_ones((1, 1, 1)))
                    tokens = probe[None, None, :, :]
                    attention = torch.nn.functional.scaled_dot_product_attention(tokens, tokens, tokens)
                    attention_sum = attention.sum().item()
                    if (probe @ probe).sum().item() != 8 or line.sum().item() != 1 or not 7.999 < attention_sum < 8.001:
                        raise RuntimeError("Вычислительная проверка не прошла.")
                release = {"rocm": torch.version.hip, "cuda": torch.version.cuda,
                           "xpu": getattr(torch.version, "xpu", None)}[installed_gpu]
                if installed_gpu == "rocm":
                    release = torch.__version__.partition("+rocm")[2] or release
                label = f"{api.get_device_name(index)} · {GPU_BACKENDS[installed_gpu]}"
                return device, f"{label} {release}" if release else label
            except (RuntimeError, OSError) as exc:
                failures.append(f"GPU {index}: {exc}")
        if backend != "auto" or gpu_index is not None:
            detail = "\n".join(failures) or "Совместимые устройства и драйверы не обнаружены."
            raise RuntimeError(f"{GPU_BACKENDS[installed_gpu]}: {detail}")
    elif backend in GPU_BACKENDS or gpu_index is not None:
        label = BACKENDS[backend]
        raise RuntimeError(f"Эта сборка PyTorch не предоставляет {label}. Установите нужное окружение через setup.py.")

    torch.set_num_threads(min(os.cpu_count() or 1, 8))
    return "cpu", f"CPU · {torch.get_num_threads()} потоков"


if __name__ == "__main__":
    import torch

    parser = argparse.ArgumentParser(description="Check a PyTorch compute device.")
    backend_arguments(parser)
    args = parser.parse_args()
    try:
        _, label = select_device(torch, args.backend or "auto", args.gpu_index)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(label)
