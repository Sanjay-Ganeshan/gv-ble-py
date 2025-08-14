# Govee Lights (Python) — Simple RGBA Control

A tiny, typed Python API for discovering and controlling Govee RGBIC lights over Bluetooth.
Focus: **fast, minimal** control for whole-strip color and **per-segment** color.

* Python **3.9+**
* Works with **Bleak** (cross-platform BLE)
* Values use **0..1** ranges (no manual 0..255 or 0..100 scaling)

---

## Install

```bash
pip install bleak
```

Windows users: if you run into an event loop error with Bleak, set the Windows selector policy in your runner script **before** using the API:

```python
import sys, asyncio
if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
```

---

## Quickstart

```python
import asyncio
import goveelights as gl

async def main():
    # First run: scan for lights (saves what it finds)
    lights = await gl.discover()
    if not lights:
        print("No lights found")
        return

    # Print what we found
    for alias, light in lights.items():
        print(alias, light.name, light.model, light.address, light.num_segments)

    # Pick a light and set a color (RGBA in 0..1)
    light = next(iter(lights.values()))
    await light.on()
    await light.set_color(gl.ColorRGBA(1.0, 0.2, 0.6, 0.7))  # pink-ish at 70%
    await light.off()

asyncio.run(main())
```

### Fast reconnect (no scanning)

Once you’ve run `discover()` at least once, you can rebuild objects **without** scanning:

```python
lights = await gl.rediscover()  # instant, uses saved info
kitchen = lights["kitchen"]     # assuming you named a device "kitchen"
await kitchen.on()
```

---

## Naming your devices

When you run `discover()`, a file called `known_devices.json` is created/updated in the same folder as the module.
You can give friendly names by editing it. Example:

```json
{
  "version": 1,
  "devices": {
    "kitchen": {
      "alias": "kitchen",
      "address": "AA:BB:CC:DD:EE:FF",
      "model": "H6076",
      "last_name": "Govee_H6076_1234"
    },
    "mood": {
      "alias": "mood",
      "address": "11:22:33:44:55:66",
      "model": "H617A",
      "last_name": "Govee_H617A_ABCD"
    }
  }
}
```

On your next run, `await gl.rediscover()` will give you a dict like `{"kitchen": GoveeLight, "mood": GoveeLight, ...}`.

---

## API at a glance

### Types

```python
class ModelNumber(Enum):
    H617A = "H617A"
    H6076 = "H6076"

@dataclass
class ColorRGBA:
    r: float  # 0..1
    g: float  # 0..1
    b: float  # 0..1
    a: float  # 0..1 brightness
```

### Discovery

```python
lights: dict[str, GoveeLight] = await discover()
lights: dict[str, GoveeLight] = await rediscover()  # fast, no scan
```

### `GoveeLight` methods (all async)

```python
await light.on(delay: float = 0.0)
await light.off(delay: float = 0.0)

# Set the whole light’s color/brightness (RGBA in 0..1)
await light.set_color(color: ColorRGBA, delay: float = 0.0)

# Per-segment set (list must match light.num_segments)
# Each item is ColorRGBA or None (None = off)
await light.set_segments(segments: list[ColorRGBA | None], delay: float = 0.0)

# Quick functional test (blinks, sets colors, demo segments)
await light.test_lights(delay: float = 0.0)
```

> **Note on segments:** Pass `None` to turn a segment off. The library handles the rest.

---

## Examples

### Set all discovered lights to the same color

```python
import asyncio, goveelights as gl

async def main():
    lights = await gl.rediscover() or await gl.discover()
    color = gl.ColorRGBA(0.1, 0.8, 1.0, 0.6)  # cyan at 60%
    for alias, light in lights.items():
        await light.on()
        await light.set_color(color, delay=0.1)

asyncio.run(main())
```

### Checkerboard pattern on one light

```python
import asyncio, goveelights as gl

async def main():
    lights = await gl.rediscover() or await gl.discover()
    light = lights["kitchen"]  # change alias as needed

    on  = gl.ColorRGBA(1.0, 0.3, 0.0, 0.7)  # orange, 70%
    off = None                               # off
    
    segs = [on if (i % 2 == 0) else off for i in range(light.num_segments)]
    await light.set_segments(segs)

asyncio.run(main())
```

### Simple “bar” that lights the first N segments

```python
import asyncio, goveelights as gl

async def main():
    lights = await gl.rediscover() or await gl.discover()
    light = lights["mood"]
    n = light.num_segments
    level = 0.4  # 40% filled
    fill = int(round(level * n))

    color = gl.ColorRGBA(0.0, 1.0, 0.2, 0.8)  # green, 80%
    segs = [color if i < fill else None for i in range(n)]
    await light.set_segments(segs)

asyncio.run(main())
```

---

## Tips

* **Delays:** Every command accepts `delay=` seconds to help you step through actions during testing.
* **Performance:** Batching is handled for you; the library minimizes BLE traffic when setting segments.
* **Aliases:** Give your devices friendly names in `known_devices.json` once, then rely on `rediscover()`.

---

## FAQ

**Q: Do I need to convert to 0..255 or 0..100?**
A: No. Pass RGBA in **0..1**, the library maps values internally.

**Q: How do I reconnect quickly without scanning?**
A: Use `await rediscover()` after you’ve run `discover()` at least once.

**Q: A segment won’t turn off.**
A: Use `None` in the segments list; the library ensures it goes dark.

---

## Minimal demo runner

```python
import asyncio
import goveelights as gl

async def main():
    lights = await gl.rediscover() or await gl.discover()
    for alias, light in lights.items():
        print(alias, light.name, light.model.value, light.num_segments)
        await light.test_lights(delay=0.5)

asyncio.run(main())
```

---

Happy hacking ✨
