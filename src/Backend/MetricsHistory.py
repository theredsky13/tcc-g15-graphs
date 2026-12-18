from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

CHANNELS = ('cpuTemp', 'gpuTemp', 'cpuRpm', 'gpuRpm', 'cpuLoad', 'gpuLoad', 'gpuPower')

MODE_CODE_TO_NAME: Dict[int, str] = {
    0: 'Balanced',
    1: 'Quiet',
    2: 'Battery',
    3: 'G-Mode',
    4: 'Custom',
}
MODE_NAME_TO_CODE: Dict[str, int] = {
    'Balanced': 0,
    'Quiet': 1,
    'Battery': 2,
    'G-Mode': 3,
    'G_Mode': 3,
    'Custom': 4,
}


class MetricsHistory:
    """Session-long, append-only history of all graphed channels."""

    def __init__(self, maxSamples: int = 86400, initialCapacity: int = 4096) -> None:
        """Allocate pre-sized NumPy buffers and caches for timestamps, modes, and channels."""
        self._max = max(16, maxSamples)
        self._cap = min(self._max, max(16, initialCapacity))
        self._n = 0
        self._ts = np.zeros(self._cap, dtype=np.float64)
        self._modeCodes = np.zeros(self._cap, dtype=np.uint8)
        self._vals = np.full((len(CHANNELS), self._cap), np.nan, dtype=np.float32)
        self._index = {k: i for i, k in enumerate(CHANNELS)}
        self._spansCache: List[Tuple[float, float, int]] = []
        self._spansDirty: bool = True
        self._minMaxCache: Dict[Tuple[Tuple[str, ...], int, int, int], Optional[Tuple[float, float]]] = {}

    def __len__(self) -> int:
        """Return the number of recorded samples."""
        return self._n

    @property
    def ts(self) -> np.ndarray:
        """Return active 1D timestamp array of length N."""
        return self._ts[:self._n]

    @property
    def modeCodes(self) -> np.ndarray:
        """Return active 1D thermal mode code array of length N."""
        return self._modeCodes[:self._n]

    def append(self, ts: float, values: Dict[str, Optional[float]], modeName: str) -> None:
        """Append a single timestamped telemetry sample and incrementally update mode spans."""
        if self._n == self._cap:
            if self._cap < self._max:
                self._grow()
            else:
                self._dropOldest()

        i = self._n
        code = MODE_NAME_TO_CODE.get(modeName, 0)
        self._ts[i] = ts
        self._modeCodes[i] = code
        for key, row in self._index.items():
            v = values.get(key)
            self._vals[row, i] = np.nan if v is None else float(v)
        self._n += 1
        self._minMaxCache.clear()
        self._spansDirty = True

    def modeNameAt(self, idx: int) -> str:
        """Return the thermal mode name at sample index `idx`."""
        if self._n == 0:
            return 'Balanced'
        clamped = max(0, min(self._n - 1, idx))
        return MODE_CODE_TO_NAME.get(int(self._modeCodes[clamped]), 'Balanced')

    def values(self, key: str) -> np.ndarray:
        """Return the active 1D float32 array for channel `key`."""
        return self._vals[self._index[key], :self._n]

    def latest(self, key: str) -> Optional[float]:
        """Return the latest finite float value for channel `key`, or None."""
        if self._n == 0:
            return None
        v = float(self._vals[self._index[key], self._n - 1])
        return None if np.isnan(v) else v

    def hasData(self, key: str) -> bool:
        """Return True if channel `key` has at least one finite value."""
        return bool(self._n) and bool(np.isfinite(self.values(key)).any())

    def indexNear(self, x: float) -> Optional[int]:
        """Return the index of the sample closest in timestamp to `x`."""
        if self._n == 0:
            return None
        ts = self.ts
        i = int(np.searchsorted(ts, x))
        if i <= 0:
            return 0
        if i >= self._n:
            return self._n - 1
        return i if (ts[i] - x) < (x - ts[i - 1]) else i - 1

    def visibleSlice(self, x0: float, x1: float) -> Tuple[int, int]:
        """Return half-open index range [i0, i1) covering timestamps in [x0, x1]."""
        ts = self.ts
        return int(np.searchsorted(ts, x0, side='left')), int(np.searchsorted(ts, x1, side='right'))

    def minMax(self, keys: Sequence[str], i0: int, i1: int) -> Optional[Tuple[float, float]]:
        """Return cached or computed (min, max) across `keys` within [i0, i1)."""
        if not keys or self._n == 0:
            return None
        start = max(0, min(self._n, i0))
        end = max(start, min(self._n, i1))
        if start >= end:
            return None

        keyTuple = tuple(keys)
        cacheKey = (keyTuple, start, end, self._n)
        if cacheKey in self._minMaxCache:
            return self._minMaxCache[cacheKey]

        lo: Optional[float] = None
        hi: Optional[float] = None
        for k in keyTuple:
            seg = self.values(k)[start:end]
            finite = seg[np.isfinite(seg)]
            if finite.size == 0:
                continue
            a, b = float(finite.min()), float(finite.max())
            lo = a if lo is None else min(lo, a)
            hi = b if hi is None else max(hi, b)

        res = None if lo is None or hi is None else (lo, hi)
        if len(self._minMaxCache) > 256:
            self._minMaxCache.clear()
        self._minMaxCache[cacheKey] = res
        return res

    def modeSpans(self) -> List[Tuple[float, float, int]]:
        """Return contiguous (startTs, endTs, modeCode) spans for non-Balanced modes."""
        n = self._n
        if n == 0:
            self._spansCache = []
            self._spansDirty = False
            return []
        if not self._spansDirty:
            return list(self._spansCache)

        codes = self._modeCodes[:n]
        ts = self._ts[:n]
        changeIdx = np.flatnonzero(np.diff(codes) != 0) + 1
        starts = np.concatenate(([0], changeIdx))
        ends = np.concatenate((changeIdx, [n]))
        spans: List[Tuple[float, float, int]] = []
        for s, e in zip(starts, ends):
            code = int(codes[s])
            if code == 0:
                continue
            spans.append((float(ts[s]), float(ts[min(e - 1, n - 1)]), code))
        self._spansCache = spans
        self._spansDirty = False
        return list(spans)

    def _grow(self) -> None:
        """Double buffer capacity up to `self._max`."""
        newCap = min(self._max, self._cap * 2)
        ts = np.zeros(newCap, dtype=np.float64)
        mc = np.zeros(newCap, dtype=np.uint8)
        vals = np.full((len(CHANNELS), newCap), np.nan, dtype=np.float32)
        ts[:self._n] = self._ts[:self._n]
        mc[:self._n] = self._modeCodes[:self._n]
        vals[:, :self._n] = self._vals[:, :self._n]
        self._ts, self._modeCodes, self._vals, self._cap = ts, mc, vals, newCap
        self._spansDirty = True
        self._minMaxCache.clear()

    def _dropOldest(self) -> None:
        """Drop oldest slice when hitting max capacity to keep append O(1) amortized."""
        drop = max(1, self._cap // 8)
        keep = self._n - drop
        self._ts[:keep] = self._ts[drop:self._n].copy()
        self._modeCodes[:keep] = self._modeCodes[drop:self._n].copy()
        self._vals[:, :keep] = self._vals[:, drop:self._n].copy()
        self._vals[:, keep:] = np.nan
        self._n = keep
        self._spansDirty = True
        self._minMaxCache.clear()


def niceTempRange(lo: float, hi: float, minSpan: float = 20.0, pad: float = 4.0, step: float = 5.0) -> Tuple[float, float]:
    """Compute clean rounded Y-axis bounds for temperature (°C)."""
    loRounded = max(0.0, float(np.floor((lo - pad) / step) * step))
    hiRounded = float(np.ceil((hi + pad) / step) * step)
    if hiRounded - loRounded < minSpan:
        hiRounded = loRounded + minSpan
    return float(loRounded), float(hiRounded)


def niceRpmRange(lo: float, hi: float, minSpan: float = 1000.0, pad: float = 200.0, step: float = 500.0) -> Tuple[float, float]:
    """Compute clean rounded Y-axis bounds for fan speed (RPM)."""
    loRounded = max(0.0, float(np.floor((lo - pad) / step) * step))
    hiRounded = float(np.ceil((hi + pad) / step) * step)
    if hiRounded - loRounded < minSpan:
        hiRounded = loRounded + minSpan
    return float(loRounded), float(hiRounded)


def nicePowerRange(lo: float, hi: float, minSpan: float = 30.0, pad: float = 5.0, step: float = 10.0) -> Tuple[float, float]:
    """Compute clean rounded Y-axis bounds for GPU power (Watts)."""
    loRounded = max(0.0, float(np.floor((lo - pad) / step) * step))
    hiRounded = float(np.ceil((hi + pad) / step) * step)
    if hiRounded - loRounded < minSpan:
        hiRounded = loRounded + minSpan
    return float(loRounded), float(hiRounded)