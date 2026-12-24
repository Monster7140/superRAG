"""Finds out what this computer can do."""
from __future__ import annotations

import csv
import io
import os
import platform
import shutil
import subprocess
from functools import lru_cache

import psutil

_NOWIN = 0x08000000 if os.name == "nt" else 0  # no console window flashes on Windows


def run_quiet(cmd, timeout=15) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=_NOWIN)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe and os.name == "nt":
        p = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        exe = p if os.path.exists(p) else None
    return exe


def gpus() -> list[dict]:
    exe = _nvidia_smi()
    if not exe:
        return []
    out = run_quiet([exe, "--query-gpu=index,name,memory.total,memory.used,driver_version,utilization.gpu,temperature.gpu",
                     "--format=csv,noheader,nounits"])
    found = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) < 7:
            continue
        num = lambda s: int(float(s)) if s.strip().replace(".", "", 1).isdigit() else 0
        r = [c.strip() for c in row]
        found.append({"index": num(r[0]), "name": r[1], "vram_mb": num(r[2]), "used_mb": num(r[3]),
                      "driver": r[4], "load": num(r[5]), "temp": num(r[6])})
    return found


@lru_cache(maxsize=1)
def _cpu_name() -> str:
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    else:
        try:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def detect() -> dict:
    vm = psutil.virtual_memory()
    g = gpus()
    best = max(g, key=lambda x: x["vram_mb"], default=None)
    return {
        "os": f"{platform.system()} {platform.release()}", "cpu": _cpu_name(),
        "cores": psutil.cpu_count(logical=False) or psutil.cpu_count() or 4,
        "threads": psutil.cpu_count() or 4,
        "ram_mb": vm.total // 2**20, "ram_used_mb": (vm.total - vm.available) // 2**20,
        "cpu_load": psutil.cpu_percent(None),
        "gpus": g, "gpu": best, "vram_mb": best["vram_mb"] if best else 0,
    }


def tier(vram_mb: int) -> int:
    """Marketing size in GB: a '12 GB' card reports a little under or over 12288 MB."""
    for size in (80, 48, 32, 24, 16, 12, 10, 8, 6, 4):
        if vram_mb >= size * 1024 * 0.93:
            return size
    return 0
