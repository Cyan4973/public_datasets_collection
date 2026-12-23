"""Synthetic SHAREE-like WFDB format-80 records for decoder self-tests.

write_synth(dir, name, frames, variant) writes <name>.hea and <name>.dat with
3 interleaved format-80 signals (III, V3, V5) at 128 Hz, gain 35(-5)/mV, and
returns the expected lead-III int8 values (list of ints). The first frame is
(0, 10, 20) like the release files. Lead III exercises every code including
-128 (invalid), -127 and +127, a flat second, and a multi-chunk length.

Variants: "good"; "bad_checksum" (lead V5 checksum off by one); "bad_gain"
(36(-5)/mV); "truncated" (.dat one byte short); "bad_init" (lead III initial
value 1); "bad_name" (signal 0 named II).
"""
from __future__ import annotations

from pathlib import Path


def _signed16(total: int) -> int:
    c = total & 0xFFFF
    return c - 0x10000 if c >= 0x8000 else c


def synth_values(frames: int) -> list[list[int]]:
    leads = [[0], [10], [20]]
    for i in range(1, frames):
        if i < 256 + 1:
            a = i - 1 - 128  # every code -128..127 once
        elif 1024 <= i < 1024 + 128:
            a = 7  # one flat, window-aligned second
        else:
            a = ((i * 37) % 201) - 100 + (i % 3)
        b = ((i * 11) % 61) - 30
        c = ((i * 5) % 41) - 20 + (1 if i % 17 == 0 else 0)
        leads[0].append(max(-128, min(127, a)))
        leads[1].append(b)
        leads[2].append(c)
    return leads


def write_synth(directory: Path, name: str, frames: int = 70001, variant: str = "good") -> list[int]:
    directory.mkdir(parents=True, exist_ok=True)
    leads = synth_values(frames)
    raw = bytearray(3 * frames)
    for s in range(3):
        raw[s::3] = bytes((v + 128) & 0xFF for v in leads[s])
    if variant == "truncated":
        raw = raw[:-1]
    (directory / f"{name}.dat").write_bytes(bytes(raw))
    gain = "36(-5)/mV" if variant == "bad_gain" else "35(-5)/mV"
    names = ["II" if variant == "bad_name" else "III", "V3", "V5"]
    inits = [1 if variant == "bad_init" else 0, 10, 20]
    lines = [f"{name} 3 128 {frames} 12:00:00"]
    for s in range(3):
        ck = _signed16(sum(leads[s]))
        if variant == "bad_checksum" and s == 2:
            ck = _signed16(ck + 1)
        lines.append(f"{name}.dat 80 {gain} 8 0 {inits[s]} {ck} 0 {names[s]}")
    (directory / f"{name}.hea").write_text("\n".join(lines) + "\n")
    return leads[0]


def synth_pin(directory: Path, name: str) -> dict:
    """Pin-like row for a synthetic record (checksums read back from the header)."""
    lines = (directory / f"{name}.hea").read_text().splitlines()
    frames = int(lines[0].split()[3])
    cks = tuple(int(ln.split()[6]) for ln in lines[1:4])
    return {"record": name, "frames": frames, "checksums": cks}
