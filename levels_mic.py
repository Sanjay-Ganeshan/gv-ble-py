#!/usr/bin/env python3
from __future__ import annotations

import asyncio
from typing import AsyncIterator, Optional

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16_000
FRAME_MS = 30
SMOOTHING = 0.65
MIN_DB = -60.0
MAX_DB = 0.0

def _rms_dbfs(x: np.ndarray) -> float:
    if x.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(x), dtype=np.float64)))
    rms = max(rms, 1e-9)
    return 20.0 * np.log10(rms)

def _norm_db(db: float, min_db: float = MIN_DB, max_db: float = MAX_DB) -> float:
    if db <= min_db: return 0.0
    if db >= max_db: return 1.0
    return (db - min_db) / (max_db - min_db)

class MicLevelStream:
    """
    Capture mic frames and produce a smoothed 0..1 level.
    Thread-safe: audio callback posts into the event loop via call_soon_threadsafe.
    """
    def __init__(self, samplerate: int = SAMPLE_RATE, frame_ms: int = FRAME_MS, smoothing: float = SMOOTHING) -> None:
        self.samplerate = samplerate
        self.frame_ms = frame_ms
        self.smoothing = smoothing
        self.blocksize = int(samplerate * frame_ms / 1000)
        self._ema = 0.0
        self._closed = False
        self._q: asyncio.Queue[float] = asyncio.Queue(maxsize=2)  # tiny buffer; drop if busy
        self._stream: Optional[sd.InputStream] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _enqueue_from_callback(self, value: float) -> None:
        # Runs in the event loop (scheduled thread-safely)
        try:
            self._q.put_nowait(value)
        except asyncio.QueueFull:
            # If full, drop the stale item and insert the latest
            try:
                _ = self._q.get_nowait()
            except Exception:
                pass
            try:
                self._q.put_nowait(value)
            except Exception:
                pass

    def _on_audio(self, indata, frames, time, status):
        if self._closed:
            return
        x = np.mean(indata.astype(np.float32), axis=1, dtype=np.float32)
        lvl = _norm_db(_rms_dbfs(x))
        self._ema = self.smoothing * self._ema + (1 - self.smoothing) * lvl
        if self._loop is not None:
            # Post into asyncio loop thread-safely
            self._loop.call_soon_threadsafe(self._enqueue_from_callback, self._ema)

    async def __aenter__(self):
        self._loop = asyncio.get_running_loop()
        self._stream = sd.InputStream(
            samplerate=self.samplerate,
            channels=1,
            dtype="float32",
            blocksize=self.blocksize,
            callback=self._on_audio,
        )
        self._stream.__enter__()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._closed = True
        if self._stream is not None:
            try:
                self._stream.__exit__(exc_type, exc, tb)
            finally:
                self._stream = None
        self._loop = None

    async def levels(self) -> AsyncIterator[float]:
        while True:
            yield await self._q.get()

# ---- simple CLI demo ----
async def _demo() -> None:
    print("Mic levels (0..1). Speak into the mic. Ctrl+C to stop.")
    async with MicLevelStream() as m:
        async for lvl in m.levels():
            bar = "#" * int(lvl * 40)
            print(f"\r{lvl:0.3f} {bar:<40}", end="", flush=True)

if __name__ == "__main__":
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        print("\nbye")
