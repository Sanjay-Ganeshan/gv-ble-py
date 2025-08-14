#!/usr/bin/env python3
from __future__ import annotations

import sys
import time
import asyncio
from typing import List, Optional, Tuple

import goveelights as gl
from light_view import LightView, LightViewMode, LightSpec
from shared_level_ipc import attach, read_level, SHM_NAME

# ---- Windows: Bleak/WinRT likes the Proactor loop
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

# ---- Layout / behavior ----
VERTICAL_LEN = 5        # how many segments of each light to use (bottom->top)
UPDATE_HZ = 15          # BLE update rate cap
BACKGROUND_OFF = True   # unlit segments are None

# Per-light orientation (if one stick is physically inverted, flip it)
FLIP_KITCHEN = False
FLIP_MOOD    = False

# ---------- Color mapping (0..1 floats) ----------
def lerp(a: float, b: float, t: float) -> float:
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return a + (b - a) * t

def lerp_color(c1: Tuple[float,float,float], c2: Tuple[float,float,float], t: float) -> Tuple[float,float,float]:
    return (lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t))

def level_to_color(level01: float) -> Tuple[float,float,float]:
    g = (0/255.0, 220/255.0, 60/255.0)
    y = (255/255.0, 200/255.0, 0/255.0)
    r = (255/255.0, 50/255.0, 30/255.0)
    if level01 <= 0.5:
        return lerp_color(g, y, level01/0.5)
    return lerp_color(y, r, (level01-0.5)/0.5)

def segment_color_for_level(level01: float) -> Optional[gl.ColorRGBA]:
    x = 0.0 if level01 < 0.0 else 1.0 if level01 > 1.0 else level01
    if x <= 0.02 and BACKGROUND_OFF:
        return None
    r, g, b = level_to_color(x)
    a = 0.20 + 0.80 * x
    return gl.ColorRGBA(r, g, b, a)

# ---------- Vertical bar builder ----------
def build_vertical_bar(level01: float, vlen: int) -> List[Optional[gl.ColorRGBA]]:
    """
    Bottom->top bar of length vlen with partial fill on the top segment.
    Returns a list of size vlen.
    """
    lvl = 0.0 if level01 < 0.0 else 1.0 if level01 > 1.0 else level01
    f = lvl * vlen
    full = int(f)
    frac = f - full
    bar: List[Optional[gl.ColorRGBA]] = []
    for i in range(vlen):
        if i < full:
            bar.append(segment_color_for_level(1.0) or (None if BACKGROUND_OFF else gl.ColorRGBA(1,1,1,0.05)))
        elif i == full and frac > 0.0:
            r, g, b = level_to_color(lvl)
            a = 0.20 + 0.80 * frac
            bar.append(gl.ColorRGBA(r, g, b, a))
        else:
            bar.append(None if BACKGROUND_OFF else gl.ColorRGBA(1.0, 1.0, 1.0, 0.05))
    return bar

# ---------- Main ----------
async def main() -> None:
    # Attach shared memory (wait for producer)
    shm = None
    while shm is None:
        try:
            shm = attach(SHM_NAME)
        except FileNotFoundError:
            print("[ble] Waiting for shared memory from mic writer…")
            await asyncio.sleep(0.5)
    print(f"[ble] Attached shared memory: name={shm.name}")

    # Rebuild lights quickly
    lights = await gl.rediscover()
    if not lights:
        print("[ble] No saved devices. Run a discovery pass in a separate script first.")
        shm.close()
        return

    needed = ("kitchen", "mood")
    missing = [a for a in needed if a not in lights]
    if missing:
        print("[ble] Missing aliases:", ", ".join(missing))
        print("[ble] Edit known_devices.json to map MACs to 'kitchen' and 'mood'.")
        shm.close()
        return

    kitchen = lights["kitchen"]
    mood = lights["mood"]
    print(f"[ble] Using kitchen [{kitchen.address}] segs={kitchen.num_segments}")
    print(f"[ble] Using mood    [{mood.address}] segs={mood.num_segments}")

    # Power on & clear both lights first (everything off)
    await asyncio.gather(kitchen.on(), mood.on())
    await asyncio.gather(
        kitchen.set_segments([]),  # your set_segments pads right with None
        mood.set_segments([]),
    )

    # Compose a view: MIRROR of a VERTICAL_LEN bar across both lights
    view = LightView(
        [
            LightSpec(kitchen, flip=FLIP_KITCHEN, use_len=VERTICAL_LEN),
            LightSpec(mood,    flip=FLIP_MOOD,    use_len=VERTICAL_LEN),
        ],
        mode=LightViewMode.MIRROR,
        mirror_len=VERTICAL_LEN,
    )

    min_dt = 1.0 / UPDATE_HZ
    last_send_t = 0.0
    last_seq = -1

    print("[ble] Driving LightView (MIRROR) from mic… Ctrl+C to stop.")
    try:
        while True:
            lvl, seq, _t = read_level(shm)
            now = time.perf_counter()
            if seq == last_seq or (now - last_send_t) < min_dt:
                await asyncio.sleep(0.001)
                continue
            last_seq = seq
            last_send_t = now

            # Build a single logical bar and let LightView mirror it to both lights
            logical_bar = build_vertical_bar(lvl, VERTICAL_LEN)
            await view.set_segments(logical_bar)
    except KeyboardInterrupt:
        print("\n[ble] stopping")
    finally:
        await asyncio.gather(kitchen.off(), mood.off())
        shm.close()

if __name__ == "__main__":
    asyncio.run(main())
