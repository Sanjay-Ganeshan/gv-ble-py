#!/usr/bin/env python3
from __future__ import annotations

import time
import struct
from multiprocessing import shared_memory
from typing import Tuple

# Public constant: both processes must use the same name
SHM_NAME = "govee_level_v1"

# Memory layout (little-endian), 16 bytes total:
#   float32 level   (0..1)
#   uint32  seq     (increments each write)
#   float64 t_sec   (time.time() when written)
_PACK = struct.Struct("<fId")   # 4 + 4 + 8 = 16


def create_or_attach(name: str = SHM_NAME) -> shared_memory.SharedMemory:
    """
    Create the segment if missing; otherwise attach to the existing one.
    Returns a SharedMemory object sized to 16 bytes.
    """
    try:
        return shared_memory.SharedMemory(name=name, create=True, size=_PACK.size)
    except FileExistsError:
        return shared_memory.SharedMemory(name=name, create=False)


def attach(name: str = SHM_NAME) -> shared_memory.SharedMemory:
    """Attach to an existing shared memory segment (16 bytes)."""
    return shared_memory.SharedMemory(name=name, create=False)


def write_level(shm: shared_memory.SharedMemory, level01: float) -> int:
    """
    Atomically write (level, seq+1, time). Returns the new seq.
    """
    b = shm.buf
    # Read current seq
    _, seq, _ = _PACK.unpack_from(b, 0)
    seq = (int(seq) + 1) & 0xFFFFFFFF
    lvl = max(0.0, min(1.0, float(level01)))
    t = time.time()
    _PACK.pack_into(b, 0, lvl, seq, t)
    return seq


def read_level(shm: shared_memory.SharedMemory) -> Tuple[float, int, float]:
    """
    Read (level, seq, time). Caller can drop duplicates if seq didn’t change.
    """
    lvl, seq, t = _PACK.unpack_from(shm.buf, 0)
    # clamp in case of garbage
    lvl = 0.0 if lvl < 0.0 else 1.0 if lvl > 1.0 else lvl
    return float(lvl), int(seq), float(t)
