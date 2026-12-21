#!/usr/bin/env python3
"""Deterministic TM35 1:50 000 sheet selection from TIFF metadata only.

Input: the first 131,072 bytes of the 2023 bm_manty_runkokuori GeoTIFF
(classic TIFF header, full-resolution IFD, TileOffsets and TileByteCounts).
No pixel value is read. The rule:

1. candidates = every TM35 1:50 000 sheet (48 km x 24 km, 3000 x 1500 px)
   that lies entirely inside the raster;
2. score = area-weighted mean LZW TileByteCounts of the 512x512 tiles that
   cover the sheet (bytes per tile area). Water, farmland and areas outside
   Finland are stored as long 32767 runs that compress to ~2 KB per tile,
   while forest pixels compress poorly, so the score tracks forest cover;
3. keep candidates with score >= MIN_SCORE;
4. keep only the best-scoring 1:50 000 child of each 1:100 000 parent sheet
   (ties broken by sheet code), which spreads the selection over the country;
5. sort by sheet code.

Usage: select_sheets.py HEADER.bin [--tsv OUT.tsv]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msnfi_tiff as m  # noqa: E402

MIN_SCORE = 480000
COLUMNS = ["sheet", "x0", "y0", "nx", "ny", "e_min", "n_min", "score",
           "tile_row0", "tile_row1", "tile_col0", "tile_col1"]


def all_50k_codes():
    for row in m.ROWS:
        for col in range(2, 7):
            for q1 in range(1, 5):
                for q2 in range(1, 5):
                    yield "%s%d%d%d" % (row, col, q1, q2)


def select(info):
    tx, _ = m.check_layout(info)
    counts = info["tile_byte_counts"]
    cands = []
    for code in all_50k_codes():
        try:
            x0, y0, nx, ny = m.sheet_window(code, info)
        except ValueError as exc:
            if "outside raster" in str(exc):
                continue
            raise
        acc = 0.0
        runs = m.window_tiles(x0, y0, nx, ny)
        for r, c0, c1 in runs:
            for c in range(c0, c1 + 1):
                ox = min(x0 + nx, (c + 1) * m.TILE) - max(x0, c * m.TILE)
                oy = min(y0 + ny, (r + 1) * m.TILE) - max(y0, r * m.TILE)
                acc += counts[r * tx + c] * ox * oy
        # overlap-weighted mean tile byte count over the sheet window
        score = int(round(acc / (nx * ny)))
        e_min, n_min, _, _ = m.sheet_bounds(code)
        cands.append({
            "sheet": code, "x0": x0, "y0": y0, "nx": nx, "ny": ny,
            "e_min": e_min, "n_min": n_min, "score": score,
            "tile_row0": runs[0][0], "tile_row1": runs[-1][0],
            "tile_col0": runs[0][1], "tile_col1": runs[0][2],
        })
    best = {}
    for c in cands:
        if c["score"] < MIN_SCORE:
            continue
        parent = c["sheet"][:3]
        cur = best.get(parent)
        if cur is None or (c["score"], cur["sheet"]) > (cur["score"], c["sheet"]):
            best[parent] = c
    return sorted(best.values(), key=lambda c: c["sheet"]), len(cands)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("header")
    ap.add_argument("--tsv")
    a = ap.parse_args()
    with open(a.header, "rb") as fh:
        info = m.parse_first_ifd(fh.read())
    sel, ncand = select(info)
    lines = ["\t".join(COLUMNS)]
    for c in sel:
        lines.append("\t".join(str(c[k]) for k in COLUMNS))
    text = "\n".join(lines) + "\n"
    if a.tsv:
        with open(a.tsv, "w") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    print("candidates=%d selected=%d" % (ncand, len(sel)), file=sys.stderr)


if __name__ == "__main__":
    main()
