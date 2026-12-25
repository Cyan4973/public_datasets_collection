"""Validate the downloaded leading-row prefix of dataset-calib-imu-static2.npy.

usage: check_prefix.py <prefix_file>

Checks: exact size 80 + 15,000,000 * 64; exact pinned .npy header; the pinned
sha256 of six windows inside the prefix; the full-prefix sha256 when pinned;
then a semantic scan: every value of all 8 columns finite, timestamps strictly
increasing, gyro_x and accel_z on their exact ADC lattices. Prints the
full-prefix sha256. Exit 1 on any failure.
"""
from __future__ import annotations

import hashlib
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imu_common as C  # noqa: E402


def main() -> int:
    path = sys.argv[1]
    size = os.path.getsize(path)
    if size != C.PREFIX_BYTES:
        raise C.ValidationError(f"prefix size {size} != {C.PREFIX_BYTES}")
    with open(path, "rb") as fh:
        C.check_header(fh.read(C.HEADER_LEN))
        for off, length, want in C.WINDOW_PINS:
            fh.seek(off)
            got = hashlib.sha256(fh.read(length)).hexdigest()
            if got != want:
                raise C.ValidationError(f"window sha256 mismatch at offset {off}: {got} != {want}")
    print(f"size, header and {len(C.WINDOW_PINS)} window pins OK")

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 24)
            if not b:
                break
            h.update(b)
    digest = h.hexdigest()
    print(f"prefix_sha256 {digest}")
    if C.PREFIX_SHA256 and digest != C.PREFIX_SHA256:
        raise C.ValidationError(f"prefix sha256 {digest} != pinned {C.PREFIX_SHA256}")

    isfinite = math.isfinite
    last_t = -math.inf
    for first, a in C.iter_row_chunks(path, C.PREFIX_ROWS):
        bad = [i for i, x in enumerate(a) if not isfinite(x)]
        if bad:
            raise C.ValidationError(f"non-finite value at row {first + bad[0] // 8}, column {bad[0] % 8}")
        t = a[0::8]
        prev = last_t
        for i, x in enumerate(t):
            if not x > prev:
                raise C.ValidationError(f"timestamp not increasing at row {first + i}: {prev} -> {x}")
            prev = x
        last_t = prev
        for sid, col, role, step in C.SERIES:
            if step is None:
                continue
            fails = C.lattice_failures(a[col::8], step)
            if fails:
                raise C.ValidationError(f"{sid}: {len(fails)} off-lattice values in rows {first}.., first {fails[0]!r}")
    print(f"semantic scan OK: {C.PREFIX_ROWS} rows, last timestamp {last_t:.6f} s")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except C.ValidationError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
