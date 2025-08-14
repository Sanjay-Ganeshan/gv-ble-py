#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
from typing import Final, Optional, Iterable, Any
import asyncio
import json
import random

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.characteristic import BleakGATTCharacteristic

# =============================
# Models & static configuration
# =============================

class ModelNumber(Enum):
    H617A = "H617A"
    H6076 = "H6076"

DEVICE_STORE_FILENAME = "known_devices.json"

# Treat each device as this many segments
NUM_SEGMENTS: dict[ModelNumber, int] = {
    ModelNumber.H617A: 15,
    ModelNumber.H6076: 15,
}

# Govee vendor control characteristic candidates (common variants)
_VENDOR_PREFIX: Final[str] = "00010203-0405-0607-0809-0a0b0c0d"
_CTRL_UUIDS: Final[tuple[str, ...]] = (
    f"{_VENDOR_PREFIX}2b11",
    f"{_VENDOR_PREFIX}2b12",
)

# =============================
# Persistence (alias ↔ device)
# =============================

@dataclass
class KnownDevice:
    alias: str
    address: str
    model: str              # stored as string; parsed to ModelNumber at load
    last_name: str = ""     # last seen BLE name like Govee_H617A_1234

def _store_path() -> Path:
    return Path(__file__).with_name(DEVICE_STORE_FILENAME)

def load_known_devices() -> dict[str, KnownDevice]:
    """
    Load saved devices as {alias: KnownDevice}.
    Back-compat: if file is legacy {mac: alias}, convert to KnownDevice with unknown model.
    """
    p = _store_path()
    if not p.exists():
        return {}

    raw: Any = json.loads(p.read_text())
    known: dict[str, KnownDevice] = {}

    # New structured format
    if isinstance(raw, dict) and "devices" in raw and isinstance(raw["devices"], dict):
        for alias, entry in raw["devices"].items():
            try:
                known[alias] = KnownDevice(
                    alias=alias,
                    address=entry["address"],
                    model=entry["model"],
                    last_name=entry.get("last_name", ""),
                )
            except Exception:
                continue
        return known

    # Legacy format: {address: alias}
    if isinstance(raw, dict):
        for address, alias in raw.items():
            if not isinstance(alias, str):
                continue
            known[alias] = KnownDevice(alias=alias, address=address, model="", last_name="")
        return known

    return {}

def save_known_devices(devs: dict[str, KnownDevice]) -> None:
    p = _store_path()
    payload = {
        "version": 1,
        "devices": {alias: asdict(kd) for alias, kd in devs.items()},
    }
    p.write_text(json.dumps(payload, indent=2, sort_keys=True))

# =============================
# RGBA schema (0..1 inputs)
# =============================

def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x

def _to255(x: float) -> int:
    return int(round(_clamp01(x) * 255))

def _to100(x: float) -> int:
    return int(round(_clamp01(x) * 100))

@dataclass
class ColorRGBA:
    """R,G,B,A in 0..1 (A = brightness)."""
    r: float
    g: float
    b: float
    a: float

    def __post_init__(self) -> None:
        self.r = _clamp01(self.r)
        self.g = _clamp01(self.g)
        self.b = _clamp01(self.b)
        self.a = _clamp01(self.a)

    def rgb_bytes(self) -> bytes:
        return bytes([_to255(self.r), _to255(self.g), _to255(self.b)])

    def brightness_0_100(self) -> int:
        return _to100(self.a)

# =============================
# BLE + frame utilities (internal)
# =============================

def _xor_checksum(first_19: bytes) -> int:
    cs = 0
    for b in first_19:
        cs ^= b
    return cs & 0xFF

def _frame_20(payload19: Iterable[int]) -> bytes:
    first = bytes(payload19)
    assert len(first) == 19, f"expected 19 payload bytes, got {len(first)}"
    return first + bytes([_xor_checksum(first)])

def _frame_power(on: bool) -> bytes:
    return _frame_20(bytes([0x33, 0x01, 0x01 if on else 0x00] + [0x00] * 16))

def _frame_brightness_global(level_0_100: int) -> bytes:
    ll = max(0, min(100, level_0_100))
    return _frame_20(bytes([0x33, 0x04, ll] + [0x00] * 16))

def _frame_color_global_rgb_bytes(rgb: bytes) -> bytes:
    r, g, b = rgb
    return _frame_20(bytes([0x33, 0x05, 0x02, r, g, b] + [0x00] * 13))

def _mask_bytes_from_indices(indices: Iterable[int]) -> tuple[int, int]:
    id1 = 0
    id2 = 0
    for idx in indices:
        if idx <= 0:
            continue
        bit = idx - 1
        if bit < 8:
            id1 |= (1 << bit)
        else:
            id2 |= (1 << (bit - 8))
    return id1 & 0xFF, id2 & 0xFF

def _frame_segments_color_rgb_bytes(rgb: bytes, seg_indices: Iterable[int]) -> bytes:
    r, g, b = rgb
    id1, id2 = _mask_bytes_from_indices(seg_indices)
    payload = [
        0x33, 0x05, 0x15, 0x01, r, g, b,
        0x00, 0x00, 0x00, 0x00, 0x00,
        id1, id2,
        0x00, 0x00, 0x00, 0x00, 0x00
    ]
    return _frame_20(bytes(payload))

def _frame_segments_brightness(level_0_100: int, seg_indices: Iterable[int]) -> bytes:
    ll = max(0, min(100, level_0_100))
    id1, id2 = _mask_bytes_from_indices(seg_indices)
    payload = [
        0x33, 0x05, 0x15, 0x02, ll,
        id1, id2,
    ] + [0x00] * (19 - 7)
    assert len(payload) == 19
    return _frame_20(bytes(payload))


def _build_segment_frames_from_specs(
    segments: list[SegmentSpec],
) -> list[bytes]:
    """
    Build the minimal set of frames for the given segment specs:
      - Color-by-group frames (0x33 0x05 0x15 0x01 ...)
      - Brightness-by-group frames (0x33 0x05 0x15 0x02 ...)
      - OFF segments painted black (some FW ignore per-seg bri=0)
    """
    color_groups: dict[bytes, list[int]] = {}
    bright_groups: dict[int, list[int]] = {}
    off_indices: list[int] = []

    for idx, spec in enumerate(segments, start=1):
        if spec is None:
            off_indices.append(idx)
            continue
        rgb = spec.rgb_bytes()
        bri = spec.brightness_0_100()
        color_groups.setdefault(rgb, []).append(idx)
        bright_groups.setdefault(bri, []).append(idx)

    frames: list[bytes] = []
    # Colors first (device expects color->level order for best results)
    for rgb, idxs in color_groups.items():
        frames.append(_frame_segments_color_rgb_bytes(rgb, idxs))
    # Then levels per group
    for bri, idxs in bright_groups.items():
        frames.append(_frame_segments_brightness(bri, idxs))
    # Finally ensure OFF segments are visually dark
    if off_indices:
        frames.append(_frame_segments_color_rgb_bytes(b"\x00\x00\x00", off_indices))

    return frames





# =============================
# Public device class
# =============================

SegmentSpec = Optional[ColorRGBA]  # None = off

class GoveeLight:
    def __init__(self, model: ModelNumber, device: BLEDevice) -> None:
        self.model: ModelNumber = model
        self.device: BLEDevice = device
        self.address: str = device.address
        self.name: str = device.name or device.address
        self.num_segments: int = NUM_SEGMENTS[self.model]

        self._client: Optional[BleakClient] = None
        self._ctrl_char: Optional[BleakGATTCharacteristic] = None

    # ---- connection & write helpers ----
    async def _ensure_connected(self) -> None:
        if self._client and self._client.is_connected and self._ctrl_char:
            return

        # If our BLEDevice came from rediscover(), it has no WinRT details.
        # On Windows, BleakClient(BLEDevice-without-adv) crashes.
        target = self.device if getattr(self.device, "details", None) else self.address

        self._client = BleakClient(target)
        await self._client.connect()
        if not self._client.is_connected:
            raise RuntimeError(f"Failed to connect to {self.address}")

        # Services: on some Bleak versions, .services may be empty until explicitly fetched.
        svcs = getattr(self._client, "services", None)
        if not svcs or len(list(svcs)) == 0:
            try:
                svcs = await self._client.get_services()  # works on >=0.22
            except AttributeError:
                # Very old Bleak: force a read by touching services again
                svcs = self._client.services

        # Resolve control characteristic (…2b11/…2b12)
        ctrl = None
        for svc in svcs:
            if _VENDOR_PREFIX in svc.uuid.lower():
                for ch in svc.characteristics:
                    if ch.uuid.lower() in _CTRL_UUIDS:
                        ctrl = ch
                        break
            if ctrl:
                break
        if not ctrl:
            # Broad sweep as fallback in case vendor service UUID differs
            for svc in svcs:
                for ch in svc.characteristics:
                    if ch.uuid.lower() in _CTRL_UUIDS:
                        ctrl = ch
                        break
                if ctrl:
                    break
        if not ctrl:
            raise RuntimeError("Control characteristic not found (…2b11/…2b12)")

        self._ctrl_char = ctrl


    async def _send(self, frame: bytes) -> None:
        await self._ensure_connected()
        assert self._client and self._ctrl_char
        await self._client.write_gatt_char(self._ctrl_char, frame, response=True)

    # ---- user-facing API (RGBA 0..1; all support delay) ----
    async def off(self, delay: float = 0.0) -> None:
        await self._send(_frame_power(False))
        if delay > 0: await asyncio.sleep(delay)

    async def on(self, delay: float = 0.0) -> None:
        await self._send(_frame_power(True))
        if delay > 0: await asyncio.sleep(delay)

    async def set_color(self, color: ColorRGBA, delay: float = 0.0) -> None:
        """
        Set whole light to an RGBA color.
        Sends color (R,G,B) then brightness (A).
        """
        await self._send(_frame_color_global_rgb_bytes(color.rgb_bytes()))
        await self._send(_frame_brightness_global(color.brightness_0_100()))
        if delay > 0: await asyncio.sleep(delay)

    async def set_segments(self, segments: list[SegmentSpec], offset: int = 0, delay: float = 0.0) -> None:
        """
        Per-segment RGBA (0..1). None = off.
        Sends a minimal burst of frames using write-without-response for near-instant updates.
        """
        expected = self.num_segments
        #assert len(segments) == expected, f"Expected {expected} segments, got {len(segments)}"
        if len(segments) < expected:
            segments = segments + [None] * (expected - len(segments))
        if offset > 0:
            segments = [None] * offset + segments

        frames = _build_segment_frames_from_specs(segments)
        await self._send_many_fast(frames)

        if delay > 0:
            await asyncio.sleep(delay)
        
    async def _send_many_fast(self, frames: list[bytes]) -> None:
        """
        Push a burst of frames as fast as the stack allows.
        Try write-without-response; if the platform/char rejects it, fall back to response=True.
        """
        await self._ensure_connected()
        assert self._client and self._ctrl_char

        try:
            for fr in frames:
                # Fast path: no response/ACK per frame
                await self._client.write_gatt_char(self._ctrl_char, fr, response=False)
            return
        except Exception:
            # Some stacks/characteristics don't allow WNR; degrade gracefully.
            for fr in frames:
                await self._client.write_gatt_char(self._ctrl_char, fr, response=True)




    async def test_lights(self, delay: float = 0.0) -> None:
        await self.on(delay=delay)
        await self.off(delay=delay)
        await self.on(delay=delay)

        # Pure colors with different brightness (RGBA)
        await self.set_color(ColorRGBA(1.0, 0.0, 0.0, 0.4), delay=delay)  # red, 40%
        await self.set_color(ColorRGBA(0.0, 0.6, 1.0, 0.8), delay=delay)  # cyan-ish, 80%

        # Per-segment color bar demo
        n = self.num_segments
        specs: list[Optional[ColorRGBA]] = []
        for i in range(1, n + 1):
            if i % 5 == 0:
                specs.append(None)
            else:
                specs.append(ColorRGBA(
                    1.0 if i % 3 == 0 else 0.0,
                    1.0 if i % 3 == 1 else 0.0,
                    1.0 if i % 3 == 2 else 0.0,
                    0.6
                ))
        await self.set_segments(specs, delay=delay)

# =============================
# Discovery
# =============================

def _parse_govee_name(name: str) -> Optional[tuple[ModelNumber, str]]:
    if not name or not name.startswith("Govee_"):
        return None
    parts = name.split("_")
    if len(parts) < 2:
        return None
    try:
        model = ModelNumber(parts[1])
    except Exception:
        return None
    suffix = parts[2] if len(parts) >= 3 else ""
    return model, suffix

async def discover() -> dict[str, GoveeLight]:
    """
    Scan for Govee lights and return {alias_or_mac: GoveeLight}.
    Also updates/saves the device store with model and last_name.
    """
    existing = load_known_devices()
    updated: dict[str, KnownDevice] = {a: kd for a, kd in existing.items()}
    by_alias: dict[str, GoveeLight] = {}

    devices: list[BLEDevice] = await BleakScanner.discover(timeout=8.0)

    for d in devices:
        parsed = _parse_govee_name(d.name or "")
        if not parsed:
            continue
        model, _ = parsed
        if model not in NUM_SEGMENTS:
            continue

        # If address is known, reuse its alias; otherwise use the MAC as alias by default
        alias = None
        for a, kd in existing.items():
            if kd.address == d.address:
                alias = a
                break
        if alias is None:
            alias = d.address

        updated[alias] = KnownDevice(
            alias=alias,
            address=d.address,
            model=model.value,
            last_name=d.name or "",
        )
        by_alias[alias] = GoveeLight(model=model, device=d)

    save_known_devices(updated)
    return by_alias

# =============================
# Fast path: rediscover (no scan)
# =============================

def _mk_ble_device(address: str, name: str = "") -> BLEDevice:
    return BLEDevice(address=address, name=name or address, details=None, rssi=0)

async def rediscover() -> dict[str, GoveeLight]:
    """
    Build lights from the saved device store without scanning.
    Only entries with a known model are returned.
    """
    known = load_known_devices()
    out: dict[str, GoveeLight] = {}
    for alias, kd in known.items():
        if not kd.model:
            continue
        try:
            model = ModelNumber(kd.model)
        except Exception:
            continue
        dev = _mk_ble_device(kd.address, kd.last_name or alias)
        out[alias] = GoveeLight(model=model, device=dev)
    return out

# =============================
# Example main (serial tests)
# =============================

async def main() -> None:
    """
    Discover all lights, then (serially) run test_lights with a 1s delay after each command.
    """
    lights = await discover()
    if not lights:
        print("No supported Govee lights discovered.")
        return

    print("Discovered:")
    for k, v in lights.items():
        print(f"  {k}: {v.name} [{v.address}] model={v.model.value} segs={v.num_segments}")

    for alias, light in lights.items():
        print(f"\n--- Running test sequence on {alias} ({light.model.value}) ---")
        await light.test_lights(delay=1.0)

if __name__ == "__main__":
    asyncio.run(main())

__all__ = [
    "discover",
    "rediscover",
    "ModelNumber",
    "GoveeLight",
    "ColorRGBA",
    "KnownDevice",
    "load_known_devices",
    "save_known_devices",
]
