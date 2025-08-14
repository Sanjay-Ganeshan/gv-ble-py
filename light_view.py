#!/usr/bin/env python3
from __future__ import annotations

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
    flip: bool = False          # True = reverse segment index order (top<->bottom or L<->R)
    use_len: Optional[int] = None  # If None, defaults (MIRROR: chosen mirror_len; EXTEND: full light.num_segments)


class LightView:
    """
    Compose multiple GoveeLight devices as a single logical bar.

    Modes:
      - MIRROR: render the same bar on each light. Length = mirror_len (defaults to the
                minimum supported length across lights). If a light has more segments
                than mirror_len, the extra segments stay off. `flip` places the bar
                from the opposite end.
      - EXTEND: interleave segments across lights by index: L1 R1 L2 R2 ... for N lights,
                then L1 R1 L2 R2 ... at index 2, etc. `flip` reverses per-light index order.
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

        # Decide mirror length if not provided: safest is the minimum available
        if mirror_len is None:
            mirror_len = min((s.use_len or s.light.num_segments) for s in specs)
        self.mirror_len: int = max(1, mirror_len)

    # ---------- public API ----------
    async def set_segments(self, segs: List[Optional[gl.ColorRGBA]], delay: float = 0.0) -> None:
        """
        Accept a *logical* bar and display it according to the chosen mode.
        - segs can be shorter than the logical bar; missing tail is treated as None.
        """
        per_light = self._map_logical_to_per_light(segs)
        # push concurrently
        await gl.asyncio.gather(*(spec.light.set_segments(lst, delay=delay) for spec, lst in per_light.items()))

    # ---------- mapping ----------
    def _map_logical_to_per_light(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[LightSpec, List[Optional[gl.ColorRGBA]]]:
        if self.mode is LightViewMode.MIRROR:
            return self._map_mirror(segs)
        else:
            return self._map_extend(segs)

    def _map_mirror(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[LightSpec, List[Optional[gl.ColorRGBA]]]:
        # Right-fill the logical bar to mirror_len
        logical = list(segs)[: self.mirror_len] + [None] * max(0, self.mirror_len - len(segs))
        out: Dict[LightSpec, List[Optional[gl.ColorRGBA]]] = {}

        for spec in self.specs:
            nseg = spec.light.num_segments
            use_len = spec.use_len or self.mirror_len
            use_len = min(use_len, nseg, self.mirror_len)

            full: List[Optional[gl.ColorRGBA]] = [None] * nseg

            if not spec.flip:
                # Place from the beginning (indices 0..use_len-1 -> segments 1..use_len)
                for i in range(use_len):
                    full[i] = logical[i]
            else:
                # Place from the end (top): segments nseg-use_len .. nseg-1
                for i in range(use_len):
                    full[nseg - 1 - i] = logical[i]

            out[spec] = full
        return out

    def _map_extend(
        self, segs: List[Optional[gl.ColorRGBA]]
    ) -> Dict[LightSpec, List[Optional[gl.ColorRGBA]]]:
        # Build the interleaved route: index 0 across all lights, then index 1, etc.
        # For each spec, determine how many indices it contributes.
        lens = [min(spec.use_len or spec.light.num_segments, spec.light.num_segments) for spec in self.specs]
        max_len = max(lens) if lens else 0

        route: List[Tuple[int, int]] = []  # (spec_idx, segment_index_in_that_light)
        for p in range(max_len):
            for s_idx, spec in enumerate(self.specs):
                if p >= lens[s_idx]:
                    continue
                if not spec.flip:
                    seg_index = p  # 0-based
                else:
                    seg_index = spec.light.num_segments - 1 - p  # from the far end
                route.append((s_idx, seg_index))

        # Right-fill logical input to full route length with None
        logical = list(segs) + [None] * max(0, len(route) - len(segs))

        # Prepare output buffers
        out: Dict[LightSpec, List[Optional[gl.ColorRGBA]]] = {
            spec: [None] * spec.light.num_segments for spec in self.specs
        }

        for pos, (s_idx, seg_index) in enumerate(route[: len(logical)]):
            spec = self.specs[s_idx]
            out[spec][seg_index] = logical[pos]

        return out
