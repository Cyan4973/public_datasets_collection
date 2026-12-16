#!/usr/bin/env python3
"""Pure-stdlib reader for NOAA MRMS PrecipFlag GRIB2 messages (template 5.41, 8-bit PNG packing).

Subcommands
  probe-header <partial.gz> [key]  parse sections 0-6 (+ PNG IHDR) from a truncated .grib2.gz prefix
  check <file.grib2.gz> <key>       full structural + decode check of one downloaded object
  build <data_root> <dataset_id> <plan.tsv>
  selftest                          synthetic 8-bit PNG decode tests (all five filter types)

Pinned layout, asserted for every message (fatal on any deviation, so a change of the
MRMS packing regime can never be mixed in silently):
  section 0: 'GRIB', discipline 209 (MRMS local), edition 2, one message per object
  section 1: centre 161 (NOAA OAR), master table 255, local table 1; reference time equals
             the timestamp in the object key
  section 3: template 3.0, 24,500,000 points, Ni 7000, Nj 3500, 0.01 deg, scan mode 0,
             La1 54.995 Lo1 230.005 La2 20.005001 Lo2 299.994998
  section 4: template 4.0, parameter category 6, number 0 (PrecipFlag, surface precipitation type)
  section 5: template 5.41 (PNG), R = -3.0, E = 0, D = 0, 8 bits
  section 6: bitmap indicator 255 (no bitmap)
  section 7: one complete PNG, IHDR 7000x3500, bit depth 8, colour type 0, no interlace

Stored code X = flag + 3 (flag = R + X * 2^E / 10^D = X - 3). Codes are emitted unchanged.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import struct
import sys
import zlib
from collections import Counter
from pathlib import Path

NI, NJ = 7000, 3500
NPTS = NI * NJ
EXPECT = {
    "discipline": 209,
    "edition": 2,
    "centre": 161,
    "master_table": 255,
    "local_table": 1,
    "la1": 54.995,
    "lo1": 230.005,
    "la2": 20.005001,
    "lo2": 299.994998,
    "grid_template": 0,
    "npts": NPTS,
    "ni": NI,
    "nj": NJ,
    "product_template": 0,
    "param_category": 6,
    "param_number": 0,
    "data_template": 41,
    "ref_value": -3.0,
    "binary_scale": 0,
    "decimal_scale": 0,
    "nbits": 8,
    "bitmap_indicator": 255,
}
# NSSL operational MRMS flag table (tables.php): flag -> meaning; stored code X = flag + 3.
FLAG_TABLE = {
    -3: "no_coverage",
    -1: "missing",
    0: "no_precipitation",
    1: "warm_stratiform_rain",
    3: "snow",
    6: "convection",
    7: "hail",
    10: "cool_stratiform_rain",
    91: "tropical_stratiform_rain",
    96: "tropical_convective_rain",
}
DOCUMENTED_CODES = {f + 3: name for f, name in FLAG_TABLE.items()}
CODE_NO_COVERAGE = 0
CODE_NO_PRECIP = 3
PNG_SIG = b"\x89PNG\r\n\x1a\n"


class FormatError(Exception):
    pass


def s16(b: bytes) -> int:
    """GRIB2 sign-magnitude 16-bit integer."""
    v = struct.unpack(">H", b)[0]
    return -(v & 0x7FFF) if v & 0x8000 else v


def s32(b: bytes) -> int:
    v = struct.unpack(">I", b)[0]
    return -(v & 0x7FFFFFFF) if v & 0x80000000 else v


def parse_sections(buf: bytes, need_complete: bool = True) -> dict:
    """Walk GRIB2 sections. With need_complete=False, stop at the first truncated section
    (header probing from a prefix); section 7 is then only inspected for the PNG IHDR."""
    if buf[:4] != b"GRIB":
        raise FormatError("missing GRIB indicator")
    info: dict = {"discipline": buf[6], "edition": buf[7], "total_len": struct.unpack(">Q", buf[8:16])[0]}
    if need_complete and info["total_len"] != len(buf):
        raise FormatError(f"GRIB total length {info['total_len']} != object length {len(buf)}")
    pos = 16
    seen = []
    while True:
        if buf[pos:pos + 4] == b"7777":
            seen.append(8)
            pos += 4
            break
        if pos + 5 > len(buf):
            if need_complete:
                raise FormatError("truncated section header")
            break
        slen = struct.unpack(">I", buf[pos:pos + 4])[0]
        snum = buf[pos + 4]
        sec = buf[pos:pos + slen]
        truncated = len(sec) < slen
        if truncated and (need_complete or snum != 7):
            if need_complete:
                raise FormatError(f"truncated section {snum}")
            break
        seen.append(snum)
        # octet n (1-based, WMO numbering) of the section is sec[n-1]
        if snum == 1:
            info["centre"] = struct.unpack(">H", sec[5:7])[0]
            info["subcentre"] = struct.unpack(">H", sec[7:9])[0]
            info["master_table"] = sec[9]
            info["local_table"] = sec[10]
            y = struct.unpack(">H", sec[12:14])[0]
            info["ref_time"] = "%04d%02d%02d-%02d%02d%02d" % (y, sec[14], sec[15], sec[16], sec[17], sec[18])
        elif snum == 3:
            info["npts"] = struct.unpack(">I", sec[6:10])[0]
            info["grid_template"] = struct.unpack(">H", sec[12:14])[0]
            info["ni"] = struct.unpack(">I", sec[30:34])[0]
            info["nj"] = struct.unpack(">I", sec[34:38])[0]
            info["la1"] = s32(sec[46:50]) / 1e6
            info["lo1"] = s32(sec[50:54]) / 1e6
            info["la2"] = s32(sec[55:59]) / 1e6
            info["lo2"] = s32(sec[59:63]) / 1e6
            info["di"] = s32(sec[63:67]) / 1e6
            info["dj"] = s32(sec[67:71]) / 1e6
            info["scan_mode"] = sec[71]
        elif snum == 4:
            info["product_template"] = struct.unpack(">H", sec[7:9])[0]
            info["param_category"] = sec[9]
            info["param_number"] = sec[10]
        elif snum == 5:
            info["npts5"] = struct.unpack(">I", sec[5:9])[0]
            info["data_template"] = struct.unpack(">H", sec[9:11])[0]
            info["ref_value"] = struct.unpack(">f", sec[11:15])[0]
            info["binary_scale"] = s16(sec[15:17])
            info["decimal_scale"] = s16(sec[17:19])
            info["nbits"] = sec[19]
            info["orig_type"] = sec[20]
        elif snum == 6:
            info["bitmap_indicator"] = sec[5]
        elif snum == 7:
            png = sec[5:]
            info["png_len"] = slen - 5
            if png[:8] != PNG_SIG:
                raise FormatError("section 7 does not start with the PNG signature")
            w, h, bd, ct, cm, fm, im = struct.unpack(">IIBBBBB", png[16:29])
            info["png_ihdr"] = [w, h, bd, ct, cm, fm, im]
            if not truncated:
                info["png"] = png
            else:
                break
        pos += slen
    info["sections"] = seen
    if need_complete:
        if seen != [1, 3, 4, 5, 6, 7, 8]:
            raise FormatError(f"unexpected section sequence {seen} (expected one message 1,3,4,5,6,7,8)")
        if pos != len(buf):
            raise FormatError(f"{len(buf) - pos} trailing bytes after 7777 (more than one message?)")
    return info


def assert_layout(info: dict, key_ts: str | None) -> None:
    for k, v in EXPECT.items():
        if k not in info:
            raise FormatError(f"field {k} not parsed")
        if info[k] != v:
            raise FormatError(f"{k}={info[k]!r}, expected {v!r} (MRMS packing/layout changed?)")
    if info.get("npts5") is not None and info["npts5"] != NPTS:
        raise FormatError(f"section 5 npts {info['npts5']}")
    if abs(info["di"] - 0.01) > 1e-9 or abs(info["dj"] - 0.01) > 1e-9:
        raise FormatError(f"grid increments {info['di']},{info['dj']}")
    if info["scan_mode"] != 0:
        raise FormatError(f"scan mode {info['scan_mode']}")
    if info.get("png_ihdr") != [NI, NJ, 8, 0, 0, 0, 0]:
        raise FormatError(f"PNG IHDR {info.get('png_ihdr')}")
    if key_ts is not None and info.get("ref_time") != key_ts:
        raise FormatError(f"reference time {info.get('ref_time')} != key timestamp {key_ts}")


def key_timestamp(key: str) -> str:
    # .../MRMS_PrecipFlag_00.00_20240708-210000.grib2.gz -> 20240708-210000
    base = key.rsplit("/", 1)[-1]
    return base.split("_")[-1].split(".")[0]


# ---------------------------------------------------------------- PNG decoding (fast path)

def png_chunks(png: bytes):
    if png[:8] != PNG_SIG:
        raise FormatError("bad PNG signature")
    pos = 8
    while pos < len(png):
        if pos + 12 > len(png):
            raise FormatError("truncated PNG chunk")
        n = struct.unpack(">I", png[pos:pos + 4])[0]
        typ = png[pos + 4:pos + 8]
        data = png[pos + 8:pos + 8 + n]
        if len(data) != n:
            raise FormatError("truncated PNG chunk data")
        crc = struct.unpack(">I", png[pos + 8 + n:pos + 12 + n])[0]
        if zlib.crc32(typ + data) & 0xFFFFFFFF != crc:
            raise FormatError(f"PNG CRC mismatch in chunk {typ!r}")
        yield typ, data
        pos += 12 + n
        if typ == b"IEND":
            if pos != len(png):
                raise FormatError("bytes after PNG IEND")
            return
    raise FormatError("PNG without IEND")


def png_raw_scanlines(png: bytes) -> tuple[int, int, bytes]:
    ihdr = None
    idat = []
    for typ, data in png_chunks(png):
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", data)
        elif typ == b"IDAT":
            idat.append(data)
        elif typ == b"PLTE":
            raise FormatError("palette PNG not expected")
    if ihdr is None or not idat:
        raise FormatError("PNG missing IHDR or IDAT")
    w, h, bd, ct, cm, fm, im = ihdr
    if bd != 8 or ct != 0 or cm != 0 or fm != 0 or im != 0:
        raise FormatError(f"PNG IHDR {ihdr}: expected 8-bit grayscale, no interlace")
    raw = zlib.decompress(b"".join(idat))  # verifies the zlib adler32
    if len(raw) != h * (1 + w):
        raise FormatError(f"inflated size {len(raw)} != {h}*(1+{w})")
    return w, h, raw


def unfilter_png8_fast(w: int, h: int, raw: bytes) -> tuple[bytes, Counter]:
    """Undo PNG filters 0-4 for 8-bit grayscale (bpp = 1). Returns the sample bytes.
    Sub and Up use lane-wise (no inter-byte carry) big-integer arithmetic; Average and
    Paeth use a per-byte loop."""
    L = w
    hi = int.from_bytes(b"\x80" * L, "little")
    lo = int.from_bytes(b"\x7f" * L, "little")
    full = (1 << (8 * L)) - 1

    def add(a: int, b: int) -> int:
        return ((a & lo) + (b & lo)) ^ ((a ^ b) & hi)

    out = bytearray(h * L)
    prev = bytes(L)
    prev_int = 0
    counts: Counter = Counter()
    stride = L + 1
    for r in range(h):
        ft = raw[r * stride]
        line = raw[r * stride + 1:(r + 1) * stride]
        counts[ft] += 1
        cur_int = None
        if ft == 0:
            cur = bytes(line)
        elif ft == 1:
            x = int.from_bytes(line, "little")
            s = 1
            while s < L:
                x = add(x, (x << (8 * s)) & full)
                s *= 2
            cur_int = x
            cur = x.to_bytes(L, "little")
        elif ft == 2:
            x = add(int.from_bytes(line, "little"), prev_int)
            cur_int = x
            cur = x.to_bytes(L, "little")
        elif ft == 3:
            c = bytearray(line)
            p = prev
            c[0] = (c[0] + (p[0] >> 1)) & 255
            for i in range(1, L):
                c[i] = (c[i] + ((c[i - 1] + p[i]) >> 1)) & 255
            cur = bytes(c)
        elif ft == 4:
            c = bytearray(line)
            p = prev
            c[0] = (c[0] + p[0]) & 255  # a = c = 0 -> Paeth predictor is b
            for i in range(1, L):
                a = c[i - 1]
                b = p[i]
                cc = p[i - 1]
                pa = abs(b - cc)
                pb = abs(a - cc)
                pc = abs(a + b - 2 * cc)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = cc
                c[i] = (c[i] + pr) & 255
            cur = bytes(c)
        else:
            raise FormatError(f"invalid PNG filter type {ft} on row {r}")
        out[r * L:(r + 1) * L] = cur
        prev = cur
        prev_int = cur_int if cur_int is not None else int.from_bytes(cur, "little")
    return bytes(out), counts


def write_bytes_atomic(data: bytes, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def decode_object(path: Path, key: str) -> tuple[dict, bytes, Counter]:
    with gzip.open(path, "rb") as f:
        buf = f.read()  # gzip verifies CRC32 and ISIZE at EOF
    info = parse_sections(buf, need_complete=True)
    assert_layout(info, key_timestamp(key))
    w, h, raw = png_raw_scanlines(info["png"])
    vals, fcounts = unfilter_png8_fast(w, h, raw)
    if len(vals) != NPTS:
        raise FormatError("decoded value count")
    info.pop("png", None)
    return info, vals, fcounts


def field_stats(vals: bytes) -> dict:
    hist = [vals.count(bytes([k])) for k in range(256)]
    c = {k: v for k, v in enumerate(hist) if v}
    n = len(vals)
    top = sorted(c.items(), key=lambda kv: -kv[1])
    undocumented = {k: v for k, v in c.items() if k not in DOCUMENTED_CODES}
    return {
        "distinct_codes": len(c),
        "code_min": min(c),
        "code_max": max(c),
        "code_counts": {str(k): v for k, v in sorted(c.items())},
        "frac_code_0_no_coverage": round(c.get(CODE_NO_COVERAGE, 0) / n, 6),
        "frac_code_3_no_precip": round(c.get(CODE_NO_PRECIP, 0) / n, 6),
        "precip_points": n - sum(c.get(k, 0) for k in (0, 2, 3)),
        "missing_points_code_2": c.get(2, 0),
        "undocumented_codes": {str(k): v for k, v in sorted(undocumented.items())},
        "max_single_code_fraction": round(top[0][1] / n, 6),
    }


# ---------------------------------------------------------------- plan / build

def read_plan(plan_path: Path) -> list[dict]:
    rows = []
    with open(plan_path) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_build(data_root: Path, dataset_id: str, plan_path: Path) -> None:
    series = "precipflag_codes_u8"
    dl = data_root / "downloads" / dataset_id
    out_dir = data_root / "samples" / dataset_id / series
    idx_dir = data_root / "index" / dataset_id
    filt_dir = data_root / "filtered" / dataset_id
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    plan = read_plan(plan_path)
    expected_names = set()
    rows = []
    for p in plan:
        key = p["key"]
        local = dl / "objects" / key.rsplit("/", 1)[-1]
        if not local.is_file():
            raise SystemExit(f"missing local object {local}; run download.sh")
        if local.stat().st_size != int(p["size"]):
            raise SystemExit(f"size mismatch {local}")
        if md5_file(local) != p["md5"]:
            raise SystemExit(f"md5 mismatch {local}")
        info, vals, fcounts = decode_object(local, key)
        st = field_stats(vals)
        name = f"{key_timestamp(key)}.bin"
        expected_names.add(name)
        dst = out_dir / name
        write_bytes_atomic(vals, dst)
        size = dst.stat().st_size
        if size != NPTS:
            raise SystemExit("sample size")
        row = {
            "dataset_id": dataset_id,
            "series_id": series,
            "sample_path": str(dst.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": size,
            "value_count": NPTS,
            "shape": [NJ, NI],
            "source_key": key,
            "source_md5": p["md5"],
            "valid_time_utc": info["ref_time"],
            "regime_label": p.get("label", ""),
            "grib2_R": info["ref_value"],
            "grib2_E": info["binary_scale"],
            "grib2_D": info["decimal_scale"],
            "grib2_nbits": info["nbits"],
            "grib2_centre": info["centre"],
            "grib2_local_table": info["local_table"],
            "grib2_bitmap_indicator": info["bitmap_indicator"],
            "grid_la1_lo1_la2_lo2": [info["la1"], info["lo1"], info["la2"], info["lo2"]],
            "png_filter_rows": {str(k): v for k, v in sorted(fcounts.items())},
            "sha256": hashlib.sha256(vals).hexdigest(),
        }
        row.update(st)
        rows.append(row)
        print(f"built {name} label={p.get('label','')} codes={st['code_counts']} "
              f"f0={st['frac_code_0_no_coverage']} f3={st['frac_code_3_no_precip']} "
              f"precip={st['precip_points']} undocumented={st['undocumented_codes']} "
              f"filters={dict(sorted(fcounts.items()))}", flush=True)
    for stale in out_dir.glob("*"):
        if stale.name not in expected_names:
            stale.unlink()
    tmp = idx_dir / "samples.jsonl.tmp"
    with open(tmp, "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    with open(filt_dir / "field_stats.tsv", "w") as f:
        cols = ["valid_time_utc", "regime_label", "distinct_codes", "frac_code_0_no_coverage",
                "frac_code_3_no_precip", "precip_points", "missing_points_code_2", "code_counts"]
        f.write("\t".join(cols) + "\n")
        for row in rows:
            f.write("\t".join(json.dumps(row[c]) if isinstance(row[c], dict) else str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    agg: Counter = Counter()
    for r in rows:
        agg.update({int(k): v for k, v in r["code_counts"].items()})
    print("aggregate code counts: " + ", ".join(
        f"{k}({DOCUMENTED_CODES.get(k, 'UNDOCUMENTED')})={v}" for k, v in sorted(agg.items())))
    print(f"samples={len(rows)} total_bytes={total}")


# ---------------------------------------------------------------- self-test

def _png_filter_row(ft: int, cur: bytes, prev: bytes, bpp: int = 1) -> bytes:
    out = bytearray(len(cur))
    for i in range(len(cur)):
        a = cur[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if ft == 0:
            pr = 0
        elif ft == 1:
            pr = a
        elif ft == 2:
            pr = b
        elif ft == 3:
            pr = (a + b) >> 1
        else:
            pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
        out[i] = (cur[i] - pr) & 255
    return bytes(out)


def make_png8(w: int, h: int, vals: list[int], filters: list[int]) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = bytearray()
    prev = bytes(w)
    for r in range(h):
        cur = bytes(vals[r * w:(r + 1) * w])
        ft = filters[r % len(filters)]
        raw.append(ft)
        raw += _png_filter_row(ft, cur, prev)
        prev = cur
    comp = zlib.compress(bytes(raw), 9)
    half = len(comp) // 2
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", comp[:half]) + chunk(b"IDAT", comp[half:]) + chunk(b"IEND", b""))


def cmd_selftest() -> None:
    import random
    rng = random.Random(12345)
    for (w, h) in [(1, 7), (2, 5), (3, 9), (37, 23), (300, 40), (1031, 12)]:
        for mode in range(3):
            if mode == 0:
                vals = [rng.randrange(256) for _ in range(w * h)]
            elif mode == 1:
                vals = [rng.choice([0, 0, 3, 3, 3, 2, 4, 6, 9, 10, 13, 94, 99, 255]) for _ in range(w * h)]
            else:
                vals = [(r * 131 + c * 7 + rng.randrange(3)) % 256 for r in range(h) for c in range(w)]
            filters = [0, 1, 2, 3, 4, 4, 3, 2, 1]
            png = make_png8(w, h, vals, filters)
            ww, hh, raw = png_raw_scanlines(png)
            got, fc = unfilter_png8_fast(ww, hh, raw)
            if list(got) != vals:
                raise SystemExit(f"selftest FAILED w={w} h={h} mode={mode}")
            if h >= 5 and set(fc) != {0, 1, 2, 3, 4}:
                raise SystemExit("selftest did not exercise every filter")
    # a truncated / corrupted PNG must be rejected
    bad = bytearray(make_png8(37, 23, [7] * (37 * 23), [1]))
    bad[40] ^= 0xFF
    try:
        png_raw_scanlines(bytes(bad))
    except (FormatError, zlib.error):
        pass
    else:
        raise SystemExit("selftest FAILED: corrupted PNG accepted")
    # sign-magnitude helpers
    assert s16(b"\x80\x03") == -3 and s16(b"\x00\x03") == 3
    assert s32(b"\x80\x00\x00\x05") == -5
    print("selftest OK: 8-bit grayscale PNG filters 0-4 round-trip on synthetic images")


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    cmd = sys.argv[1]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "probe-header":
        data = open(sys.argv[2], "rb").read()
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        buf = d.decompress(data)
        info = parse_sections(buf, need_complete=False)
        info.pop("png", None)
        key = sys.argv[3] if len(sys.argv) > 3 else None
        try:
            assert_layout(info, key_timestamp(key) if key else None)
            info["layout_ok"] = True
        except FormatError as e:
            info["layout_ok"] = False
            info["layout_error"] = str(e)
        print(json.dumps(info, sort_keys=True))
    elif cmd == "check":
        path, key = Path(sys.argv[2]), sys.argv[3]
        info, vals, fc = decode_object(path, key)
        st = field_stats(vals)
        if st["distinct_codes"] < 2:
            raise SystemExit("constant field")
        print(json.dumps({"key": key, "ref_time": info["ref_time"], "filters": dict(fc), **st}, sort_keys=True))
    elif cmd == "build":
        cmd_build(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
