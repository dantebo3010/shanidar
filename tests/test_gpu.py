"""Any-vendor GPUs: detection on each OS (fixtures), memory sizing, and the CPU fallback when the GPU won't start."""
import json

import pytest

from shanidar.runner import engine, gpu, store
from shanidar.worker import probe
from tests.test_runner import FAKE, install

# ---- Windows (display adapter registry values, as read from the real registry) ----------------------------------

LAPTOP = [  # this dev laptop: an NVIDIA card plus the Ryzen's Radeon iGPU
    {"DriverDesc": "NVIDIA GeForce RTX 3070 Laptop GPU", "MatchingDeviceId": "pci\\ven_10de&dev_249d&subsys_20141a58",
     "HardwareInformation.qwMemorySize": 8589934592, "HardwareInformation.MemorySize": 4293918720},
    {"DriverDesc": "AMD Radeon(TM) Graphics", "MatchingDeviceId": "PCI\\VEN_1002&DEV_1638&SUBSYS_20141A58&REV_C4",
     "HardwareInformation.qwMemorySize": 536870912, "HardwareInformation.MemorySize": 536870912}]
RADEON = [{"DriverDesc": "AMD Radeon RX 7800 XT", "MatchingDeviceId": "PCI\\VEN_1002&DEV_747E",
           "HardwareInformation.qwMemorySize": 17163091968},
          {"DriverDesc": "Microsoft Basic Display Adapter", "MatchingDeviceId": "ROOT\\BasicDisplay"}]


def test_windows_picks_the_strongest_real_gpu_and_its_real_vram():
    d = gpu.parse_windows(LAPTOP)
    assert d["vendor"] == "nvidia" and d["memory_mb"] == 8192          # the 64-bit value, not the 4 GB-capped one
    r = gpu.parse_windows(RADEON)
    assert r == {"vendor": "amd", "name": "AMD Radeon RX 7800 XT", "memory_mb": 16368, "unified": False,
                 "source": "registry"}
    old = gpu.parse_windows([{"DriverDesc": "AMD Radeon RX 580", "MatchingDeviceId": "PCI\\VEN_1002&DEV_67DF",
                              "HardwareInformation.MemorySize": (8 * 2**30 - 1).to_bytes(8, "little")}])
    assert old["memory_mb"] == 8191                                     # older drivers store bytes
    assert gpu.parse_windows([RADEON[1]])["vendor"] == "none"           # only a virtual adapter
    assert gpu.parse_windows([])["vendor"] == "none"


# ---- Linux (/sys/class/drm) ---------------------------------------------------------------------------------------

def drm(tmp_path, cards):
    root = tmp_path / "drm"
    for name, vendor, vram in cards:
        dev = root / name / "device"
        dev.mkdir(parents=True)
        (dev / "vendor").write_text(vendor + "\n")
        if vram is not None:
            (dev / "mem_info_vram_total").write_text(str(vram) + "\n")
    (root / "card0-HDMI-A-1").mkdir(parents=True, exist_ok=True)       # a connector, not a card
    return root


def test_linux_sysfs(tmp_path):
    d = gpu.parse_linux(drm(tmp_path, [("card0", "0x8086", None), ("card1", "0x1002", 12 * 2**30)]))
    assert d["vendor"] == "amd" and d["memory_mb"] == 12288 and d["source"] == "sysfs"
    assert gpu.parse_linux(drm(tmp_path / "x", [("card0", "0x8086", None)]))["vendor"] == "intel"
    assert gpu.parse_linux(tmp_path / "nothing")["vendor"] == "none"


# ---- macOS (sysctl) ------------------------------------------------------------------------------------------------

def test_macos_sysctl(monkeypatch):
    m = gpu.parse_macos({"hw.optional.arm64": "1", "machdep.cpu.brand_string": "Apple M2 Pro", "hw.memsize": str(32 * 2**30)})
    assert m == {"vendor": "apple", "name": "Apple M2 Pro", "memory_mb": 32768, "unified": True, "source": "sysctl"}
    monkeypatch.delenv("SHANIDAR_GPU_MEMORY_MB", raising=False)
    assert gpu.usable_mb(m) == int(32768 * gpu.APPLE_SHARE)            # unified: only a share is the model's
    assert gpu.parse_macos({"hw.optional.arm64": "0", "machdep.cpu.brand_string": "Intel Core i7"})["vendor"] == "none"
    monkeypatch.setenv("SHANIDAR_GPU_MEMORY_MB", "20000")
    assert gpu.usable_mb(m) == 20000                                    # the owner's override


def test_memory_feeds_the_context_size(monkeypatch):
    monkeypatch.delenv("SHANIDAR_GPU_MEMORY_MB", raising=False)
    monkeypatch.setattr(gpu, "detect", lambda: gpu.parse_windows(RADEON))
    assert engine.gpu_free_mb("vulkan") == int(16368 * engine.VULKAN_HEADROOM)   # headroom for the desktop
    monkeypatch.setattr(gpu, "detect", lambda: gpu.parse_macos({"hw.optional.arm64": "1", "hw.memsize": str(16 * 2**30)}))
    assert engine.gpu_free_mb("metal") == int(int(16384 * gpu.APPLE_SHARE) * engine.VULKAN_HEADROOM)
    monkeypatch.setattr(gpu, "detect", gpu._none)
    assert engine.gpu_free_mb("vulkan") is None                        # unknown: a modest context, not a guess


def test_probe_reports_amd_and_apple(monkeypatch):
    monkeypatch.setattr(probe, "_nvidia", lambda: None)
    monkeypatch.delenv("SHANIDAR_GPU_MEMORY_MB", raising=False)
    monkeypatch.setattr(gpu, "detect", lambda: gpu.parse_windows(RADEON))
    p = probe.gpu()
    assert p["accelerator"] == "vulkan" and p["gpu_vendor"] == "amd" and p["vram_gb"] == 16.0
    monkeypatch.setattr(gpu, "detect", lambda: gpu.parse_macos({"hw.optional.arm64": "1", "hw.memsize": str(16 * 2**30),
                                                                 "machdep.cpu.brand_string": "Apple M3"}))
    p = probe.gpu()
    assert p["accelerator"] == "metal" and p["unified_memory"] is True and p["gpu_name"] == "Apple M3"
    monkeypatch.setattr(gpu, "detect", gpu._none)
    assert probe.gpu()["accelerator"] == "none"


# ---- GPU won't start: one retry on the CPU, remembered --------------------------------------------------------------

@pytest.fixture
def vulkan_engine(monkeypatch, tmp_path):
    monkeypatch.setenv("SHANIDAR_LLAMA_SERVER", str(FAKE))
    monkeypatch.setenv("FAKE_LLAMA_LOG", str(tmp_path / "req.jsonl"))
    monkeypatch.setattr(gpu, "detect", lambda: gpu.parse_windows(RADEON))
    e = engine.Engine(backend="vulkan", idle_s=0)
    yield e
    e.stop()


def test_gpu_failure_falls_back_to_cpu_and_is_remembered(vulkan_engine, monkeypatch, tmp_path):
    install("gemma3:4b")
    monkeypatch.setenv("FAKE_LLAMA_GPU_FAIL", "1")
    vulkan_engine.ensure("gemma3:4b")                                  # GPU start fails -> CPU, still answers
    st = vulkan_engine.status()
    assert st["running"] and st["backend"] == "cpu" and "failed to start on the vulkan GPU" in st["note"]
    assert engine.gpu_failures()["gemma3:4b"]["backend"] == "vulkan"
    assert "failed to allocate" in engine.gpu_failures()["gemma3:4b"]["error"]
    vulkan_engine.stop()
    monkeypatch.delenv("FAKE_LLAMA_GPU_FAIL")
    vulkan_engine.ensure("gemma3:4b")                                  # next time: straight to the CPU
    assert vulkan_engine.status()["backend"] == "cpu" and "--retry-gpu" in vulkan_engine.status()["note"]
    vulkan_engine.stop()
    engine.forget_gpu_failure("gemma3:4b")                             # shanidar run gemma3:4b --retry-gpu
    vulkan_engine.ensure("gemma3:4b")
    assert vulkan_engine.status()["backend"] == "vulkan" and vulkan_engine.status()["note"] is None


def test_cpu_retry_failing_too_is_reported(vulkan_engine, monkeypatch):
    install("broken:1b", model_file="broken.gguf")
    with pytest.raises(engine.EngineError, match="failed to load model"):
        vulkan_engine.ensure("broken:1b")                              # a broken model fails on the CPU too


def test_forced_cpu(vulkan_engine, monkeypatch):
    install("gemma3:4b")
    monkeypatch.setenv("SHANIDAR_RUNNER_CPU", "1")
    vulkan_engine.ensure("gemma3:4b")
    assert vulkan_engine.status()["backend"] == "cpu" and vulkan_engine.status()["note"] is None


def test_apple_silicon_cpu_fallback_uses_the_metal_build(monkeypatch, tmp_path):
    """Macs have one llama.cpp build (Metal), which also runs with -ngl 0. Asking for "cpu" must reuse it,
    or the CPU fallback after a Metal failure would crash (it did, on GitHub's macOS runner)."""
    from shanidar.runner import catalog, store
    monkeypatch.setattr(store, "HOME", tmp_path)
    monkeypatch.setattr(store, "host_key", lambda: "darwin-arm64")
    root = tmp_path / "llama" / f"{catalog.LLAMA_TAG}-metal"
    exe = root / "llama-x" / "llama-server"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    (root / ".complete").write_text("")
    assert store.server_binary("cpu") == exe
    monkeypatch.setattr(store, "host_key", lambda: "linux-riscv64")
    with pytest.raises(store.StoreError):
        store.server_binary("cpu")
