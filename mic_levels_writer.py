#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import sys
from shared_level_ipc import create_or_attach, write_level, SHM_NAME
from levels_mic import MicLevelStream

# No Bleak here, so we keep the default loop policy.

async def main() -> None:
    shm = create_or_attach(SHM_NAME)
    print(f"[mic] Shared memory ready: name={shm.name}, size={len(shm.buf)} bytes")
    try:
        async with MicLevelStream() as mic:
            async for lvl in mic.levels():
                seq = write_level(shm, lvl)
                # Optional: throttle logging
                if (seq % 50) == 0:
                    print(f"[mic] lvl={lvl:0.3f} seq={seq}")
    except KeyboardInterrupt:
        print("\n[mic] stopping")
    finally:
        shm.close()
        # Do NOT unlink here—let the consumer decide; otherwise reconnects are painful.

if __name__ == "__main__":
    if sys.platform.startswith("win"):
        # Default is Proactor already; nothing special needed here.
        pass
    asyncio.run(main())
