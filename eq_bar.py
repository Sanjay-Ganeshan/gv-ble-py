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


# ---------- Color mapping ----------
def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t

def lerp_color(c1: Tuple[int,int,int], c2: Tuple[int,int,int], t: float) -> Tuple[int,int,int]:
    t = max(0.0, min(1.0, t))
    return (int(lerp(c1[0], c2[0], t)),
            int(lerp(c1[1], c2[1], t)),
            int(lerp(c1[2], c2[2], t)))

def level_to_color(level01: float) -> Tuple[int,int,int]:
    # green -> yellow -> red
    if level01 <= 0.5:
        return lerp_color((0,220,60), (255,200,0), level01/0.5)
    return lerp_color((255,200,0), (255,50,30), (level01-0.5)/0.5)

def level_to_segment(level01: float) -> Optional[Tuple[gl.Color, int]]:
    """Map a 0..1 level to (Color, brightness) or None if off."""
    if level01 <= 0.02 and BACKGROUND_OFF:
        return None
    c = level_to_color(level01)
    b = int(round(20 + 80 * max(0.0, min(1.0, level01))))  # 20..100
    return (gl.Color(*c), b)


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
) -> Tuple[List[Optional[Tuple[gl.Color,int]]], List[Optional[Tuple[gl.Color,int]]]]:
    """
    Convert extended-bar levels[] into per-light segment specs following our path order.
    """
    assert len(levels) == kitchen_n + mood_n
    k_levels = levels[:kitchen_n]
    m_levels = levels[kitchen_n:]

    # Allocate empty specs
    k_segs: List[Optional[Tuple[gl.Color,int]]] = [None] * kitchen_n
    m_segs: List[Optional[Tuple[gl.Color,int]]] = [None] * mood_n

    # Place kitchen per its permutation
    for i, seg_idx in enumerate(kitchen_order(kitchen_n, KITCHEN_VERTICAL_LEN)):
        lvl = k_levels[i]
        mapped = level_to_segment(lvl)
        if mapped is None and not BACKGROUND_OFF:
            mapped = (gl.Color(10,10,10), 5)
        k_segs[seg_idx - 1] = mapped

    # Place mood per its permutation
    for i, seg_idx in enumerate(mood_order(mood_n)):
        lvl = m_levels[i]
        mapped = level_to_segment(lvl)
        if mapped is None and not BACKGROUND_OFF:
            mapped = (gl.Color(10,10,10), 5)
        m_segs[seg_idx - 1] = mapped

    return k_segs, m_segs


# ---------- Main loop ----------
async def main() -> None:
    print("Discovering Govee lights…")
    lights = await gl.discover()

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

    # --- Initialize lights to known state: ON, dim white, empty bar ---
    INIT_COLOR = gl.Color(255, 255, 255)
    INIT_BRIGHTNESS = 5  # very low

    # Turn on and set global color/brightness
    await asyncio.gather(
        kitchen.on(),
        mood.on(),
    )
    await asyncio.gather(
        kitchen.set_color_and_brightness(INIT_COLOR, INIT_BRIGHTNESS, 1.0),
        mood.set_color_and_brightness(INIT_COLOR, INIT_BRIGHTNESS, 1.0),
    )

    # Also push an initial "all-off" segments pattern so no residual colors show
    k_zero = [None] * kitchen.num_segments
    m_zero = [None] * mood.num_segments
    await asyncio.gather(
        kitchen.set_segments(k_zero),
        mood.set_segments(m_zero),
    )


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
