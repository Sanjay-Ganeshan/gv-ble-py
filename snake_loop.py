import asyncio
import goveelights as gl
from tqdm import tqdm

async def main():
    lights = await gl.rediscover()
    to_debug = "kitchen"
    dbglight = lights[to_debug]

    print("Connected")
    n = dbglight.num_segments
    red = gl.ColorRGBA(1.0, 0.0, 0.0, 1.0)

    for i in tqdm(range(50)):
        which = i % n                   # 0..n-1
        segs = [None] * which + [red] + [None] * (n - which - 1)
        await dbglight.set_segments(segs, 1.0)

if __name__ == "__main__":
    asyncio.run(main())
