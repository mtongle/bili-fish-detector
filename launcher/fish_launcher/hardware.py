"""Best-effort local hardware facts; acceleration requires runtime evidence."""
from __future__ import annotations

import csv
import io
import json
import platform
import subprocess
from typing import Callable


def run_command(command: list[str], timeout: float = 2.0):
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def parse_apple_displays(text: str) -> list[dict]:
    data = json.loads(text)
    result = []
    for item in data.get("SPDisplaysDataType", []):
        name = str(item.get("sppci_model") or item.get("_name") or "Apple GPU")
        vendor = "Apple" if "apple" in (name + str(item.get("sppci_vendor", "")) + str(item.get("spdisplays_vendor", ""))).lower() else "unknown"
        fields = []
        def collect(value):
            if isinstance(value, dict):
                for key, nested in value.items():
                    if "metal" in key.lower():
                        fields.append(str(nested))
                    collect(nested)
            elif isinstance(value, list):
                for nested in value:
                    collect(nested)
        collect(item)
        metal = " ".join(fields)
        metal_present = bool(metal and not any(word in metal.lower() for word in ("unsupported", "not supported")))
        result.append({"vendor": vendor, "name": name, "backend_present": metal_present,
                       "backend_usable": None, "accelerated": False,
                       "hardware_backend": "metal" if metal_present else "unknown",
                       "reason": "Metal hardware is present; no positive runtime acceleration evidence." if metal_present
                       else "Display reported, but Metal presence is unknown."})
    return result


def parse_nvidia_smi(text: str) -> list[dict]:
    result = []
    for row in csv.reader(io.StringIO(text)):
        if not row or not row[0].strip():
            continue
        row = [item.strip() for item in row]
        result.append({"vendor": "NVIDIA", "name": row[0], "uuid": row[1] if len(row) > 1 else None,
                       "driver_version": row[2] if len(row) > 2 else None,
                       "memory_mb": row[3] if len(row) > 3 else None,
                       "backend_present": True, "backend_usable": None, "accelerated": False,
                       "hardware_backend": "cuda",
                       "reason": "nvidia-smi detected a driver/GPU; backend usability and runtime acceleration are unverified."})
    return result


def _runtime_vram(runtime: dict | None, model: str) -> tuple[int, str | None]:
    for item in (runtime or {}).get("models", []):
        if not isinstance(item, dict) or item.get("name", item.get("model")) != model:
            continue
        try:
            amount = int(item.get("size_vram") or 0)
        except (TypeError, ValueError):
            continue
        if amount > 0:
            return amount, item.get("runner")
    return 0, None


def detect_hardware(*, provider: str, model: str, runtime: dict | None = None,
                    runner: Callable = run_command, system: str | None = None,
                    arch: str | None = None, cpu: str | None = None) -> dict:
    system = system or platform.system()
    arch = arch or platform.machine()
    cpu = cpu or platform.processor() or arch
    report = {"os": system, "arch": arch, "cpu": cpu, "gpus": [],
              "selected_backend": "cpu", "fallback": "cpu", "reason": "No GPU detected; CPU fallback is available."}
    probe_unknown = []
    if system == "Darwin":
        try:
            brand = runner(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=2.0)
            if brand.returncode == 0 and brand.stdout.strip():
                report["cpu"] = brand.stdout.strip()
            displays = runner(["system_profiler", "SPDisplaysDataType", "-json"], timeout=3.0)
            if displays.returncode != 0:
                raise RuntimeError("system_profiler failed")
            report["gpus"] = parse_apple_displays(displays.stdout)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            probe_unknown.append(f"Apple GPU probe unavailable: {type(exc).__name__}")
    else:
        try:
            nvidia = runner(["nvidia-smi", "--query-gpu=name,uuid,driver_version,memory.total",
                             "--format=csv,noheader,nounits"], timeout=2.0)
            if nvidia.returncode == 0:
                report["gpus"] = parse_nvidia_smi(nvidia.stdout)
            else:
                probe_unknown.append("nvidia-smi failed; GPU facts are unknown.")
        except FileNotFoundError:
            pass  # Normal CPU-only installation.
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            probe_unknown.append(f"GPU probe unavailable: {type(exc).__name__}")
    amount, runtime_runner = _runtime_vram(runtime, model) if provider == "ollama" else (0, None)
    gpus = report["gpus"]
    if provider == "embedded":
        report["reason"] = "Embedded OnnxEmbedder explicitly uses CPUExecutionProvider."
        for gpu in gpus:
            gpu["backend_usable"] = False
            gpu["reason"] = "Hardware exists; this embedded ONNX provider uses CPUExecutionProvider."
    elif amount > 0 and len(gpus) == 1 and gpus[0]["backend_present"]:
        gpu = gpus[0]
        gpu.update(backend_usable=True, accelerated=True,
                   reason=f"Ollama /api/ps for exact model reports size_vram={amount}; runner={runtime_runner or 'unspecified'}.")
        report["selected_backend"] = gpu["hardware_backend"]
        report["reason"] = gpu["reason"]
    elif amount > 0:
        report["selected_backend"] = "gpu"
        report["reason"] = f"Ollama reports size_vram={amount}; per-GPU attribution is unknown."
    elif provider == "openai":
        report["reason"] = "OpenAI-compatible provider execution location is remote; local acceleration is not claimed."
    elif gpus:
        report["reason"] = "GPU hardware detected; no positive runtime acceleration evidence."
    if probe_unknown:
        report["probe_state"] = "unknown"
        report["probe_reason"] = "GPU probe state unknown: " + "; ".join(probe_unknown)
        if not gpus:
            report["reason"] = report["probe_reason"]
    else:
        report["probe_state"] = "detected" if gpus else "cpu"
    return report
