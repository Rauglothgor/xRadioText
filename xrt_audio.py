"""Optional stateful audio processing for xRadioText's 44.1 kHz input.

Samples are stereo float32 values in signed 16-bit PCM units. Processing is
performed in sequential 20 ms blocks and keeps filter and gain state between
calls. With all options at their defaults, samples pass through unchanged.
"""

import math

import numpy as np


class AudioProcessor:
    """Process stereo PCM levels, tone, dynamics and peak headroom.

    ``level`` applies slow linked automatic gain control targeting -18 dBFS RMS,
    capped at +18 dB. ``bass_db`` and ``treble_db`` apply low and high shelves
    at 120 Hz and 4 kHz. ``compress`` enables a linked 3:1 compressor above
    -12 dBFS. ``limit`` applies a linked hard peak ceiling at
    ``32767 * (1 - headroom)``. All processing options are off by default.

    Calls may contain any number of frames. State persists across calls, so
    callers should use one instance for a continuous stream.
    """

    def __init__(
        self,
        rate=44100,
        *,
        level=False,
        bass_db=0.0,
        treble_db=0.0,
        compress=False,
        limit=False,
        headroom=0.08,
    ):
        if (
            isinstance(rate, bool)
            or not isinstance(rate, (int, np.integer))
            or rate <= 0
        ):
            raise ValueError("rate must be a positive integer")
        self.rate = int(rate)
        self.level = self._bool("level", level)
        self.compress = self._bool("compress", compress)
        self.limit = self._bool("limit", limit)
        self.bass_db = self._finite("bass_db", bass_db)
        self.treble_db = self._finite("treble_db", treble_db)
        if abs(self.bass_db) > 18 or abs(self.treble_db) > 18:
            raise ValueError("EQ gains must be between -18 and 18 dB")
        self.headroom = self._finite("headroom", headroom)
        if not 0 < self.headroom < 1:
            raise ValueError("headroom must be between 0 and 1")
        self._bass_state = np.zeros(2, dtype=np.float64)
        self._treble_state = np.zeros(2, dtype=np.float64)
        self._level_gain = 1.0
        self._compress_gain = 1.0

    @staticmethod
    def _bool(name, value):
        if not isinstance(value, (bool, np.bool_)):
            raise ValueError(f"{name} must be a boolean")
        return bool(value)

    @staticmethod
    def _finite(name, value):
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{name} must be finite") from exc
        if not math.isfinite(result):
            raise ValueError(f"{name} must be finite")
        return result

    def _one_pole(self, x, cutoff, state):
        """Stable one-pole lowpass with exact state across block edges."""
        cutoff = min(cutoff, self.rate * 0.45)
        a = math.exp(-2.0 * math.pi * cutoff / self.rate)
        out = np.empty_like(x)
        # Evaluate the recurrence in bounded slices to avoid extreme powers.
        size = max(1, int(500 / -math.log(a)))
        for start in range(0, len(x), size):
            part = x[start : start + size]
            powers = (a ** np.arange(1, len(part) + 1))[:, None]
            y = powers * (state + (1 - a) * np.cumsum(part / powers, axis=0))
            state[:] = y[-1]
            out[start : start + size] = y
        return out

    @staticmethod
    def _rms(x):
        return (
            float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0
        )

    @staticmethod
    def _ramped_gain(block, previous, target):
        if len(block):
            gains = np.linspace(previous, target, len(block), endpoint=True)
            block *= gains[:, None]
        return target

    def process(self, samples):
        """Return processed ``(n, 2)`` samples as float32 PCM-unit values."""
        x = np.asarray(samples)
        if x.ndim != 2 or x.shape[1] != 2:
            raise ValueError("samples must have shape (n, 2)")
        if not np.issubdtype(x.dtype, np.number) or not np.isfinite(x).all():
            raise ValueError("samples must contain finite numeric values")
        if x.dtype == np.float32 and not (
            self.level or self.bass_db or self.treble_db or self.compress or self.limit
        ):
            return x.copy()
        out = np.array(x, dtype=np.float64, copy=True)
        if not (
            self.level or self.bass_db or self.treble_db or self.compress or self.limit
        ):
            return out.astype(np.float32)

        block_size = max(1, round(self.rate * 0.020))
        bass_gain = 10.0 ** (self.bass_db / 20.0)
        treble_gain = 10.0 ** (self.treble_db / 20.0)
        ceiling = 32767.0 * (1.0 - self.headroom)
        for start in range(0, len(out), block_size):
            block = out[start : start + block_size]
            if self.bass_db or self.treble_db:
                dry = block.copy()
                if self.bass_db:
                    bass = self._one_pole(dry, 120.0, self._bass_state)
                    block += (bass_gain - 1.0) * bass
                if self.treble_db:
                    treble_low = self._one_pole(dry, 4000.0, self._treble_state)
                    block += (treble_gain - 1.0) * (dry - treble_low)
            if self.level:
                rms = self._rms(block)
                desired = min(7.943282, 4125.0 / max(rms, 1.0))
                coeff = math.exp(
                    -len(block)
                    / (self.rate * (0.15 if desired < self._level_gain else 1.5))
                )
                target = desired + coeff * (self._level_gain - desired)
                self._level_gain = self._ramped_gain(block, self._level_gain, target)
            if self.compress:
                rms = self._rms(block)
                threshold = 32767.0 * (10.0 ** (-12.0 / 20.0))
                desired = (
                    1.0
                    if rms <= threshold
                    else (threshold + (rms - threshold) / 3.0) / rms
                )
                coeff = math.exp(
                    -len(block)
                    / (self.rate * (0.01 if desired < self._compress_gain else 0.12))
                )
                target = desired + coeff * (self._compress_gain - desired)
                self._compress_gain = self._ramped_gain(
                    block, self._compress_gain, target
                )
            if self.limit:
                peak = float(np.max(np.abs(block))) if block.size else 0.0
                if peak > ceiling:
                    block *= ceiling / peak
            out[start : start + len(block)] = block
        return out.astype(np.float32)
