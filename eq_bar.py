#!/usr/bin/env python3
from __future__ import annotations

import sys
import time
import asyncio
from typing import List, Optional, Tuple

import goveelights as gl
from levels_mic import MicLevelStream

# ---- Windows event loop: Bleak expects Proactor (default). Force it explicitly.
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# ---- Layout tuning ----
VERTICAL_LEN = 5       # number of vertical segments per light (bottom->top)
UPDATE_HZ = 15         # cap BLE update rate
BACKGROUND_OFF = True  # unlit segments are None

# ---------- Color mapping (0..1 floats) ----------
def lerp(a: float, b: float, t: float) -> float:
    t = max(0.0, min(1.0, t))
    return a + (b - a) * t

def lerp_color(c1: Tuple[float,float,float], c2: Tuple[float,float,float], t: float) -> Tuple[float,float,float]:
    return (lerp(c1[0], c2[0], t),
            lerp(c1[1], c2[1], t),
            lerp(c1[2], c2[2], t))

def level_to_color(level01: float) -> Tuple[float,float,float]:
    g = (0/255.0, 220/255.0, 60/255.0)
    y = (255/255.0, 200/255.0, 0/255.0)
    r = (255/255.0, 50/255.0, 30/255.0)
    if level01 <= 0.5:
        return lerp_color(g, y, level01/0.5)
    return lerp_color(y, r, (level01-0.5)/0.5)

def segment_color_for_level(level01: float) -> Optional[gl.ColorRGBA]:
    x = max(0.0, min(1.0, level01))
    if x <= 0.02 and BACKGROUND_OFF:
        return None
    r, g, b = level_to_color(x)
    a = 0.20 + 0.80 * x
    return gl.ColorRGBA(r, g, b, a)

# ---------- Vertical bar builder ----------
def build_vertical_bar(level01: float, vlen: int) -> List[Optional[gl.ColorRGBA]]:
    lvl = max(0.0, min(1.0, level01))
    f = lvl * vlen
    full = int(f)
    frac = f - full

    bar: List[Optional[gl.ColorRGBA]] = []
    for i in range(vlen):
        if i < full:
            c = segment_color_for_level(1.0) or (None if BACKGROUND_OFF else gl.ColorRGBA(1,1,1,0.05))
            bar.append(c)
        elif i == full and frac > 0:
            r, g, b = level_to_color(lvl)
            a = 0.20 + 0.80 * frac
            bar.append(gl.ColorRGBA(r, g, b, a))
        else:
            bar.append(None if BACKGROUND_OFF else gl.ColorRGBA(1.0, 1.0, 1.0, 0.05))
    return bar

# ---------- Main loop ----------
async def main() -> None:
    # Only rediscover (avoid scanning while mic is active)
    lights = await gl.rediscover()
    if not lights:
        print("No saved devices. Run a discovery pass in a separate script first.")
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

    vk = min(VERTICAL_LEN, kitchen.num_segments)
    vm = min(VERTICAL_LEN, mood.num_segments)

    # Bottom->top indices for each light's vertical “column”
    # Adjust these if your physical mapping differs.
    kitchen_vertical_idx = [i for i in range(1, vk + 1)]         # 1..vk bottom->top
    mood_vertical_idx    = [i for i in range(1, vm + 1)]         # 1..vm bottom->top

    await asyncio.gather(kitchen.on(), mood.on())
    await asyncio.gather(
        kitchen.set_segments([None] * kitchen.num_segments),
        mood.set_segments([None] * mood.num_segments),
    )

    min_dt = 1.0 / UPDATE_HZ
    last_send = 0.0

    print("Mic-reactive parallel vertical bars (5 seg each). Ctrl+C to stop.")
    try:
        async with MicLevelStream() as mic:
            async for lvl in mic.levels():
                now = time.perf_counter()
                if now - last_send < min_dt:
                    continue
                last_send = now

                bar_k = build_vertical_bar(lvl, vk)  # [bottom..top]
                bar_m = build_vertical_bar(lvl, vm)

                segs_k: List[Optional[gl.ColorRGBA]] = [None] * kitchen.num_segments
                segs_m: List[Optional[gl.ColorRGBA]] = [None] * mood.num_segments

                for pos, seg_idx in enumerate(kitchen_vertical_idx):
                    segs_k[seg_idx - 1] = bar_k[pos]
                for pos, seg_idx in enumerate(mood_vertical_idx):
                    segs_m[seg_idx - 1] = bar_m[pos]

                await asyncio.gather(
                    kitchen.set_segments(segs_k),
                    mood.set_segments(segs_m),
                )
    except KeyboardInterrupt:
        print("\nStopping…")
    finally:
        await asyncio.gather(kitchen.off(), mood.off())

if __name__ == "__main__":
    asyncio.run(main())
