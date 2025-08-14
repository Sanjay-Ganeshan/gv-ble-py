#!/usr/bin/env python3
from __future__ import annotations

import sys
import asyncio
import random
from typing import List, Optional, Tuple

import goveelights as gl

# ---- Windows event loop fix for Bleak/WinRT ----
if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ---- Layout tuning ----
KITCHEN_VERTICAL_LEN = 3        # how many kitchen segments form the left vertical leg
UPDATE_HZ = 10                  # refresh rate
BACKGROUND_OFF = True           # unlit segments are None; set False for a dim background


# ---------- Color mapping (0..1 floats) ----------
def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t

def lerp_color(c1: Tuple[float,float,float], c2: Tuple[float,float,float], t: float) -> Tuple[float,float,float]:
    t = max(0.0, min(1.0, t))
    return (lerp(c1[0], c2[0], t),
            lerp(c1[1], c2[1], t),
            lerp(c1[2], c2[2], t))

def level_to_color(level01: float) -> Tuple[float,float,float]:
    # green -> yellow -> red
    g = (0/255.0, 220/255.0, 60/255.0)
    y = (255/255.0, 200/255.0, 0/255.0)
    r = (255/255.0, 50/255.0, 30/255.0)
    if level01 <= 0.5:
        return lerp_color(g, y, level01/0.5)
    return lerp_color(y, r, (level01-0.5)/0.5)

def level_to_segment(level01: float) -> Optional[gl.ColorRGBA]:
    """Map a 0..1 level to ColorRGBA or None if off."""
    level01 = max(0.0, min(1.0, level01))
    if level01 <= 0.02 and BACKGROUND_OFF:
        return None
    r, g, b = level_to_color(level01)
    a = 0.2 + 0.8 * level01  # brightness 0.2..1.0
    return gl.ColorRGBA(r, g, b, a)


# ---------- Path ordering ----------
def kitchen_order(n: int, vertical_len: int) -> List[int]:
    v = max(0, min(n, vertical_len))
    # vertical bottom->top, then horizontal left->right
    return list(range(v, 0, -1)) + list(range(v+1, n+1))

def mood_order(n: int) -> List[int]:
    # top->bottom
    return list(range(1, n+1))


# ---------- Schema helpers ----------
def random_levels(total: int, prev: Optional[List[float]] = None) -> List[float]:
    """
    Simple pleasant noise: decay + random kicks.
    """
    decay = 0.85
    kick_prob = 0.15
    kick_size = 0.8

    if prev is None:
        prev = [0.0] * total

    out: List[float] = []
    for v in prev:
        v *= decay
        if random.random() < kick_prob:
            v = max(v, random.random() * kick_size)
        out.append(max(0.0, min(1.0, v)))
    return out

def levels_to_light_segments(
    levels: List[float],
    kitchen_n: int,
    mood_n: int,
) -> Tuple[List[Optional[gl.ColorRGBA]], List[Optional[gl.ColorRGBA]]]:
    """
    Convert extended-bar levels[] into per-light segment specs following our path order.
    """
    assert len(levels) == kitchen_n + mood_n
    k_levels = levels[:kitchen_n]
    m_levels = levels[kitchen_n:]

    # Allocate empty specs
    k_segs: List[Optional[gl.ColorRGBA]] = [None] * kitchen_n
    m_segs: List[Optional[gl.ColorRGBA]] = [None] * mood_n

    # Place kitchen per its permutation
    for i, seg_idx in enumerate(kitchen_order(kitchen_n, KITCHEN_VERTICAL_LEN)):
        lvl = k_levels[i]
        mapped = level_to_segment(lvl)
        if mapped is None and not BACKGROUND_OFF:
            mapped = gl.ColorRGBA(1.0, 1.0, 1.0, 0.05)
        k_segs[seg_idx - 1] = mapped

    # Place mood per its permutation
    for i, seg_idx in enumerate(mood_order(mood_n)):
        lvl = m_levels[i]
        mapped = level_to_segment(lvl)
        if mapped is None and not BACKGROUND_OFF:
            mapped = gl.ColorRGBA(1.0, 1.0, 1.0, 0.05)
        m_segs[seg_idx - 1] = mapped

    return k_segs, m_segs


# ---------- Main loop ----------
async def main() -> None:
    print("Rebuilding lights from cache (rediscover)…")
    lights = await gl.discover()
    if not lights:
        print("No saved devices. Run a discovery pass first in a separate script.")
        return

    needed = ("kitchen", "mood")
    missing = [a for a in needed if a not in lights]
    if missing:
        print("Missing aliases:", ", ".join(missing))
        print("Edit known_devices.json to map MACs to 'kitchen' and 'mood'.")
        return

    kitchen = lights["kitchen"]
    mood = lights["mood"]
    print(f"Using kitchen [{kitchen.address}] segs={kitchen.num_segments}")
    print(f"Using mood    [{mood.address}] segs={mood.num_segments}")

    # Clear any residuals to a known state: all segments off
    k_zero = [None] * kitchen.num_segments
    m_zero = [None] * mood.num_segments
    await asyncio.gather(kitchen.on(), mood.on())
    await asyncio.gather(kitchen.set_segments(k_zero), mood.set_segments(m_zero))

    total = kitchen.num_segments + mood.num_segments
    prev: List[float] = [0.0] * total

    interval = 1.0 / UPDATE_HZ
    try:
        while True:
            levels = random_levels(total, prev)
            k_segs, m_segs = levels_to_light_segments(levels, kitchen.num_segments, mood.num_segments)

            # send in parallel
            await asyncio.gather(
                kitchen.set_segments(k_segs),
                mood.set_segments(m_segs),
            )
            prev = levels
            await asyncio.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopping…")
        await asyncio.gather(kitchen.off(), mood.off())

if __name__ == "__main__":
    asyncio.run(main())
