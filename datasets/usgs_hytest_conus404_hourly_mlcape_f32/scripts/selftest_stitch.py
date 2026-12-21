#!/usr/bin/env python3
"""Self-test of the chunk-stitching code (build scatter and verify band assembly).

Builds a small synthetic zarr-v2-like chunk grid (11 x 13 field, 4 x 4 chunks,
6-hour blocks, NaN padding in edge chunks), compresses each chunk with the zstd
CLI, and checks that both the build path (zstd CLI + stitch_block) and the
verify path (stdlib/CLI decoder + assemble_band) reproduce the expected
row-major fields with the padding cropped.
"""

import array
import math
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conus404_common as C  # noqa: E402

# Real-scale geometry sanity (before patching).
assert (C.NCY, C.NCX) == (6, 8)
assert C.rows_in_chunk_row(5) == 140 and C.cols_in_chunk_col(7) == 142
assert C.CHUNK_BYTES == 17_640_000 and C.FIELD_BYTES == 5_550_020
assert len(C.HOUR_OFFSETS) == 24 and C.HOUR_OFFSETS[-1] == 138

import conus404_mlcape as B  # noqa: E402
import verify_conus404_mlcape as V  # noqa: E402

C.NY, C.NX, C.CT, C.CY, C.CX = 11, 13, 6, 4, 4
C.NCY, C.NCX = 3, 4
C.CHUNK_VALUES = C.CT * C.CY * C.CX
C.CHUNK_BYTES = C.CHUNK_VALUES * 4
C.FIELD_VALUES = C.NY * C.NX
C.FIELD_BYTES = C.FIELD_VALUES * 4
C.HOUR_OFFSETS = [0, 3, 5]


def value(t, y, x):
    return float(t * 1_000_000 + y * 1000 + x)


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    files = {}
    for cy in range(C.NCY):
        for cx in range(C.NCX):
            a = array.array("f")
            for t in range(C.CT):
                for yy in range(C.CY):
                    for xx in range(C.CX):
                        y, x = cy * C.CY + yy, cx * C.CX + xx
                        a.append(value(t, y, x) if (y < C.NY and x < C.NX) else math.nan)
            if sys.byteorder != "little":
                a.byteswap()
            raw_path = tmp / f"{cy}.{cx}.raw"
            raw_path.write_bytes(a.tobytes())
            subprocess.run(["zstd", "-q", "-9", "-f", "--rm", str(raw_path), "-o", str(tmp / f"{cy}.{cx}")],
                           check=True)
            files[(cy, cx)] = tmp / f"{cy}.{cx}"

    fields = B.stitch_block(lambda cy, cx: B.zstd_decompress_file(files[(cy, cx)]))
    for j, k in enumerate(C.HOUR_OFFSETS):
        exp = array.array("f", [value(k, y, x) for y in range(C.NY) for x in range(C.NX)])
        if sys.byteorder != "little":
            exp.byteswap()
        if bytes(fields[j]) != exp.tobytes():
            raise SystemExit(f"selftest FAIL: build stitch mismatch at hour {k}")
        stats, err = B.field_stats(bytes(fields[j]))
        if err or stats["min"] != value(k, 0, 0) or stats["max"] != value(k, C.NY - 1, C.NX - 1):
            raise SystemExit(f"selftest FAIL: field_stats at hour {k}: {err} {stats}")
        for cy in range(C.NCY):
            chunks = [memoryview(V.decompress(files[(cy, cx)])) for cx in range(C.NCX)]
            band = V.assemble_band(chunks, k, cy)
            lo = cy * C.CY * C.NX * 4
            if band != exp.tobytes()[lo:lo + len(band)]:
                raise SystemExit(f"selftest FAIL: verify band mismatch hour {k} band {cy}")
    # NaN padding must be rejected if it ever leaked into a field.
    bad = bytearray(fields[0])
    bad[0:4] = array.array("f", [math.nan]).tobytes()
    if B.field_stats(bytes(bad))[1] is None:
        raise SystemExit("selftest FAIL: NaN not detected")

print("selftest_stitch ok (build scatter + verify band assembly, padding cropped, NaN detected)")
