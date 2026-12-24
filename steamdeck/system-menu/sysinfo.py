"""Hardware and video-decoding details for the System info screen.

Adapted from Inigo's coinops-system-menu ui/system_info.py (overview() and video_decoding()):
the same /proc and /sys readings, and the same decoder test, which plays a tiny H.264 / H.265
sample through theme_video_native.so (tv_probe) in a separate process, so a stuck driver call
can be killed instead of freezing the menu. Pi-only and health parts are left out.
"""
import json
import os
import platform
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _read(path):
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def overview():
    """[(label, value)] for processor, memory, graphics and kernel."""
    cpu = next((l.split(":", 1)[1].strip() for l in _read("/proc/cpuinfo").splitlines()
                if l.startswith("model name") and ":" in l), "") or platform.machine()
    mem = re.search(r"^MemTotal:\s+(\d+)", _read("/proc/meminfo"), re.M)
    graphics = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        driver = (device / "driver").resolve().name if (device / "driver").exists() else ""
        name = ""
        try:
            address = device.resolve().name
            if re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", address):
                out = subprocess.run(["lspci", "-mm", "-s", address], capture_output=True, text=True,
                                     timeout=2, env=dict(os.environ, LC_ALL="C"))
                fields = shlex.split(out.stdout)
                if len(fields) >= 4:
                    name = " ".join(fields[2:4])
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        name = (name or driver).replace("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD")
        if name and name not in graphics:
            graphics.append(name)
    return [("Processor", cpu or "Unavailable"),
            ("Memory", f"{int(mem[1]) / 1024 ** 2:.1f} GiB" if mem else "Unavailable"),
            ("Graphics", " / ".join(graphics[:2]) or "Unavailable"),
            ("Kernel", platform.release())]


def _probe(library, sample, timeout=4):
    with subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--probe-decoder",
                           str(library), str(sample)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return "Unavailable"
    if proc.returncode:
        return "Unavailable"
    return {"1": "Hardware", "0": "Software"}.get(out.strip(), "Unavailable")


def video_decoding(refresh=False):
    """{'h264': 'Hardware'|'Software'|'Unavailable', 'h265': ...}; cached per boot unless refresh."""
    library = HERE / "theme_video_native.so"
    samples = {c: HERE / "codec-samples" / f"{c}.mp4" for c in ("h264", "h265")}
    boot = _read("/proc/sys/kernel/random/boot_id")
    cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "coinops-sd/video-decoding.json"
    try:
        if refresh:
            raise OSError
        data = json.loads(cache.read_text())
        if data.get("boot") == boot and set(data.get("results", {})) == set(samples):
            return data["results"]
    except (OSError, ValueError, AttributeError):
        pass
    results = {}
    for codec, sample in samples.items():
        results[codec] = _probe(library, sample) if library.is_file() and sample.is_file() else "Unavailable"
    if boot and all(v != "Unavailable" for v in results.values()):
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"boot": boot, "results": results}))
        except OSError:
            pass
    return results


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--probe-decoder":
        import ctypes as C
        native = C.CDLL(sys.argv[2])
        native.tv_probe.argtypes = [C.c_char_p]
        native.tv_probe.restype = C.c_int
        print(native.tv_probe(os.fsencode(sys.argv[3])), flush=True)
    else:
        print(overview())
        print(video_decoding())
