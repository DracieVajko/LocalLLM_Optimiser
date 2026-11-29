"""Hardware detection: friendly CPU name and live memory/disk fields."""

import subprocess
from types import SimpleNamespace

from lm_optimizer.services.host import hardware as hw_mod


def _patch_psutil(monkeypatch, free_gb, disk_total, disk_free):
    import psutil

    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(available=free_gb * 1024**3, total=32 * 1024**3),
    )
    monkeypatch.setattr(
        psutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=disk_total * 1024**3, free=disk_free * 1024**3),
    )


def test_cpu_name_prefers_windows_friendly_name(monkeypatch):
    monkeypatch.setattr(hw_mod.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hw_mod.platform, "processor", lambda: "AMD64 Family 25 Model 80 Stepping 0")
    monkeypatch.setattr(hw_mod, "WMI_AVAILABLE", False)

    def fake_run(*args, **kwargs):
        return SimpleNamespace(
            returncode=0, stdout="AMD Ryzen 7 5800H with Radeon Graphics\n", stderr=""
        )

    monkeypatch.setattr(hw_mod.subprocess, "run", fake_run)
    assert hw_mod.HardwareDetector()._get_cpu_name() == "AMD Ryzen 7 5800H with Radeon Graphics"


def test_cpu_name_falls_back_to_raw_identifier(monkeypatch):
    monkeypatch.setattr(hw_mod.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hw_mod.platform, "processor", lambda: "AMD64 Family 25 Model 80")
    monkeypatch.setattr(hw_mod, "WMI_AVAILABLE", False)

    def fail(*args, **kwargs):
        raise subprocess.SubprocessError("no powershell")

    monkeypatch.setattr(hw_mod.subprocess, "run", fail)
    assert hw_mod.HardwareDetector()._get_cpu_name() == "AMD64 Family 25 Model 80"


def test_detect_reports_live_memory_and_disk_and_refreshes_cache(monkeypatch):
    monkeypatch.setattr(hw_mod.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hw_mod.platform, "processor", lambda: "Ryzen")
    monkeypatch.setattr(hw_mod, "WMI_AVAILABLE", False)
    monkeypatch.setattr(hw_mod.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    detector = hw_mod.HardwareDetector()
    monkeypatch.setattr(detector, "_detect_gpus", lambda: [])
    monkeypatch.setattr(detector, "_check_vulkan", lambda: False)
    monkeypatch.setattr(detector, "_get_cuda_version", lambda: None)

    _patch_psutil(monkeypatch, 12.5, 500.0, 40.0)
    first = detector.detect()
    assert first.mem_free_gb == 12.5
    assert first.disk_total_gb == 500.0
    assert first.disk_free_gb == 40.0

    _patch_psutil(monkeypatch, 9.25, 500.0, 30.0)
    second = detector.detect()
    assert second is first
    assert second.mem_free_gb == 9.25
    assert second.disk_free_gb == 30.0
