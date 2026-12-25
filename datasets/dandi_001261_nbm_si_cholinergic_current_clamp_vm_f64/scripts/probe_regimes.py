#!/usr/bin/env python3
"""Author-time regime survey (documentation; not used by download/build/verify).

Input: the version-pinned asset listing (assets.json, metadata=true&order=path) and, for every
asset, the first 98,304 bytes fetched with
  curl -fsS -r 0-98303 -o heads/<i>.bin https://dandiarchive.s3.amazonaws.com/blobs/<b[0:3]>/<b[3:6]>/<b>
(i = 0-based listing position). In every file the first CurrentClampSeries data block starts at
byte 10,240, so the first 10,000 float64 values of the first sweep are classified: nearest-level
gap, median one-level gap (gaps < 1.5 x nearest), float32-exact share, distinct count.
Output: regime_survey.tsv (one row per asset).
"""
import array
import json
import statistics
import struct
import sys
from pathlib import Path


def main() -> int:
    listing, heads, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    results = json.loads(listing.read_text())["results"]
    lines = ["position\tasset_id\tspecies\tsize_bytes\tselected_gt_9MB\tfirst_sweep_distinct_of_10000\t"
             "nearest_gap_v\tmedian_unit_gap_v\tfloat32_exact_share\tregime\tpath"]
    for i, r in enumerate(results):
        b = (heads / f"{i}.bin").read_bytes()[10240:10240 + 80000]
        v = array.array("d")
        v.frombytes(b)
        levels = sorted(set(v))
        gaps = [y - x for x, y in zip(levels, levels[1:])]
        g0 = min(gaps)
        mu = statistics.median([g for g in gaps if g < 1.5 * g0])
        f32 = sum(1 for x in v if struct.unpack("<f", struct.pack("<f", x))[0] == x) / len(v)
        if f32 > 0.99:
            regime = "float32_exact"
        elif 3.2200e-6 <= g0 <= 3.2207e-6 and 3.2200e-6 <= mu <= 3.2207e-6:
            regime = "A_3.22038e-6"
        else:
            regime = f"other_{mu:.5e}"
        species = r["metadata"]["wasAttributedTo"][0]["species"]["name"].split(" - ")[0]
        lines.append(f"{i}\t{r['asset_id']}\t{species}\t{r['size']}\t{int(r['size'] > 9_000_000)}\t{len(levels)}\t"
                     f"{g0:.7e}\t{mu:.7e}\t{f32:.3f}\t{regime}\t{r['path']}")
    out.write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
