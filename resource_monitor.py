"""Low-overhead process resource sampling for periodic Core diagnostics."""

import ctypes
import os
from pathlib import Path
import stat
import sys
import time
from typing import Callable, Dict, Optional


def get_process_memory_mb() -> Dict[str, Optional[float]]:
    """Return resident and private memory in MiB where the platform exposes them."""
    if os.name == "nt":
        size_t = ctypes.c_size_t

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", size_t),
                ("WorkingSetSize", size_t),
                ("QuotaPeakPagedPoolUsage", size_t),
                ("QuotaPagedPoolUsage", size_t),
                ("QuotaPeakNonPagedPoolUsage", size_t),
                ("QuotaNonPagedPoolUsage", size_t),
                ("PagefileUsage", size_t),
                ("PeakPagefileUsage", size_t),
                ("PrivateUsage", size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ProcessMemoryCounters),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        process_handle = kernel32.GetCurrentProcess()
        succeeded = psapi.GetProcessMemoryInfo(
            process_handle,
            ctypes.byref(counters),
            counters.cb,
        )
        if not succeeded:
            raise ctypes.WinError()
        return {
            "resident_mb": counters.WorkingSetSize / (1024 * 1024),
            "private_mb": counters.PrivateUsage / (1024 * 1024),
        }

    import resource

    max_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_bytes = max_rss if sys.platform == "darwin" else max_rss * 1024
    return {"resident_mb": rss_bytes / (1024 * 1024), "private_mb": None}


def get_directory_size_bytes(directory: str) -> int:
    """Return file bytes under a data directory without following symlinks."""
    root = Path(directory)
    try:
        root_stat = root.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISLNK(root_stat.st_mode):
        return 0
    if not stat.S_ISDIR(root_stat.st_mode):
        raise NotADirectoryError(directory)

    def raise_walk_error(error: OSError) -> None:
        if isinstance(error, FileNotFoundError):
            return
        raise error

    total = 0
    for current, directories, filenames in os.walk(
        root,
        followlinks=False,
        onerror=raise_walk_error,
    ):
        directories[:] = [
            name for name in directories
            if not (Path(current) / name).is_symlink()
        ]
        for filename in filenames:
            path = Path(current) / filename
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                # Files may disappear while the database is being measured.
                continue
    return total


class ProcessResourceMonitor:
    """Log process memory and CPU usage no more often than the configured interval."""

    def __init__(
        self,
        interval_sec: int,
        *,
        clock: Callable[[], float] | None = None,
        cpu_clock: Callable[[], float] | None = None,
    ):
        if interval_sec < 1:
            raise ValueError("interval_sec must be positive")
        self.interval_sec = interval_sec
        self._clock = clock or time.monotonic
        self._cpu_clock = cpu_clock or time.process_time
        self._last_attempt_at = None
        self._last_sample_at = None
        self._last_cpu_time = None

    def log_if_due(self, logger, *, force: bool = False) -> bool:
        now = self._clock()
        if (
            not force
            and self._last_attempt_at is not None
            and now - self._last_attempt_at < self.interval_sec
        ):
            return False

        self._last_attempt_at = now
        try:
            memory = get_process_memory_mb()
            cpu_time = self._cpu_clock()
        except Exception:
            logger.exception("プロセスのリソース使用量を取得できませんでした。")
            return False

        cpu_percent = None
        if self._last_cpu_time is not None:
            elapsed = now - self._last_sample_at
            if elapsed > 0:
                cpu_percent = max(0.0, (cpu_time - self._last_cpu_time) / elapsed * 100)

        self._last_sample_at = now
        self._last_cpu_time = cpu_time
        logger.info(
            "プロセス負荷: pid=%d resident_mb=%.1f private_mb=%s cpu_percent_one_core=%s",
            os.getpid(),
            memory["resident_mb"],
            "n/a" if memory["private_mb"] is None else f"{memory['private_mb']:.1f}",
            "n/a" if cpu_percent is None else f"{cpu_percent:.1f}",
        )
        return True
