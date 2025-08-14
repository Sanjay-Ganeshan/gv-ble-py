import asyncio
import goveelights as gl

async def main():
    lights = await gl.discover()
    
    to_debug = "kitchen"
    dbglight = lights[to_debug]

    for i in range(50):
        which = i % dbglight.num_segments
        nbefore = max(0, which-1)
        nafter = max(0, dbglight.num_segments - 1 - nbefore)
        red = gl.ColorRGBA(1.0, 0.0, 0.0, 1.0)
        segs = [None] * nbefore + [red] + [None] * nafter
        await dbglight.set_segments(segs, 1.0)
        



if __name__ == "__main__":
    asyncio.run(main())