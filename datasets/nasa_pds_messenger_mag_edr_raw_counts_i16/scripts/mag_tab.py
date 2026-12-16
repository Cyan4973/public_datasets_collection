#!/usr/bin/env python3
"""Parser + semantic validator for MESSENGER MAG EDR science tables (MAGSCI*.TAB).

PDS3 FIXED_LENGTH ASCII table, RECORD_BYTES = 43 (CR LF terminated), 5 columns:
  TIME_TAG (F14.2, MET seconds), ACTUAL_RANGE (0 = 1530 nT, 1 = 51300 nT),
  SAMPLE_X, SAMPLE_Y, SAMPLE_Z (signed integer counts, already DN - 65536 when DN > 32768).

This module splits each record on ',' and strips the fields (build path).
scripts/verify.py decodes the same bytes independently with fixed column offsets.

Usage as a script (download-time validation):
  mag_tab.py validate TAB_PATH EXPECTED_ROWS
"""
import json
import sys
from array import array

RECORD_BYTES = 43
FULL_RATE_STEP_CS = 5  # 0.05 s = 20 samples/s, in centiseconds
MIN_FULL_RATE_STEP_FRACTION = 0.995
I16_MIN, I16_MAX = -32768, 32767


class TableError(Exception):
    pass


def parse_table(path, expected_rows):
    """Return (stats, x, y, z) with x/y/z as array('h') in row order.

    Raises TableError on any structural or semantic violation:
    wrong size/record layout, ACTUAL_RANGE != 0 (none may be dropped), values
    outside int16, non-increasing TIME_TAG, or a cadence other than 20 sps.
    """
    with open(path, "rb") as f:
        data = f.read()
    if len(data) != expected_rows * RECORD_BYTES:
        raise TableError(f"size {len(data)} != {expected_rows} x {RECORD_BYTES}")
    text = data.decode("ascii")
    lines = text.split("\r\n")
    if lines[-1] != "":
        raise TableError("table does not end with CR LF")
    lines.pop()
    if len(lines) != expected_rows:
        raise TableError(f"{len(lines)} CRLF records != {expected_rows} (embedded CR/LF?)")
    x = array("h")
    y = array("h")
    z = array("h")
    steps = {}
    prev_t = None
    n_range1 = 0
    t_first = t_last = None
    for i, line in enumerate(lines):
        if len(line) != RECORD_BYTES - 2:
            raise TableError(f"row {i}: length {len(line)}")
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            raise TableError(f"row {i}: {len(parts)} fields")
        ts, rng, sx, sy, sz = parts
        whole, dot, frac = ts.partition(".")
        if dot != "." or len(frac) != 2:
            raise TableError(f"row {i}: TIME_TAG {ts!r} not F14.2")
        t = int(whole) * 100 + int(frac)
        if rng != "0":
            if rng == "1":
                n_range1 += 1
                continue
            raise TableError(f"row {i}: ACTUAL_RANGE {rng!r}")
        vx, vy, vz = int(sx), int(sy), int(sz)
        for v in (vx, vy, vz):
            if v < I16_MIN or v > I16_MAX:
                raise TableError(f"row {i}: sample {v} outside int16")
        if prev_t is not None:
            d = t - prev_t
            if d <= 0:
                raise TableError(f"row {i}: TIME_TAG not increasing ({prev_t} -> {t} cs)")
            steps[d] = steps.get(d, 0) + 1
        else:
            t_first = t
        prev_t = t
        t_last = t
        x.append(vx)
        y.append(vy)
        z.append(vz)
    if n_range1:
        raise TableError(f"{n_range1} rows with ACTUAL_RANGE = 1 (51300 nT range); "
                         "pinned days must be 100% range 0")
    n_steps = sum(steps.values())
    ordered = sorted(steps.items())
    acc = 0
    median = None
    for d, c in ordered:
        acc += c
        if acc * 2 >= n_steps:
            median = d
            break
    frac_full = steps.get(FULL_RATE_STEP_CS, 0) / n_steps
    if median != FULL_RATE_STEP_CS:
        raise TableError(f"median TIME_TAG step {median} cs != 5 cs (not a 20 sps day)")
    if frac_full < MIN_FULL_RATE_STEP_FRACTION:
        raise TableError(f"only {frac_full:.5f} of steps are 0.05 s (< {MIN_FULL_RATE_STEP_FRACTION})")
    if min(steps) < FULL_RATE_STEP_CS:
        raise TableError(f"step {min(steps)} cs shorter than 0.05 s (rate above 20 sps)")
    for name, arr in (("X", x), ("Z", z)):
        if min(arr) == max(arr):
            raise TableError(f"SAMPLE_{name} constant")
    top = sorted(steps.items(), key=lambda kv: -kv[1])[:6]
    stats = {
        "rows": len(lines),
        "rows_kept": len(z),
        "rows_dropped_range1": n_range1,
        "time_tag_first_cs": t_first,
        "time_tag_last_cs": t_last,
        "median_step_cs": median,
        "full_rate_step_fraction": round(frac_full, 7),
        "steps_not_0p05": n_steps - steps.get(FULL_RATE_STEP_CS, 0),
        "max_step_cs": max(steps),
        "top_steps_cs": [[d, c] for d, c in top],
        "x_min": min(x), "x_max": max(x),
        "y_min": min(y), "y_max": max(y),
        "z_min": min(z), "z_max": max(z),
    }
    return stats, x, y, z


def main():
    if len(sys.argv) != 4 or sys.argv[1] != "validate":
        sys.exit(__doc__)
    try:
        stats, _, _, _ = parse_table(sys.argv[2], int(sys.argv[3]))
    except (TableError, UnicodeDecodeError, ValueError) as e:
        print(f"INVALID {sys.argv[2]}: {e}")
        sys.exit(1)
    print("valid " + json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
