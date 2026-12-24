#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the NOAA RTMA 2.5 km CONUS surface visibility analysis
message ('VIS:surface:anl') of rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp.

The message uses GRIB2 data representation template 5.0 (simple packing) with
R = 1.0, E = 0, D = 0 and 14 bits per value, and no bitmap. The stored integer code X
(0..15999) maps to visibility = R + X = 1 + X metres (16,000 m cap). The codes are
emitted unchanged as little-endian uint16 in GRIB scan order.

Subcommands
  selftest
      Round-trip synthetic fields through a test-only MSB-first packer (widths 1..16,
      odd counts with trailing pad bits) and a synthetic full-size template-5.0
      message with the pinned layout.
  hdr <header_file> <yyyymmdd>
      Parse sections 0-6 of a message prefix (>= 200 bytes); print one JSON line with
      the identity / packing values and "deviations" (empty list = pinned layout).
  pick-idx <idx_file> <yyyymmdd>
      Validate one RTMA .idx file; print '<offset> <length> <message_number>' of the
      unique 'VIS:surface:anl' line (length = next line's offset - offset).
  check <grib_file> <yyyymmdd>
      Fully decode one message with the pinned layout asserted; print stats JSON.
  build <data_root> <dataset_id> <plan.tsv>
      Decode every downloaded message into one little-endian uint16 sample and write
      the sample index and per-field stats.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import struct
import sys
from array import array
from pathlib import Path

SERIES_ID = "vis_surface_anl_codes_u16"
NX = 2345
NY = 1597
NPTS = NX * NY  # 3,744,965
NBITS = 14
CODE_CAP = 15999  # 16,000 m
DATA_BYTES = (NPTS * NBITS + 7) // 8  # 6,553,689 (2 trailing pad bits)
MSG_LEN = 6553877
BASE_URL = "https://noaa-rtma-pds.s3.amazonaws.com"

# Pinned layout (identical on every probed 1st-of-quarter date 2023-01-01 .. 2026-10-01).
PIN = {
    "edition": 2,
    "discipline": 0,
    "centre": 7,
    "ref_significance": 0,
    "data_type": 0,
    "grid_template": 30,
    "npts": NPTS,
    "nx": NX,
    "ny": NY,
    "la1": 19228976,
    "lo1": 233723448,
    "lad": 25000000,
    "lov": 265000000,
    "dx": 2539703,
    "dy": 2539703,
    "scan_mode": 0x40,
    "latin1": 25000000,
    "latin2": 25000000,
    "product_template": 0,
    "category": 19,
    "number": 0,
    "gen_process_type": 0,
    "time_unit": 1,
    "forecast_time": 0,
    "surface_type": 1,
    "ndata": NPTS,
    "data_template": 0,
    "R": 1.0,
    "E": 0,
    "D": 0,
    "nbits": NBITS,
    "orig_type": 0,
    "bitmap_indicator": 255,
}


class GribError(Exception):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GribError(msg)


def sm16(raw: int) -> int:
    """GRIB2 sign-magnitude 16-bit integer."""
    return -(raw & 0x7FFF) if raw & 0x8000 else raw


def sm32(raw: int) -> int:
    return -(raw & 0x7FFFFFFF) if raw & 0x80000000 else raw


# --------------------------------------------------------------------------
# sections
# --------------------------------------------------------------------------

def walk_sections(buf: bytes, complete: bool) -> tuple[dict, dict[int, bytes]]:
    need(len(buf) >= 16, "message too short")
    need(buf[:4] == b"GRIB", "missing GRIB magic")
    s0 = {"discipline": buf[6], "edition": buf[7], "total": struct.unpack(">Q", buf[8:16])[0]}
    if complete:
        need(buf[-4:] == b"7777", "missing 7777 end marker")
        need(s0["total"] == len(buf), f"section0 total length {s0['total']} != {len(buf)}")
    secs: dict[int, bytes] = {}
    order: list[int] = []
    pos = 16
    end = len(buf) - 4 if complete else len(buf)
    while pos + 5 <= end:
        length, num = struct.unpack(">IB", buf[pos:pos + 5])
        need(length >= 5, f"bad section {num} length {length}")
        need(num not in secs, f"repeated section {num} (multi-field message)")
        if pos + length > end:
            need(not complete, f"section {num} overruns the message")
            secs[num] = buf[pos:end]
            order.append(num)
            break
        secs[num] = buf[pos:pos + length]
        order.append(num)
        pos += length
        if not complete and num == 6:
            break
    if complete:
        need(pos == len(buf) - 4, "sections do not end at 7777")
        need(order == [1, 3, 4, 5, 6, 7], f"unexpected section order {order}")
    return s0, secs


def header_values(s0: dict, secs: dict[int, bytes]) -> dict:
    v: dict = {"edition": s0["edition"], "discipline": s0["discipline"], "total_length": s0["total"]}
    s1 = secs.get(1, b"")
    need(len(s1) >= 21, "section1 missing/short")
    v["centre"] = struct.unpack(">H", s1[5:7])[0]
    v["ref_significance"] = s1[11]
    y = struct.unpack(">H", s1[12:14])[0]
    v["reference_time"] = f"{y:04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}{s1[18]:02d}"
    v["data_type"] = s1[20]
    s3 = secs.get(3, b"")
    need(len(s3) >= 73, "section3 missing/short")
    v["npts"] = struct.unpack(">I", s3[6:10])[0]
    v["grid_template"] = struct.unpack(">H", s3[12:14])[0]
    v["nx"], v["ny"] = struct.unpack(">II", s3[30:38])
    v["la1"] = sm32(struct.unpack(">I", s3[38:42])[0])
    v["lo1"] = struct.unpack(">I", s3[42:46])[0]
    v["lad"] = sm32(struct.unpack(">I", s3[47:51])[0])
    v["lov"] = struct.unpack(">I", s3[51:55])[0]
    v["dx"], v["dy"] = struct.unpack(">II", s3[55:63])
    v["scan_mode"] = s3[64]
    v["latin1"] = sm32(struct.unpack(">I", s3[65:69])[0])
    v["latin2"] = sm32(struct.unpack(">I", s3[69:73])[0])
    s4 = secs.get(4, b"")
    need(len(s4) >= 34, "section4 missing/short")
    v["product_template"] = struct.unpack(">H", s4[7:9])[0]
    v["category"] = s4[9]
    v["number"] = s4[10]
    v["gen_process_type"] = s4[11]
    v["gen_process_id"] = s4[13]
    v["time_unit"] = s4[17]
    v["forecast_time"] = struct.unpack(">I", s4[18:22])[0]
    v["surface_type"] = s4[22]
    s5 = secs.get(5, b"")
    need(len(s5) >= 21, "section5 missing/short")
    v["ndata"] = struct.unpack(">I", s5[5:9])[0]
    v["data_template"] = struct.unpack(">H", s5[9:11])[0]
    v["R"] = struct.unpack(">f", s5[11:15])[0]
    v["E"] = sm16(struct.unpack(">H", s5[15:17])[0])
    v["D"] = sm16(struct.unpack(">H", s5[17:19])[0])
    v["nbits"] = s5[19]
    v["orig_type"] = s5[20]
    s6 = secs.get(6, b"")
    need(len(s6) >= 6, "section6 missing/short")
    v["bitmap_indicator"] = s6[5]
    return v


def deviations(v: dict, date: str) -> list[str]:
    out = [f"{k}={v.get(k)!r} (pinned {want!r})" for k, want in PIN.items() if v.get(k) != want]
    if v.get("reference_time") != f"{date}120000":
        out.append(f"reference_time={v.get('reference_time')} (expected {date}120000)")
    return out


def header_info(buf: bytes, date: str) -> dict:
    s0, secs = walk_sections(buf, complete=False)
    v = header_values(s0, secs)
    v["deviations"] = deviations(v, date)
    return v


# --------------------------------------------------------------------------
# simple packing
# --------------------------------------------------------------------------

def unpack14(data: bytes, count: int) -> list[int]:
    """MSB-first 14-bit unpack: 4 codes per 7 bytes."""
    need(len(data) == (count * 14 + 7) // 8, f"packed length {len(data)} != {(count * 14 + 7) // 8}")
    padded = data + b"\x00" * (-len(data) % 7)
    out = [0] * (len(padded) // 7 * 4)
    fb = int.from_bytes
    j = 0
    for i in range(0, len(padded), 7):
        w = fb(padded[i:i + 7], "big")
        out[j] = w >> 42
        out[j + 1] = (w >> 28) & 0x3FFF
        out[j + 2] = (w >> 14) & 0x3FFF
        out[j + 3] = w & 0x3FFF
        j += 4
    tail_bits = len(data) * 8 - count * 14
    pad = int.from_bytes(data[-1:], "big") & ((1 << tail_bits) - 1) if tail_bits else 0
    need(pad == 0, f"non-zero trailing pad bits ({tail_bits} bits = {pad})")
    return out[:count]


def parse_message(buf: bytes, date: str) -> dict:
    s0, secs = walk_sections(buf, complete=True)
    v = header_values(s0, secs)
    dev = deviations(v, date)
    need(not dev, f"{date}: layout deviates from pin: {'; '.join(dev)}")
    need(len(buf) == MSG_LEN, f"{date}: message length {len(buf)} != {MSG_LEN}")
    need(len(secs[6]) == 6, "section6 carries data despite indicator 255")
    s7 = secs[7]
    need(len(s7) == 5 + DATA_BYTES, f"section7 length {len(s7)} != {5 + DATA_BYTES}")
    codes = unpack14(s7[5:], NPTS)
    need(len(codes) == NPTS, f"code count {len(codes)} != {NPTS}")
    mx = max(codes)
    need(mx <= CODE_CAP, f"{date}: code max {mx} > {CODE_CAP}")
    v["codes"] = codes
    return v


def field_stats(codes: list[int]) -> dict:
    n = len(codes)
    counts: dict[int, int] = {}
    for c in codes:
        counts[c] = counts.get(c, 0) + 1
    top_code, top_n = max(counts.items(), key=lambda kv: kv[1])
    below_1km = sum(k for c, k in counts.items() if c < 999)
    return {
        "code_min": min(counts),
        "code_max": max(counts),
        "distinct_codes": len(counts),
        "cap_fraction": counts.get(CODE_CAP, 0) / n,
        "top_code": top_code,
        "top_code_fraction": top_n / n,
        "below_1km_fraction": below_1km / n,
        "zero_fraction": counts.get(0, 0) / n,
    }


def le_bytes(codes: list[int]) -> bytes:
    arr = array("H", codes)
    need(arr.itemsize == 2, "array('H') is not 2 bytes on this platform")
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


# --------------------------------------------------------------------------
# .idx
# --------------------------------------------------------------------------

def vis_range(idx_file: str, date: str) -> tuple[int, int, int]:
    lines = [ln for ln in Path(idx_file).read_text().splitlines() if ln.strip()]
    need(len(lines) >= 2, f"{idx_file}: too few lines")
    rows = []
    for ln in lines:
        parts = ln.split(":")
        need(len(parts) >= 6, f"bad idx line {ln!r}")
        need(parts[0].isdigit() and parts[1].isdigit(), f"bad idx line {ln!r}")
        need(parts[2] == f"d={date}12", f"idx line date {parts[2]} != d={date}12")
        rows.append((int(parts[0]), int(parts[1]), parts[3], parts[4], parts[5]))
    need([r[0] for r in rows] == list(range(1, len(rows) + 1)), "idx message numbers not 1..N")
    need(all(rows[i][1] < rows[i + 1][1] for i in range(len(rows) - 1)), "idx offsets not increasing")
    hits = [i for i, r in enumerate(rows) if r[2:] == ("VIS", "surface", "anl")]
    need(len(hits) == 1, f"expected exactly one VIS:surface:anl line, got {len(hits)}")
    i = hits[0]
    need(i + 1 < len(rows), "VIS is the last message; length unknown from idx")
    off = rows[i][1]
    length = rows[i + 1][1] - off
    need(length == MSG_LEN, f"VIS message length {length} != pinned {MSG_LEN}")
    return off, length, rows[i][0]


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _pack(vals: list[int], width: int) -> bytes:
    """Test-only MSB-first packer (chunked bit accumulator, zero pad bits)."""
    out = bytearray()
    acc = 0
    nacc = 0
    for v in vals:
        acc = (acc << width) | v
        nacc += width
        while nacc >= 8:
            nacc -= 8
            out.append((acc >> nacc) & 0xFF)
        acc &= (1 << nacc) - 1
    if nacc:
        out.append((acc << (8 - nacc)) & 0xFF)
    return bytes(out)


def synthetic_message(codes: list[int], date: str) -> bytes:
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    s1 = struct.pack(">IBHHBBBHBBBBBBB", 21, 1, 7, 4, 2, 1, 0, y, m, d, 12, 0, 0, 0, 0)
    s3 = bytearray(81)
    struct.pack_into(">IBBIBBH", s3, 0, 81, 3, 0, NPTS, 0, 0, 30)
    s3[14] = 6
    struct.pack_into(">II", s3, 30, NX, NY)
    struct.pack_into(">II", s3, 38, PIN["la1"], PIN["lo1"])
    s3[46] = 0x08
    struct.pack_into(">III", s3, 47, PIN["lad"], PIN["lov"], PIN["dx"])
    struct.pack_into(">I", s3, 59, PIN["dy"])
    s3[63] = 0
    s3[64] = 0x40
    struct.pack_into(">II", s3, 65, PIN["latin1"], PIN["latin2"])
    s4 = bytearray(34)
    struct.pack_into(">IBHH", s4, 0, 34, 4, 0, 0)
    s4[9], s4[10], s4[11], s4[12], s4[13] = 19, 0, 0, 0, 109
    s4[17] = 1
    struct.pack_into(">I", s4, 18, 0)
    s4[22] = 1
    s4[28] = 255
    s5 = struct.pack(">IBIHfHHBB", 21, 5, NPTS, 0, 1.0, 0, 0, NBITS, 0)
    s6 = struct.pack(">IBB", 6, 6, 255)
    data = _pack(codes, NBITS)
    s7 = struct.pack(">IB", 5 + len(data), 7) + data
    body = bytes(s1) + bytes(s3) + bytes(s4) + s5 + s6 + s7
    total = 16 + len(body) + 4
    return b"GRIB" + b"\x00\x00" + bytes([0, 2]) + struct.pack(">Q", total) + body + b"7777"


def selftest() -> None:
    rng = random.Random(20261224)
    for n in (1, 2, 3, 4, 5, 7, 8, 9, 101, 1000, 4097):
        vals = [rng.randrange(1 << 14) for _ in range(n)]
        need(unpack14(_pack(vals, 14), n) == vals, f"unpack14 round trip failed n={n}")
    codes = [rng.randrange(CODE_CAP + 1) for _ in range(NPTS)]
    for k in range(0, NPTS, 7919):
        codes[k] = CODE_CAP
    codes[0], codes[-1] = 0, CODE_CAP
    msg = synthetic_message(codes, "20240115")
    need(len(msg) == MSG_LEN, f"synthetic message length {len(msg)} != {MSG_LEN}")
    need(header_info(msg[:400], "20240115")["deviations"] == [], "synthetic header deviates")
    p = parse_message(msg, "20240115")
    need(p["codes"] == codes, "synthetic full-message round trip failed")
    raw = le_bytes(codes[:3])
    need(raw == struct.pack("<3H", *codes[:3]), "little-endian emission wrong")
    bad = bytearray(msg)
    bad[16 + 21 + 81 + 34 + 19] = 12  # nbits -> 12
    try:
        parse_message(bytes(bad), "20240115")
        raise AssertionError("altered nbits not rejected")
    except GribError:
        pass
    print(f"selftest ok: unpack14 round trips, synthetic {NPTS}-point template-5.0 message "
          f"({MSG_LEN} bytes), nbits deviation rejected")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def read_plan(plan_path: Path) -> list[dict]:
    rows = []
    for line in plan_path.read_text().splitlines():
        if not line.strip() or line.startswith("date\t"):
            continue
        date, requested, off, length, msgno, sha = line.split("\t")
        rows.append({"date": date, "requested": requested, "offset": int(off), "length": int(length),
                     "msgno": int(msgno), "sha256": sha})
    need(len(rows) >= 1, "empty plan")
    dates = [r["date"] for r in rows]
    need(dates == sorted(set(dates)), "plan dates not unique and sorted")
    return rows


def message_url(date: str) -> str:
    return f"{BASE_URL}/rtma2p5.{date}/rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp"


def check(grib_file: str, date: str) -> None:
    p = parse_message(Path(grib_file).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({k: p[k] for k in ("R", "E", "D", "nbits", "scan_mode", "gen_process_id")})
    st["date"] = date
    st["value_count"] = len(p["codes"])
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
    seen: dict[str, str] = {}
    for r in plan:
        date = r["date"]
        src = dl / "grib" / f"{date}.grib2"
        need(src.is_file(), f"missing {src}; run download.sh")
        buf = src.read_bytes()
        need(len(buf) == r["length"], f"{date}: message length {len(buf)} != pinned {r['length']}")
        got_sha = hashlib.sha256(buf).hexdigest()
        need(re.fullmatch(r"[0-9a-f]{64}", r["sha256"]) is not None,
             f"{date}: plan sha256 is not pinned ({r['sha256']!r}); re-pin scripts/plan.tsv")
        need(got_sha == r["sha256"], f"{date}: message sha256 {got_sha} != pinned {r['sha256']}")
        p = parse_message(buf, date)
        codes = p["codes"]
        st = field_stats(codes)
        need(st["code_max"] > st["code_min"], f"{date}: constant field")
        need(st["top_code_fraction"] < 0.80, f"{date}: one code covers {st['top_code_fraction']:.3f} >= 0.80")
        data = le_bytes(codes)
        digest = hashlib.sha256(data).hexdigest()
        need(digest not in seen, f"{date}: duplicate of {seen.get(digest)}")
        seen[digest] = date
        rel = f"samples/{dataset_id}/{SERIES_ID}/{date}.bin"
        (root / rel).write_bytes(data)
        row = {
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(codes),
            "sample_layout": "row-major 1597 rows x 2345 columns in GRIB scan order (scan mode 0x40: rows south to north, columns west to east)",
            "grib_scanning_mode": p["scan_mode"],
            "analysis_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T12:00:00Z",
            "requested_date": r["requested"],
            "substituted": r["requested"] != date,
            "physical_value_formula": "visibility_m = (R + X * 2**E) / 10**D = 1 + X",
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_bits_per_value": p["nbits"],
            "grib_message_number": r["msgno"],
            "min": st["code_min"],
            "max": st["code_max"],
            "distinct_codes": st["distinct_codes"],
            "cap_fraction": round(st["cap_fraction"], 6),
            "top_code": st["top_code"],
            "top_code_fraction": round(st["top_code_fraction"], 6),
            "below_1km_fraction": round(st["below_1km_fraction"], 6),
            "source_url": message_url(date),
            "source_byte_offset": r["offset"],
            "source_byte_length": r["length"],
            "source_message_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        print(f"{date} msg={r['msgno']} max={st['code_max']} distinct={st['distinct_codes']} "
              f"cap15999={st['cap_fraction']:.4f} top={st['top_code']}@{st['top_code_fraction']:.4f} "
              f"lt1km={st['below_1km_fraction']:.4f}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["analysis_time_utc", "requested_date", "grib_message_number", "min", "max", "distinct_codes",
                "cap_fraction", "top_code_fraction", "below_1km_fraction", "source_byte_offset",
                "source_message_sha256"]
        fh.write("\t".join(cols) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    caps = sorted(r["cap_fraction"] for r in rows)
    print(f"built samples={len(rows)} bytes={total} values={sum(r['value_count'] for r in rows)} "
          f"cap_fraction min/median/max={caps[0]:.4f}/{caps[len(caps) // 2]:.4f}/{caps[-1]:.4f}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
    elif len(argv) == 4 and argv[1] == "hdr":
        print(json.dumps(header_info(Path(argv[2]).read_bytes(), argv[3]), sort_keys=True))
    elif len(argv) == 4 and argv[1] == "pick-idx":
        print(*vis_range(argv[2], argv[3]))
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
