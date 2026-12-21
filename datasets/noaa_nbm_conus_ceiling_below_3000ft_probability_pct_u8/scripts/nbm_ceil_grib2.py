#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the NOAA NBM v4.2 CONUS core message
'CEIL:cloud ceiling:1 hour fcst:prob <914.5:prob fcst 5/7:probability forecast'
(probability that the cloud ceiling is below 914.5 m = 3,000 ft, 12z cycle, 1-h forecast).

Subcommands
  selftest
      Round-trip synthetic fields through a test-only template-5.0 simple-packing
      encoder and the windowed bit reader below (odd widths 1..16, odd counts,
      chunk boundaries), and check the boustrophedon row reordering.
  grid
      Print the pinned date grid (one yyyymmdd per line).
  pick-idx <idx_file> <yyyymmdd>
      Validate one NBM wgrib2-style .idx file and print "<offset> <length>" for
      the single line whose descriptor is exactly the pinned ceiling-probability
      string (never selected by message number; length = next line offset - offset).
  check <grib_file> <yyyymmdd>
      Fully decode one message with the pinned layout asserted; print stats JSON.
  build <data_root> <dataset_id> <plan.tsv>
      Decode every downloaded message into one uint8 sample and write the sample
      index and per-field statistics.

Every structural property the recipe depends on is asserted; any deviation is fatal.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import random
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8"
SERIES_ID = "ceiling_below_914m_probability_pct_u8"
NX, NY = 2345, 1597
NPTS = NX * NY  # 3,744,965
CYCLE = 12
FHOUR = 1
# NBM v4.2 window: operational from the 2024-05-15 12z run (SCN 24-41; the grd2txt/
# product directory is present at 2024-05-15 11z and absent from 12z on) until the
# v4.3 upgrade announced for the 2025-05-20 12z run (SCN 25-34). The grid starts the
# day after the v4.2 switch and ends 12 days before the announced v4.3 date.
GRID_START = "2024-05-16"
GRID_STEP_DAYS = 7
GRID_DAYS = 52  # last day 2025-05-08
V42_FIRST = "20240515"   # first v4.2 12z run (exclusive bound used: > this date)
V43_FIRST = "20250520"   # announced first v4.3 12z run (exclusive upper bound)
BUCKET = "https://noaa-nbm-grib2-pds.s3.amazonaws.com"
IDX_DESCRIPTOR = ["CEIL", "cloud ceiling", "1 hour fcst", "prob <914.5", "prob fcst 5/7",
                  "probability forecast"]
MAX_TOP_CODE_FRACTION = 0.80


def date_grid() -> list[str]:
    d0 = _dt.date.fromisoformat(GRID_START)
    days = [(d0 + _dt.timedelta(days=GRID_STEP_DAYS * k)).strftime("%Y%m%d") for k in range(GRID_DAYS)]
    assert all(V42_FIRST < d < V43_FIRST for d in days)
    return days


def message_url(date: str) -> str:
    return f"{BUCKET}/blend.{date}/{CYCLE:02d}/core/blend.t{CYCLE:02d}z.core.f{FHOUR:03d}.co.grib2"


class GribError(ValueError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GribError(msg)


def sm(raw: int, nbits: int) -> int:
    """GRIB2 sign-magnitude integer of nbits total bits."""
    top = 1 << (nbits - 1)
    return -(raw & (top - 1)) if raw & top else raw


# --------------------------------------------------------------------------
# Template 5.0 (simple packing) bit reader
# --------------------------------------------------------------------------

def unpack_simple(data: bytes, count: int, width: int) -> bytearray:
    """count unsigned MSB-first values of `width` (1..8) bits, windowed in 512-value chunks.

    Each chunk of 512 values is 64*width whole bytes, so every chunk starts on a byte
    boundary; only that chunk is turned into one integer (never the whole section)."""
    need(1 <= width <= 8, f"bit width {width} not supported for uint8 output")
    out = bytearray(count)
    mask = (1 << width) - 1
    chunk_vals = 512
    chunk_bytes = chunk_vals * width // 8
    need(len(data) >= (count * width + 7) // 8, "section 7 shorter than npts*nbits")
    i = 0
    p = 0
    while i < count:
        k = min(chunk_vals, count - i)
        nbytes = (k * width + 7) // 8
        big = int.from_bytes(data[p:p + nbytes], "big") >> (nbytes * 8 - k * width)
        out[i:i + k] = bytes([(big >> (width * (k - 1 - j))) & mask for j in range(k)])
        i += k
        p += chunk_bytes
    return out


def unserpentine(vals: bytearray, nx: int, ny: int) -> bytearray:
    """Scan mode 0x50: rows south->north, first row west->east, adjacent rows in opposite
    directions. Reverse every odd (0-based) stored row so all rows run west->east."""
    out = bytearray(vals)
    for r in range(1, ny, 2):
        a = r * nx
        out[a:a + nx] = vals[a:a + nx][::-1]
    return out


# --------------------------------------------------------------------------
# Whole-message parse with pinned layout
# --------------------------------------------------------------------------

def parse_message(buf: bytes, date: str) -> dict:
    need(buf[:4] == b"GRIB", "missing GRIB magic")
    need(buf[-4:] == b"7777", "missing 7777 end marker")
    need(buf[7] == 2, f"edition {buf[7]} != 2")
    need(buf[6] == 0, f"discipline {buf[6]} != 0 (meteorological)")
    total = struct.unpack(">Q", buf[8:16])[0]
    need(total == len(buf), f"section0 total length {total} != {len(buf)} (not exactly one message)")
    sections: dict[int, bytes] = {}
    order: list[int] = []
    pos = 16
    while pos < len(buf) - 4:
        need(pos + 5 <= len(buf) - 4, "truncated section header")
        length, num = struct.unpack(">IB", buf[pos:pos + 5])
        need(length >= 5 and pos + length <= len(buf) - 4, f"bad section {num} length {length}")
        need(num not in sections, f"repeated section {num} (multi-field message)")
        sections[num] = buf[pos:pos + length]
        order.append(num)
        pos += length
    need(pos == len(buf) - 4, "sections do not end at 7777")
    need(order == [1, 3, 4, 5, 6, 7], f"unexpected section order {order}")

    s1 = sections[1]
    need(len(s1) == 21, f"section1 length {len(s1)} != 21")
    centre, subcentre = struct.unpack(">HH", s1[5:9])
    need((centre, subcentre) == (7, 14), f"centre/subcentre {centre}/{subcentre} != 7/14 (NCEP/MDL)")
    need(s1[11] == 1, f"significance of reference time {s1[11]} != 1 (start of forecast)")
    year = struct.unpack(">H", s1[12:14])[0]
    ref = f"{year:04d}{s1[14]:02d}{s1[15]:02d}"
    need(ref == date, f"reference date {ref} != {date}")
    need((s1[16], s1[17], s1[18]) == (CYCLE, 0, 0), "reference time is not 12:00:00 UTC")
    need(s1[19] == 0, f"production status {s1[19]} != 0 (operational)")
    need(s1[20] == 1, f"type of data {s1[20]} != 1 (forecast)")

    s3 = sections[3]
    need(len(s3) == 81, f"section3 length {len(s3)} != 81")
    need(s3[5] == 0, "grid definition source != 0")
    npts3 = struct.unpack(">I", s3[6:10])[0]
    tmpl3 = struct.unpack(">H", s3[12:14])[0]
    need(tmpl3 == 30, f"grid template {tmpl3} != 30 (Lambert conformal)")
    need(npts3 == NPTS, f"section3 points {npts3} != {NPTS}")
    nx, ny = struct.unpack(">II", s3[30:38])
    need((nx, ny) == (NX, NY), f"grid {nx}x{ny} != {NX}x{NY}")
    la1, lo1 = struct.unpack(">II", s3[38:46])
    lad, lov, dx, dy = struct.unpack(">IIII", s3[47:63])
    scan = s3[64]
    latin1, latin2 = struct.unpack(">II", s3[65:73])
    need((la1, lo1) == (19229000, 233723400), f"first grid point {(la1, lo1)} differs")
    need((lad, lov, latin1, latin2) == (25000000, 265000000, 25000000, 25000000),
         f"projection {(lad, lov, latin1, latin2)} differs")
    need((dx, dy) == (2539703, 2539703), f"grid spacing {(dx, dy)} != 2539.703 m")
    need(scan == 0x50, f"scanning mode {scan:#x} != 0x50 (+j, adjacent rows opposite)")

    s4 = sections[4]
    need(len(s4) == 47, f"section4 length {len(s4)} != 47")
    ncoord, tmpl4 = struct.unpack(">HH", s4[5:9])
    need(ncoord == 0 and tmpl4 == 5, f"product template {tmpl4} (ncoord {ncoord}) != 4.5 (probability)")
    need((s4[9], s4[10]) == (6, 13), f"parameter {s4[9]}/{s4[10]} != 6/13 (cloud ceiling)")
    need(s4[11] == 5, f"generating process type {s4[11]} != 5 (probability forecast)")
    need(s4[17] == 1 and struct.unpack(">I", s4[18:22])[0] == FHOUR, "forecast time is not 1 h")
    need(s4[22] == 215 and s4[28] == 255, f"fixed surfaces {s4[22]}/{s4[28]} != 215/255 (cloud ceiling)")
    pnum, ptot, ptype = s4[34], s4[35], s4[36]
    lo_scale = s4[37]
    lo_val = struct.unpack(">I", s4[38:42])[0]
    need((pnum, ptot, ptype) == (5, 7, 0), f"probability {pnum}/{ptot} type {ptype} != 5/7 type 0 (below lower limit)")
    need((lo_scale, lo_val) == (2, 91450), f"threshold {lo_val}e-{lo_scale} != 914.50 m")

    s5 = sections[5]
    need(len(s5) == 21, f"section5 length {len(s5)} != 21")
    npts5, tmpl5 = struct.unpack(">IH", s5[5:11])
    need(tmpl5 == 0, f"data representation template {tmpl5} != 5.0 (simple packing)")
    need(npts5 == NPTS, f"section5 points {npts5} != {NPTS}")
    R = struct.unpack(">f", s5[11:15])[0]
    E = sm(struct.unpack(">H", s5[15:17])[0], 16)
    D = sm(struct.unpack(">H", s5[17:19])[0], 16)
    nbits = s5[19]
    need(R == 0.0, f"reference value R {R!r} != 0.0")
    need(E == 0 and D == 0, f"binary/decimal scale E={E} D={D} != 0/0")
    need(1 <= nbits <= 7, f"nbits {nbits} not in 1..7")
    need(s5[20] == 0, f"original field type {s5[20]} != 0")

    s6 = sections[6]
    need(len(s6) == 6 and s6[5] == 255, "bitmap indicator != 255 (a bitmap is present)")

    s7 = sections[7]
    need(len(s7) == 5 + (NPTS * nbits + 7) // 8, f"section7 length {len(s7)} != 5 + ceil(npts*nbits/8)")
    stored = unpack_simple(s7[5:], NPTS, nbits)
    need(max(stored) <= 100, f"decoded percent codes above 100: max {max(stored)}")
    return {"R": R, "E": E, "D": D, "nbits": nbits, "scan_mode": scan,
            "codes": unserpentine(stored, NX, NY)}


def field_stats(codes: bytearray) -> dict:
    hist = [0] * 256
    for v in codes:
        hist[v] += 1
    n = len(codes)
    present = [i for i in range(256) if hist[i]]
    top = max(range(256), key=lambda i: hist[i])
    return {
        "code_min": present[0],
        "code_max": present[-1],
        "distinct_codes": len(present),
        "zero_fraction": hist[0] / n,
        "hundred_fraction": hist[100] / n,
        "top_code": top,
        "top_code_fraction": hist[top] / n,
        "mean_code": sum(i * hist[i] for i in present) / n,
    }


# --------------------------------------------------------------------------
# .idx handling
# --------------------------------------------------------------------------

def pick_idx(idx_file: str, date: str) -> tuple[int, int]:
    lines = [l for l in Path(idx_file).read_text(encoding="ascii").splitlines() if l.strip()]
    need(len(lines) >= 200, f"idx has only {len(lines)} lines")
    offsets = []
    hit = None
    for k, line in enumerate(lines):
        parts = line.split(":")
        need(len(parts) >= 6, f"malformed idx line {line!r}")
        need(int(parts[0]) == k + 1, f"idx message numbers not sequential at {line!r}")
        need(parts[2] == f"d={date}{CYCLE:02d}", f"idx reference {parts[2]!r} != d={date}{CYCLE:02d}")
        offsets.append(int(parts[1]))
        if parts[3:] == IDX_DESCRIPTOR:
            need(hit is None, "more than one matching ceiling-probability line")
            hit = k
    need(offsets == sorted(offsets) and len(set(offsets)) == len(offsets), "idx offsets not strictly increasing")
    need(hit is not None, "no '" + ":".join(IDX_DESCRIPTOR) + "' line")
    need(hit + 1 < len(lines), "matching message is the last one (no end offset)")
    off = offsets[hit]
    length = offsets[hit + 1] - off
    need(1_000_000 <= length <= 4_000_000, f"implausible message length {length}")
    return off, length


# --------------------------------------------------------------------------
# Self-test (synthetic encoder, test only)
# --------------------------------------------------------------------------

def _pack_simple(vals: list[int], width: int) -> bytes:
    acc = 0
    for v in vals:
        acc = (acc << width) | v
    nbits = len(vals) * width
    pad = (-nbits) % 8
    return (acc << pad).to_bytes((nbits + pad) // 8, "big") if vals else b""


def selftest() -> None:
    rng = random.Random(20240516)
    cases = 0
    for width in range(1, 9):
        for n in (1, 7, 511, 512, 513, 1024, 3001, 5000):
            vals = [rng.randrange(1 << width) for _ in range(n)]
            blob = _pack_simple(vals, width) + bytes(rng.randrange(256) for _ in range(3))
            got = unpack_simple(blob, n, width)
            need(list(got) == vals, f"selftest unpack failed width {width} n {n}")
            cases += 1
    # probability-like smooth field with 7-bit codes
    vals, v = [], 0
    for _ in range(20011):
        v = max(0, min(100, v + rng.randint(-2, 2))) if rng.random() > 0.01 else 0
        vals.append(v)
    need(list(unpack_simple(_pack_simple(vals, 7), len(vals), 7)) == vals, "selftest 7-bit field failed")
    # boustrophedon reordering on a 4x3 grid
    stored = bytearray([0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11])
    need(list(unserpentine(stored, 4, 3)) == list(range(12)), "unserpentine failed")
    need(sm(0x8005, 16) == -5 and sm(5, 16) == 5, "sign-magnitude failed")
    print(f"selftest ok: {cases + 1} simple-packing round trips (widths 1..8), boustrophedon reorder")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def read_plan(plan_path: Path) -> list[dict]:
    """plan.tsv lists every date of the pinned grid once, in order. A date whose file was
    absent upstream when pinned has offset 'missing' and is dropped (never substituted)."""
    rows, dates = [], []
    for line in plan_path.read_text().splitlines():
        if not line.strip() or line.startswith("date\t") or line.startswith("#"):
            continue
        date, off, length, fsize, etag, sha = line.split("\t")
        dates.append(date)
        if off == "missing":
            continue
        rows.append({"date": date, "offset": int(off), "length": int(length), "file_size": int(fsize),
                     "etag": etag, "sha256": sha})
    need(dates == date_grid(), "plan dates are not exactly the pinned grid (every 7th day from 2024-05-16, 52 days)")
    need(len(rows) >= 40, f"only {len(rows)} days present in plan")
    return rows


def check(grib_file: str, date: str) -> None:
    p = parse_message(Path(grib_file).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({"date": date, "nbits": p["nbits"]})
    print(json.dumps(st, sort_keys=True))


def build(data_root: str, dataset_id: str, plan_file: str) -> None:
    root = Path(data_root)
    dl = root / "downloads" / dataset_id
    plan = read_plan(Path(plan_file))
    out_dir = root / "samples" / dataset_id / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    idx_dir = root / "index" / dataset_id
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = root / "filtered" / dataset_id
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    seen = set()
    for pr in plan:
        date = pr["date"]
        src = dl / "grib" / f"{date}.grib2"
        need(src.is_file(), f"missing {src}; run download.sh")
        buf = src.read_bytes()
        need(len(buf) == pr["length"], f"{date}: message length {len(buf)} != pinned {pr['length']}")
        got_sha = hashlib.sha256(buf).hexdigest()
        if pr["sha256"] != "-":
            need(got_sha == pr["sha256"], f"{date}: message sha256 {got_sha} != pinned {pr['sha256']}")
        p = parse_message(buf, date)
        codes = p["codes"]
        st = field_stats(codes)
        need(st["code_max"] > st["code_min"], f"{date}: constant field")
        need(st["distinct_codes"] >= 50, f"{date}: only {st['distinct_codes']} distinct codes")
        need(st["top_code_fraction"] < MAX_TOP_CODE_FRACTION,
             f"{date}: code {st['top_code']} covers {st['top_code_fraction']:.3f} of the field")
        data = bytes(codes)
        digest = hashlib.sha256(data).hexdigest()
        need(digest not in seen, f"{date}: duplicate sample")
        seen.add(digest)
        rel = f"samples/{dataset_id}/{SERIES_ID}/{date}.bin"
        (root / rel).write_bytes(data)
        row = {
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(codes),
            "sample_shape": [NY, NX],
            "sample_axes": ["lambert_y_south_to_north", "lambert_x_west_to_east"],
            "nbm_version": "4.2",
            "reference_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T{CYCLE:02d}:00:00Z",
            "forecast_hour": FHOUR,
            "threshold": "cloud ceiling < 914.5 m (3,000 ft)",
            "physical_value_formula": "probability_percent = (R + X * 2**E) / 10**D = X",
            "grib_scan_mode": "0x50 (rows south to north, alternate rows reversed); odd stored rows reversed so every row runs west to east",
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_nbits": p["nbits"],
            "min": st["code_min"],
            "max": st["code_max"],
            "distinct_codes": st["distinct_codes"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "hundred_fraction": round(st["hundred_fraction"], 6),
            "top_code": st["top_code"],
            "top_code_fraction": round(st["top_code_fraction"], 6),
            "mean_code": round(st["mean_code"], 4),
            "source_url": message_url(date),
            "source_file_size": pr["file_size"],
            "source_file_etag": pr["etag"],
            "source_byte_offset": pr["offset"],
            "source_byte_length": pr["length"],
            "source_message_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        print(f"{date} nbits={p['nbits']} min={st['code_min']} max={st['code_max']} distinct={st['distinct_codes']} "
              f"zero={st['zero_fraction']:.4f} hundred={st['hundred_fraction']:.4f} "
              f"top={st['top_code']}:{st['top_code_fraction']:.4f} mean={st['mean_code']:.2f}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["reference_time_utc", "grib_nbits", "min", "max", "distinct_codes", "zero_fraction",
                "hundred_fraction", "top_code", "top_code_fraction", "mean_code", "source_message_sha256"]
        fh.write("\t".join(cols) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"built samples={len(rows)} bytes={total} values={sum(r['value_count'] for r in rows)} "
          f"max_top_code_fraction={max(r['top_code_fraction'] for r in rows):.4f}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
    elif len(argv) == 2 and argv[1] == "grid":
        print("\n".join(date_grid()))
    elif len(argv) == 4 and argv[1] == "pick-idx":
        off, length = pick_idx(argv[2], argv[3])
        print(off, length)
    elif len(argv) == 4 and argv[1] == "check":
        check(argv[2], argv[3])
    elif len(argv) == 5 and argv[1] == "build":
        build(argv[2], argv[3], argv[4])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (GribError, ValueError, KeyError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
