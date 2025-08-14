#!/usr/bin/env python3
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Dict, Tuple

import goveelights as gl


class LightViewMode(Enum):
    MIRROR = "MIRROR"   # same bar on every light (with per-light flip)
    EXTEND = "EXTEND"   # one long interleaved bar across lights


@dataclass
class LightSpec:
    light: gl.GoveeLight
    flip: bool = False           # reverse segment order on this light
    use_len: Optional[int] = None  # None => full/auto (see mode behavior)


class LightView:
    """
    Compose multiple GoveeLight devices as a single logical bar.

    MIRROR:
      - Render the same bar on each light.
      - Length = mirror_len (default: min available across lights).
      - Extra segments on a light remain off.
      - `flip` places the bar from the opposite end.

    EXTEND:
      - Interleave by per-index across lights: L1 R1 L2 R2 ... then index 2, etc.
      - `flip` reverses per-light index order.
    """

    def __init__(
        self,
        specs: List[LightSpec],
        mode: LightViewMode,
        mirror_len: Optional[int] = None,
    ) -> None:
        assert len(specs) >= 1, "Need at least one light"
        self.specs: List[LightSpec] = specs
        self.mode: LightViewMode = mode

        if mirror_len is None:
            mirror_len = min((s.use_len or s.light.num_segments) for s in specs)
        self.mirror_len: int = max(1, mirror_len)

    # ---------- public API ----------
    async def set_segments(self, segs: List[Optional[gl.ColorRGBA]], delay: float = 0.0) -> None:
        """
        Accept a *logical* bar and display it according to the chosen mode.
        `segs` may be shorter than needed; missing tail is treated as None.
        """
        per_light = self._map_logical_to_per_light(segs)  # Dict[GoveeLight, List[SegmentSpec]]
        await asyncio.gather(*(light.set_segments(lst, delay=delay) for light, lst in per_light.items()))

    # ---------- mapping ----------
    def _map_logical_to_per_light(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[gl.GoveeLight, List[Optional[gl.ColorRGBA]]]:
        if self.mode is LightViewMode.MIRROR:
            return self._map_mirror(segs)
        else:
            return self._map_extend(segs)

    def _map_mirror(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[gl.GoveeLight, List[Optional[gl.ColorRGBA]]]:
        # Right-fill the logical bar to mirror_len
        logical = list(segs)[: self.mirror_len] + [None] * max(0, self.mirror_len - len(segs))
        out: Dict[gl.GoveeLight, List[Optional[gl.ColorRGBA]]] = {}

        for spec in self.specs:
            nseg = spec.light.num_segments
            use_len = spec.use_len or self.mirror_len
            use_len = min(use_len, nseg, self.mirror_len)

            full: List[Optional[gl.ColorRGBA]] = [None] * nseg

            if not spec.flip:
                # Place from the start (segments 1..use_len)
                for i in range(use_len):
                    full[i] = logical[i]
            else:
                # Place from the end (segments nseg-use_len+1..nseg)
                for i in range(use_len):
                    full[nseg - 1 - i] = logical[i]

            out[spec.light] = full
        return out

    def _map_extend(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[gl.GoveeLight, List[Optional[gl.ColorRGBA]]]:
        # Determine contribution length per light
        lens = [min(spec.use_len or spec.light.num_segments, spec.light.num_segments) for spec in self.specs]
        max_len = max(lens) if lens else 0

        # Build interleaving route: (spec_index, segment_index_in_that_light)
        route: List[Tuple[int, int]] = []
        for p in range(max_len):
            for s_idx, spec in enumerate(self.specs):
                if p >= lens[s_idx]:
                    continue
                if not spec.flip:
                    seg_index = p  # 0-based
                else:
                    seg_index = spec.light.num_segments - 1 - p
                route.append((s_idx, seg_index))

        # Right-fill logical to the route length
        logical = list(segs) + [None] * max(0, len(route) - len(segs))

        out: Dict[gl.GoveeLight, List[Optional[gl.ColorRGBA]]] = {
            spec.light: [None] * spec.light.num_segments for spec in self.specs
        }
        for pos, (s_idx, seg_index) in enumerate(route[: len(logical)]):
            spec = self.specs[s_idx]
            out[spec.light][seg_index] = logical[pos]

        return out
