#!/usr/bin/env python3
"""Synthetic self-test for gridmet_th.py (run before build and verify).

Checks, without any downloaded file:
* calendar selection: 24 dates per year, correct 0-based day index in leap
  (1980, 2000, 2020, 2024) and non-leap years (1990, 2010, 2021), year lengths;
* both chunk-assembly routes (build row-copy and verify gather) on a small
  synthetic chunked cube whose shape leaves partial edge chunks on the day,
  lat and lon axes, with the padded region filled with poison values; the
  result must equal the value formula exactly (C order, edge cropping);
* both statistics routes (Counter and 2-byte histogram) agree, including
  fill/0/360 counts, and reject out-of-range values;
* the HEAD-header parser takes the last response block.
"""
from __future__ import annotations

import array
import datetime as dt
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gridmet_th as g  # noqa: E402


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def test_calendar() -> None:
    for year, leap in ((1980, True), (1990, False), (2000, True), (2010, False), (2020, True), (2021, False), (2024, True), (1900, False)):
        check(g.year_length(year) == (366 if leap else 365), f"year length {year}")
        dates = g.selected_dates(year)
        check(len(dates) == 24 and len(set(dates)) == 24, f"24 dates {year}")
        check(g.day_index(dt.date(year, 1, 1)) == 0 and g.day_index(dt.date(year, 1, 15)) == 14, "jan")
        check(g.day_index(dt.date(year, 3, 1)) == (60 if leap else 59), f"mar 1 {year}")
        check(g.day_index(dt.date(year, 12, 15)) == (349 if leap else 348), f"dec 15 {year}")
        check(all(0 <= g.day_index(d) < g.year_length(year) for d in dates), "range")
    check(g.EXPECTED_SAMPLES == 144, "expected samples")
    check(g.sample_rel(dt.date(2000, 2, 15)).endswith("/2000/gridmet_th_20000215.bin"), "sample path")


def value(t: int, y: int, x: int) -> int:
    if (y * 7 + x * 3) % 11 == 0:
        return g.FILL
    return (t * 37 + y * 13 + x * 5) % 361


def test_assembly() -> None:
    # Same edge structure as the real grid, scaled down: every axis ends in a
    # partial chunk (13 = 2*5 + 3, 30 = 4*7 + 2, 50 = 4*11 + 6).
    shape3 = (13, 30, 50)
    chunk = (5, 7, 11)
    ct, cy, cx = chunk
    store = {}
    for t0 in range(0, shape3[0], ct):
        for y0 in range(0, shape3[1], cy):
            for x0 in range(0, shape3[2], cx):
                arr = array.array("H")
                for t in range(ct):
                    for y in range(cy):
                        for x in range(cx):
                            tt, yy, xx = t0 + t, y0 + y, x0 + x
                            inside = tt < shape3[0] and yy < shape3[1] and xx < shape3[2]
                            arr.append(value(tt, yy, xx) if inside else 54321)  # poison padding
                if sys.byteorder != "little":
                    arr.byteswap()
                store[(t0, y0, x0)] = zlib.compress(arr.tobytes(), 9)

    def inflate(key):
        return zlib.decompress(store[key])

    days = [0, 3, 4, 5, 9, 10, 12]
    shape = shape3[1:]
    a = g.assemble_days_rowcopy(None, days, shape=shape, chunk=chunk, inflate=inflate)
    cache: dict = {}
    for d in days:
        want = array.array("H", [value(d, y, x) for y in range(shape[0]) for x in range(shape[1])])
        if sys.byteorder != "little":
            want.byteswap()
        want_b = want.tobytes()
        b = g.assemble_day_gather(None, d, cache, shape=shape, chunk=chunk, inflate=inflate)
        check(a[d] == want_b, f"row-copy route wrong for day {d}")
        check(b == want_b, f"gather route wrong for day {d}")
        vals = array.array("H")
        vals.frombytes(b)
        check(54321 not in vals, f"padding leaked into day {d}")


def test_stats() -> None:
    vals = array.array("H", [g.FILL] * 300_000 + [v % 361 for v in range(g.VALUE_COUNT - 300_000)])
    raw = vals.tobytes() if sys.byteorder == "little" else None
    if raw is None:
        vals.byteswap()
        raw = vals.tobytes()
    s1, s2 = g.stats_counter(raw), g.stats_bytes(raw)
    check(s1 == s2, f"stats routes disagree: {s1} vs {s2}")
    check(s1["fill_count"] == 300_000 and s1["nonfill_min"] == 0 and s1["nonfill_max"] == 360, "stats values")
    check(s1["stored_max"] == g.FILL, "stored max includes fill")
    g.check_degeneracy(s1, "synthetic")
    bad = bytearray(raw)
    bad[10:12] = (361).to_bytes(2, "little")
    for fn in (g.stats_counter, g.stats_bytes):
        try:
            fn(bytes(bad))
        except g.RecipeError:
            continue
        check(False, f"{fn.__name__} accepted value 361")
    const = array.array("H", [7] * g.VALUE_COUNT).tobytes()
    try:
        g.check_degeneracy(g.stats_counter(const), "constant")
        check(False, "constant field accepted")
    except g.RecipeError:
        pass


def test_head_parser() -> None:
    size, etag, lm, _ = g.PINS[2010]
    text = ("HTTP/1.1 200 Connection established\r\n\r\n"
            f"HTTP/2 200 \r\ncontent-length: {size}\r\netag: {etag}\r\nlast-modified: {lm}\r\n\r\n")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "h"
        p.write_text(text)
        check(g.cmd_check_head(type("A", (), {"year": 2010, "headers": str(p)})()) == 0, "head parse")
        p.write_text(text.replace(etag, '"x"'))
        try:
            g.cmd_check_head(type("A", (), {"year": 2010, "headers": str(p)})())
            check(False, "etag drift accepted")
        except g.RecipeError:
            pass


def main() -> int:
    test_calendar()
    test_assembly()
    test_stats()
    test_head_parser()
    print("selftest_gridmet: OK (calendar, edge-chunk assembly x2 routes, stats x2 routes, HEAD parser)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
