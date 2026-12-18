from typing import NamedTuple, Optional
import time

try:
    import psutil  # type: ignore
except Exception:
    psutil = None  # type: ignore

ENABLE_GPU_LOAD = True
try:
    import pynvml  # type: ignore
except Exception:
    pynvml = None  # type: ignore


class MetricsSample(NamedTuple):
    """Single telemetry snapshot returned by SystemMetrics.sample()."""
    cpuLoad: Optional[float]    # %, all cores
    gpuLoad: Optional[float]    # %, 3D/compute engine utilization (NVIDIA only)
    gpuPower: Optional[float]   # W, board/package power draw (NVIDIA only)
    ram: Optional[float]        # % of physical memory in use
    disk: Optional[float]       # % of time the disks were busy (activity, not capacity)


class SystemMetrics:
    """Polls CPU load, NVIDIA GPU load & power, RAM usage, and disk busy time."""

    def __init__(self, pollDisk: bool = False) -> None:
        """Initialize NVML handle (if available) and prime psutil CPU/disk baselines."""
        self._nvmlHandle = None
        self._pollDisk = pollDisk
        if ENABLE_GPU_LOAD and pynvml is not None:
            try:
                pynvml.nvmlInit()
                self._nvmlHandle = pynvml.nvmlDeviceGetHandleByIndex(0)
            except Exception:
                self._nvmlHandle = None

        if psutil is not None:
            try:
                psutil.cpu_percent(interval=None)
            except Exception:
                pass
            if self._pollDisk:
                try:
                    psutil.disk_io_counters()
                except Exception:
                    pass

        self._lastDisk = None

    def ensureInitialized(self) -> None:
        """Ensure NVML and disk counters are initialized on the calling thread without resetting CPU load."""
        if self._nvmlHandle is None and ENABLE_GPU_LOAD and pynvml is not None:
            try:
                pynvml.nvmlInit()
                self._nvmlHandle = pynvml.nvmlDeviceGetHandleByIndex(0)
            except Exception:
                self._nvmlHandle = None

        if psutil is not None and self._pollDisk and self._lastDisk is None:
            try:
                psutil.disk_io_counters()
            except Exception:
                pass

    @property
    def hasGpuLoad(self) -> bool:
        """Whether NVIDIA GPU utilization can be polled."""
        return self._nvmlHandle is not None

    @property
    def hasGpuPower(self) -> bool:
        """Whether NVIDIA GPU power draw (Watts) can be polled."""
        return self._nvmlHandle is not None

    def sample(self) -> MetricsSample:
        """Collect a single telemetry reading across all available backends."""
        return MetricsSample(
            self._cpuLoad(),
            self._gpuLoad(),
            self._gpuPower(),
            self._ram(),
            self._diskBusy() if self._pollDisk else None,
        )

    def shutdown(self) -> None:
        """Cleanly release NVML resources on exit."""
        if self._nvmlHandle is not None and pynvml is not None:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
            self._nvmlHandle = None

    @staticmethod
    def _cpuLoad() -> Optional[float]:
        """Return overall CPU utilization percentage or None on failure."""
        if psutil is None:
            return None
        try:
            return float(psutil.cpu_percent(interval=None))
        except Exception:
            return None

    def _gpuLoad(self) -> Optional[float]:
        """Return NVIDIA GPU core utilization percentage or None if unavailable."""
        if self._nvmlHandle is None or pynvml is None:
            return None
        try:
            return float(pynvml.nvmlDeviceGetUtilizationRates(self._nvmlHandle).gpu)
        except Exception:
            return None

    def _gpuPower(self) -> Optional[float]:
        """Return NVIDIA GPU board power draw in Watts or None if unavailable."""
        if self._nvmlHandle is None or pynvml is None:
            return None
        try:
            mw = float(pynvml.nvmlDeviceGetPowerUsage(self._nvmlHandle))
            return max(0.0, mw / 1000.0)
        except Exception:
            return None

    @staticmethod
    def _ram() -> Optional[float]:
        """Return physical memory utilization percentage or None on failure."""
        if psutil is None:
            return None
        try:
            return float(psutil.virtual_memory().percent)
        except Exception:
            return None

    def _diskBusy(self) -> Optional[float]:
        """Compute disk busy percentage over elapsed monotonic time since the prior call."""
        if psutil is None:
            return None
        try:
            io = psutil.disk_io_counters()
        except Exception:
            return None
        if io is None:
            return None

        busyMs = getattr(io, 'busy_time', None)
        now = time.monotonic()
        if busyMs is None or self._lastDisk is None:
            self._lastDisk = (now, busyMs)
            return None

        prevTime, prevBusy = self._lastDisk
        self._lastDisk = (now, busyMs)
        if prevBusy is None:
            return None

        dtMs = (now - prevTime) * 1000.0
        if dtMs <= 0:
            return None

        pct = 100.0 * (busyMs - prevBusy) / dtMs
        return max(0.0, min(100.0, pct))