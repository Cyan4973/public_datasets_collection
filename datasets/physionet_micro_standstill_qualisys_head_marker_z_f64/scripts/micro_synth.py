"""Synthetic QTM TSV text for parser self-tests (no network, deterministic)."""
from __future__ import annotations

import random


def synthetic_tsv(seed: int = 7, frames: int = 1200, year: str = "2015",
                  markers: tuple[str, ...] = ("S1", "S2", "Corner1"),
                  gap_marker: str | None = "S2", gap_frames: tuple[int, int] = (500, 520),
                  trailing_tab_rows: bool = False):
    """Return (text, pin, expected_z) where expected_z maps marker -> list of
    the doubles float() must yield for its Z column. Values are formatted
    with exactly 3 decimals, as QTM does; gap frames are 0.000 on X, Y, Z."""
    rng = random.Random(seed)
    freq = "100.0" if year == "2015" else "100"
    head = [
        f"NO_OF_FRAMES\t{frames}",
        "NO_OF_CAMERAS\t9",
        f"NO_OF_MARKERS\t{len(markers)}",
        f"FREQUENCY\t{freq}",
        "NO_OF_ANALOG\t0",
        "ANALOG_FREQUENCY\t0",
        "DESCRIPTION\t--",
        "TIME_STAMP\t2015-03-12, 10:06:24\t145341.53475869",
        "DATA_INCLUDED\t3D",
        "MARKER_NAMES\t" + "\t".join(markers),
        "\t".join(f"{m} {a}" for m in markers for a in "XYZ") + "\t",
    ]
    base = {m: [rng.uniform(-2000, 2000), rng.uniform(-1000, 2000), rng.uniform(1500, 1900)] for m in markers}
    expected = {m: [] for m in markers}
    rows = []
    for r in range(frames):
        toks = []
        for m in markers:
            gap = m == gap_marker and gap_frames[0] <= r < gap_frames[1]
            for a in range(3):
                if gap:
                    s = "0.000"
                else:
                    base[m][a] += rng.gauss(0.0, 0.05)
                    s = f"{base[m][a]:.3f}"
                    if s == "-0.000":
                        s = "0.000"
                toks.append(s)
                if a == 2:
                    expected[m].append(float(s))
        row = "\t".join(toks)
        if trailing_tab_rows:
            row += "\t"
        rows.append(row)
    text = "\r\n".join(head + rows) + "\r\n"
    pin = {"year": year, "stem": "SYNTH", "file": f"{year}/SYNTH.tsv", "frames": frames, "markers": list(markers)}
    return text, pin, expected
