#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the NOAA GFS 0.25-degree 'HINDEX:surface:24 hour fcst' message.

The section walker and template-5.3 (complex packing + spatial differencing) decoder
are adapted from the accepted recipe noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8
(scripts/hrrr_tcdc_grib2.py), re-pinned for the GFS Haines Index: discipline 2
(land surface), category 4 (fire weather) / parameter 2 (Haines Index), grid 3.0
1440 x 721 global 0.25 degree, R=2 E=0 D=0, explicit bitmap (section 6 indicator 0),
00 UTC cycle, 24 h forecast, uint8 output with 255 for bitmap-off cells.

Subcommands
  selftest
      Round-trip synthetic fields through a test-only template-5.3 encoder and the
      decoder below, and round-trip a complete synthetic GRIB2 message with a random
      bitmap through parse_message (bitmap scatter, R offset, layout asserts).
  pick-idx <idx_file> <yyyymmdd>
      Validate one GFS wgrib2-style .idx file and print "<offset> <length>" for the
      single HINDEX line (matched by parameter name and forecast string, never by
      message number; length = next line offset - offset).
  check <grib_file> <yyyymmdd>
      Fully decode one message with the pinned layout asserted; print stats JSON.
  build <data_root> <dataset_id> <plan.tsv>
      Decode every downloaded message into one uint8 1440x721 grid sample and write
      the sample index and per-field stats.

Every structural property the recipe depends on is asserted; any deviation is fatal.
"""
from __future__ import annotations

import array
import hashlib
import json
import random
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_gfs_pgrb2_0p25_haines_index_u8"
SERIES_ID = "haines_index_class_u8"
NI, NJ = 1440, 721
NPTS = NI * NJ  # 1,038,240
CYCLE = 0
FHOUR = 24
SENTINEL = 255
CLASS_MIN, CLASS_MAX = 2, 6
# Pinned date grid: every 10th day from 2021-04-01 up to 2025-12-31 (174 days).
GRID_START = "2021-04-01"
GRID_END = "2025-12-31"
GRID_STEP_DAYS = 10
BUCKET = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
MAX_TOP_CODE_FRACTION = 0.80


def date_grid() -> list[str]:
    import datetime as _dt
    d0 = _dt.date.fromisoformat(GRID_START)
    d1 = _dt.date.fromisoformat(GRID_END)
    out = []
    d = d0
    while d <= d1:
        out.append(d.strftime("%Y%m%d"))
        d += _dt.timedelta(days=GRID_STEP_DAYS)
    return out


class GribError(ValueError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GribError(msg)


def sm(raw: int, nbits: int) -> int:
    """GRIB2 sign-magnitude integer of nbits total bits."""
    top = 1 << (nbits - 1)
    return -(raw & (top - 1)) if raw & top else raw


def message_url(date: str) -> str:
    return f"{BUCKET}/gfs.{date}/{CYCLE:02d}/atmos/gfs.t{CYCLE:02d}z.pgrb2.0p25.f{FHOUR:03d}"


# --------------------------------------------------------------------------
# Template 5.3 decoding (complex packing + spatial differencing)
# --------------------------------------------------------------------------

def unpack_fixed(data: bytes, byte_pos: int, count: int, width: int) -> list[int]:
    """count unsigned big-endian MSB-first values of `width` bits from byte_pos."""
    if width == 0:
        return [0] * count
    out: list[int] = []
    mask = (1 << width) - 1
    chunk_vals = 512  # 512 values * width bits is always a whole number of bytes
    chunk_bytes = chunk_vals * width // 8
    pos = byte_pos
    remaining = count
    while remaining > 0:
        k = min(chunk_vals, remaining)
        nbytes = (k * width + 7) // 8
        seg = data[pos:pos + nbytes]
        need(len(seg) == nbytes, "section 7 truncated in fixed-width array")
        big = int.from_bytes(seg, "big") >> (nbytes * 8 - k * width)
        out.extend([(big >> (width * (k - 1 - i))) & mask for i in range(k)])
        pos += chunk_bytes
        remaining -= k
    return out


def decode_drs53(p: dict, s7: bytes, npts: int) -> tuple[list[int], dict]:
    """Decode section 7 of a template-5.3 message into integers X (before R/E/D)."""
    need(p["order"] in (1, 2), f"spatial differencing order {p['order']} unsupported")
    data = memoryview(s7)[5:].tobytes()
    nb = p["extra_octets"]
    need(1 <= nb <= 4, f"extra descriptor octets {nb}")
    pos = 0
    h1 = sm(int.from_bytes(data[0:nb], "big"), nb * 8)
    pos += nb
    h2 = 0
    if p["order"] == 2:
        h2 = sm(int.from_bytes(data[pos:pos + nb], "big"), nb * 8)
        pos += nb
    hmin = sm(int.from_bytes(data[pos:pos + nb], "big"), nb * 8)
    pos += nb
    ng = p["ngroups"]
    need(ng >= 1, "no groups")
    refs = unpack_fixed(data, pos, ng, p["nbits"])
    pos += (ng * p["nbits"] + 7) // 8
    widths = unpack_fixed(data, pos, ng, p["width_bits"])
    pos += (ng * p["width_bits"] + 7) // 8
    lens = unpack_fixed(data, pos, ng, p["len_bits"])
    pos += (ng * p["len_bits"] + 7) // 8
    wref, lref, linc = p["width_ref"], p["len_ref"], p["len_incr"]
    widths = [w + wref for w in widths]
    lens = [lref + l * linc for l in lens]
    lens[-1] = p["last_len"]
    need(sum(lens) == npts, f"group lengths sum {sum(lens)} != npts {npts}")
    need(min(lens) >= 0, "negative group length")
    total_bits = sum(w * l for w, l in zip(widths, lens))
    need(pos + (total_bits + 7) // 8 <= len(data),
         f"section 7 too short: need {pos + (total_bits + 7) // 8} have {len(data)}")
    need(len(data) - (pos + (total_bits + 7) // 8) < 8, "unexplained trailing bytes in section 7")

    vals: list[int] = []
    ext = vals.extend
    bitpos = pos * 8
    for ref, w, ln in zip(refs, widths, lens):
        if w == 0:
            ext([ref] * ln)
            continue
        nbit = w * ln
        b0 = bitpos >> 3
        b1 = (bitpos + nbit + 7) >> 3
        big = int.from_bytes(data[b0:b1], "big")
        big >>= (b1 * 8 - bitpos - nbit)
        mask = (1 << w) - 1
        ext([ref + ((big >> (w * (ln - 1 - i))) & mask) for i in range(ln)])
        bitpos += nbit
    need(len(vals) == npts, f"unpacked {len(vals)} values != {npts}")

    if p["order"] == 2:
        vals[0] = h1
        vals[1] = h2
        a, b = h1, h2
        for i in range(2, npts):
            c = vals[i] + hmin + 2 * b - a
            vals[i] = c
            a, b = b, c
    else:
        vals[0] = h1
        b = h1
        for i in range(1, npts):
            b = vals[i] + hmin + b
            vals[i] = b
    return vals, {"h1": h1, "h2": h2, "hmin": hmin, "total_packed_bits": total_bits}


def parse_s5_template3(s5: bytes) -> dict:
    need(len(s5) == 49, f"section5 length {len(s5)} != 49")
    npts5, tmpl5 = struct.unpack(">IH", s5[5:11])
    return {
        "npts": npts5,
        "template": tmpl5,
        "R": struct.unpack(">f", s5[11:15])[0],
        "E": sm(struct.unpack(">H", s5[15:17])[0], 16),
        "D": sm(struct.unpack(">H", s5[17:19])[0], 16),
        "nbits": s5[19],
        "orig_type": s5[20],
        "split_method": s5[21],
        "missing_mgmt": s5[22],
        "ngroups": struct.unpack(">I", s5[31:35])[0],
        "width_ref": s5[35],
        "width_bits": s5[36],
        "len_ref": struct.unpack(">I", s5[37:41])[0],
        "len_incr": s5[41],
        "last_len": struct.unpack(">I", s5[42:46])[0],
        "len_bits": s5[46],
        "order": s5[47],
        "extra_octets": s5[48],
    }


# --------------------------------------------------------------------------
# Whole-message parse with pinned layout
# --------------------------------------------------------------------------

# Section 3 (72 octets) of every GFS 0.25-degree pgrb2 message: grid template 3.0,
# earth shape 6, 1440 x 721, La1=90N Lo1=0E La2=90S Lo2=359.75E, 0.25 deg, scan 0x00.
S3_GRID_HEX = ("000000480300000fd7a0000000000600000000000000000000000000000000"
               "0005a0000002d100000000ffffffff055d4a800000000030855d4a80157159"
               "700003d0900003d09000")


def parse_message(buf: bytes, date: str) -> dict:
    need(buf[:4] == b"GRIB", "missing GRIB magic")
    need(buf[-4:] == b"7777", "missing 7777 end marker")
    need(buf[7] == 2, f"edition {buf[7]} != 2")
    need(buf[6] == 2, f"discipline {buf[6]} != 2 (land surface products)")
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
    need((centre, subcentre) == (7, 0), f"originating centre/subcentre {centre}/{subcentre} != 7/0 (NCEP)")
    need((s1[9], s1[10]) == (2, 1), f"master/local table versions {s1[9]}/{s1[10]} != 2/1")
    need(s1[11] == 1, f"significance of reference time {s1[11]} != 1 (start of forecast)")
    year = struct.unpack(">H", s1[12:14])[0]
    ref = f"{year:04d}{s1[14]:02d}{s1[15]:02d}"
    need(ref == date, f"reference date {ref} != {date}")
    need((s1[16], s1[17], s1[18]) == (CYCLE, 0, 0),
         f"reference time {s1[16]:02d}{s1[17]:02d}{s1[18]:02d} != {CYCLE:02d}0000")
    need((s1[19], s1[20]) == (0, 1), f"production status/type {s1[19]}/{s1[20]} != 0/1 (operational forecast)")

    s3 = sections[3]
    need(s3.hex() == S3_GRID_HEX, "section 3 differs from the pinned GFS 0.25-degree 1440x721 grid 3.0")

    s4 = sections[4]
    need(len(s4) == 34, f"section4 length {len(s4)} != 34")
    ncoord, tmpl4 = struct.unpack(">HH", s4[5:9])
    need(ncoord == 0 and tmpl4 == 0, f"product template {tmpl4} (ncoord {ncoord}) != 4.0")
    need((s4[9], s4[10]) == (4, 2), f"parameter {s4[9]}/{s4[10]} != 4/2 (Haines Index)")
    need(s4[11] == 2, f"type of generating process {s4[11]} != 2 (forecast)")
    need(s4[13] == 96, f"generating process id {s4[13]} != 96 (NCEP GFS)")
    need(s4[17] == 1 and struct.unpack(">I", s4[18:22])[0] == FHOUR,
         f"forecast time is not {FHOUR} h")
    need(s4[22] == 1 and s4[28] == 255,
         f"fixed surfaces {s4[22]}/{s4[28]} != 1/255 (ground or water surface)")

    p = parse_s5_template3(sections[5])
    need(p["template"] == 3, f"data representation template {p['template']} != 5.3")
    need(p["R"] == 2.0, f"reference value R {p['R']!r} != 2.0")
    need(p["E"] == 0, f"binary scale E {p['E']} != 0")
    need(p["D"] == 0, f"decimal scale D {p['D']} != 0")
    need(p["orig_type"] == 0, f"original field type {p['orig_type']} != 0")
    need(p["missing_mgmt"] == 0, f"missing value management {p['missing_mgmt']} != 0")
    need(p["split_method"] == 1, f"group splitting method {p['split_method']} != 1")
    need(p["order"] == 2, f"spatial differencing order {p['order']} != 2")
    need(p["extra_octets"] == 1, f"extra descriptor octets {p['extra_octets']} != 1")
    need(1 <= p["nbits"] <= 8, f"group reference bits {p['nbits']} out of range")
    need(p["len_incr"] >= 1, "group length increment 0")

    s6 = sections[6]
    need(len(s6) == 6 + NPTS // 8, f"section6 length {len(s6)} != {6 + NPTS // 8}")
    need(s6[5] == 0, f"bitmap indicator {s6[5]} != 0 (explicit bitmap expected)")
    bitmap = s6[6:]
    on = sum(bin(b).count("1") for b in bitmap)  # NPTS is a multiple of 8: no padding bits
    need(on == p["npts"], f"bitmap-on count {on} != section 5 data points {p['npts']}")
    need(200_000 <= on <= 600_000, f"implausible bitmap-on count {on}")

    xs, extra = decode_drs53(p, sections[7], p["npts"])
    R = int(p["R"])
    lo, hi = min(xs) + R, max(xs) + R
    need(CLASS_MIN <= lo and hi <= CLASS_MAX, f"decoded Haines classes outside 2..6: min {lo} max {hi}")

    grid = bytearray([SENTINEL]) * NPTS
    k = 0
    for byte_i, b in enumerate(bitmap):
        if not b:
            continue
        base = byte_i * 8
        for bit in range(8):
            if b & (0x80 >> bit):
                grid[base + bit] = xs[k] + R
                k += 1
    need(k == len(xs), "bitmap scatter count mismatch")
    p.update(extra)
    p["bitmap_on"] = on
    p["bitmap_sha256"] = hashlib.sha256(bitmap).hexdigest()
    p["codes"] = bytes(grid)
    return p


def field_stats(codes: bytes) -> dict:
    hist = [0] * 256
    for v in codes:
        hist[v] += 1
    n = len(codes)
    present = [v for v in range(256) if hist[v]]
    land = [v for v in present if v != SENTINEL]
    top_code = max(range(256), key=lambda v: hist[v])
    on = n - hist[SENTINEL]
    return {
        "class_min": min(land),
        "class_max": max(land),
        "distinct_classes": len(land),
        "class_counts": {str(v): hist[v] for v in range(CLASS_MIN, CLASS_MAX + 1)},
        "land_fraction_by_class": {str(v): round(hist[v] / on, 6) for v in range(CLASS_MIN, CLASS_MAX + 1)},
        "sentinel_fraction": hist[SENTINEL] / n,
        "top_code": top_code,
        "top_code_fraction": hist[top_code] / n,
        "other_codes": [v for v in present if not (CLASS_MIN <= v <= CLASS_MAX or v == SENTINEL)],
    }


# --------------------------------------------------------------------------
# .idx handling
# --------------------------------------------------------------------------

def pick_idx(idx_file: str, date: str) -> tuple[int, int]:
    lines = [l for l in Path(idx_file).read_text(encoding="ascii").splitlines() if l.strip()]
    need(len(lines) >= 300, f"idx has only {len(lines)} lines")
    offsets = []
    hit = None
    for k, line in enumerate(lines):
        parts = line.split(":")
        need(len(parts) >= 7, f"malformed idx line {line!r}")
        need(int(parts[0]) == k + 1, f"idx message numbers not sequential at {line!r}")
        need(parts[2] == f"d={date}{CYCLE:02d}", f"idx reference {parts[2]!r} != d={date}{CYCLE:02d}")
        offsets.append(int(parts[1]))
        # match on the parameter name (level label may vary) and the forecast string
        if parts[3] == "HINDEX":
            need(hit is None, "more than one HINDEX line")
            need(parts[5] == f"{FHOUR} hour fcst", f"HINDEX forecast string {parts[5]!r}")
            hit = k
    need(offsets == sorted(offsets) and len(set(offsets)) == len(offsets), "idx offsets not strictly increasing")
    need(hit is not None, "no HINDEX line")
    need(hit + 1 < len(lines), "HINDEX is the last message (no end offset)")
    off = offsets[hit]
    length = offsets[hit + 1] - off
    need(150_000 <= length <= 400_000, f"implausible HINDEX message length {length}")
    return off, length


# --------------------------------------------------------------------------
# Synthetic encoder (test only)
# --------------------------------------------------------------------------

def _bits_needed(v: int) -> int:
    return v.bit_length()


def _put(bits: list, value: int, width: int) -> None:
    for i in range(width - 1, -1, -1):
        bits.append((value >> i) & 1)


def _pad(bits: list) -> None:
    while len(bits) % 8:
        bits.append(0)


def _to_bytes(bits: list) -> bytes:
    _pad(bits)
    out = bytearray()
    for i in range(0, len(bits), 8):
        b = 0
        for j in range(8):
            b = (b << 1) | bits[i + j]
        out.append(b)
    return bytes(out)


def _sm_encode(v: int, nbits: int) -> int:
    if abs(v) >= 1 << (nbits - 1):
        raise OverflowError("value does not fit sign-magnitude field")
    return ((1 << (nbits - 1)) | -v) if v < 0 else v


def encode_drs53(x: list[int], order: int, extra_octets: int, len_ref: int, len_incr: int,
                 rng: random.Random) -> tuple[dict, bytes]:
    """Test-only template-5.3 encoder; returns (section-5 params, section-7 bytes)."""
    n = len(x)
    if order == 2:
        d = [0, 0] + [x[i] - 2 * x[i - 1] + x[i - 2] for i in range(2, n)]
        body = d[2:]
    else:
        d = [0] + [x[i] - x[i - 1] for i in range(1, n)]
        body = d[1:]
    hmin = min(body)
    f = [0] * (order) + [v - hmin for v in body]
    lens = []
    left = n
    while left > 0:
        k = rng.randint(0, 5)
        ln = len_ref + k * len_incr
        if ln >= left or rng.random() < 0.02:
            ln = left
        lens.append(ln)
        left -= ln
    groups = []
    pos = 0
    for ln in lens:
        g = f[pos:pos + ln]
        pos += ln
        r = min(g)
        groups.append((r, _bits_needed(max(g) - r), g))
    nbits = max(1, _bits_needed(max(r for r, _, _ in groups)))
    wref = min(w for _, w, _ in groups)
    wbits = _bits_needed(max(w for _, w, _ in groups) - wref)
    scaled = [(ln - len_ref) // len_incr for ln in lens[:-1]] + [0]
    for ln in lens[:-1]:
        assert (ln - len_ref) % len_incr == 0 and ln >= len_ref
    lbits = _bits_needed(max(scaled))
    bits: list[int] = []
    nb = extra_octets * 8
    _put(bits, _sm_encode(x[0], nb), nb)
    if order == 2:
        _put(bits, _sm_encode(x[1], nb), nb)
    _put(bits, _sm_encode(hmin, nb), nb)
    for r, _, _ in groups:
        _put(bits, r, nbits)
    _pad(bits)
    for _, w, _ in groups:
        _put(bits, w - wref, wbits)
    _pad(bits)
    for s in scaled:
        _put(bits, s, lbits)
    _pad(bits)
    for r, w, g in groups:
        for v in g:
            _put(bits, v - r, w)
    payload = _to_bytes(bits)
    s7 = struct.pack(">IB", 5 + len(payload), 7) + payload
    p = {"order": order, "extra_octets": extra_octets, "ngroups": len(groups), "nbits": nbits,
         "width_ref": wref, "width_bits": wbits, "len_ref": len_ref, "len_incr": len_incr,
         "last_len": lens[-1], "len_bits": lbits}
    return p, s7


def synth_message(date: str, rng: random.Random) -> tuple[bytes, bytes]:
    """Test-only: complete GFS-layout HINDEX GRIB2 message with a random bitmap.

    Returns (message bytes, expected uint8 grid with 255 for bitmap-off cells)."""
    # land-like mask: runs of on/off cells along each row
    mask = bytearray(NPTS)
    i = 0
    state = 0
    while i < NPTS:
        run = rng.randint(1, 4000)
        if state:
            mask[i:i + run] = b"\x01" * min(run, NPTS - i)
        i += run
        state ^= 1
    on = sum(mask)
    x, v = [], 2
    for _ in range(on):
        if rng.random() < 0.05:
            v = rng.randint(CLASS_MIN, CLASS_MAX)
        x.append(v)
    xs = [c - 2 for c in x]
    p, s7 = encode_drs53(xs, 2, 1, rng.randint(1, 8), 1, rng)
    expect = bytearray([SENTINEL]) * NPTS
    k = 0
    for j in range(NPTS):
        if mask[j]:
            expect[j] = x[k]
            k += 1
    bm = bytearray(NPTS // 8)
    for j in range(NPTS):
        if mask[j]:
            bm[j >> 3] |= 0x80 >> (j & 7)
    y, mo, d = int(date[:4]), int(date[4:6]), int(date[6:])
    s1 = struct.pack(">IBHHBBBHBBBBBBB", 21, 1, 7, 0, 2, 1, 1, y, mo, d, CYCLE, 0, 0, 0, 1)
    s3 = bytes.fromhex(S3_GRID_HEX)
    s4 = struct.pack(">IBHHBBBBBHBBIBBIBBI", 34, 4, 0, 0, 4, 2, 2, 0, 96, 0, 0, 1, FHOUR,
                     1, 0, 0, 255, 0, 0)
    s5 = (struct.pack(">IBIH", 49, 5, on, 3) + struct.pack(">f", 2.0) + struct.pack(">HH", 0, 0)
          + bytes([p["nbits"], 0, 1, 0]) + b"\xff" * 8 + struct.pack(">I", p["ngroups"])
          + bytes([p["width_ref"], p["width_bits"]]) + struct.pack(">I", p["len_ref"])
          + bytes([p["len_incr"]]) + struct.pack(">I", p["last_len"])
          + bytes([p["len_bits"], 2, 1]))
    assert len(s1) == 21 and len(s4) == 34 and len(s5) == 49, (len(s1), len(s4), len(s5))
    s6 = struct.pack(">IBB", 6 + len(bm), 6, 0) + bytes(bm)
    body = s1 + s3 + s4 + s5 + s6 + s7
    total = 16 + len(body) + 4
    msg = b"GRIB" + b"\x00\x00" + bytes([2, 2]) + struct.pack(">Q", total) + body + b"7777"
    return msg, bytes(expect)


def selftest() -> None:
    rng = random.Random(20240601)
    cases = 0
    for trial in range(50):
        n = rng.choice([3, 7, 64, 513, 2000, 5003])
        kind = trial % 4
        if kind == 0:   # Haines-like: 0..4 offsets with long plateaus
            x, v = [], 0
            for _ in range(n):
                if rng.random() < 0.08:
                    v = rng.randint(0, 4)
                x.append(v)
        elif kind == 1:  # white noise over 0..4 (wide second differences)
            x = [rng.randint(0, 4) for _ in range(n)]
        elif kind == 2:  # constant (all groups width 0)
            x = [rng.randint(0, 4)] * n
        else:            # wider-range ramp + noise
            x = [min(65535, max(0, i * rng.randint(0, 3) + rng.randint(0, 40))) for i in range(n)]
        order = 2 if trial % 5 else 1
        extra = 1 if trial % 3 else rng.choice([2, 3, 4])
        len_ref = rng.randint(1, 9)
        len_incr = rng.choice([1, 1, 2, 3])
        try:
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        except OverflowError:
            extra = 4
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        got, _ = decode_drs53(p, s7, n)
        need(got == x, f"selftest round-trip failed (trial {trial}, n {n}, kind {kind})")
        cases += 1
    for w in (1, 3, 7, 10, 13, 16, 17):
        vals = [rng.randrange(1 << w) for _ in range(1500)]
        bits: list[int] = []
        for v in vals:
            _put(bits, v, w)
        blob = b"\xab" + _to_bytes(bits)
        need(unpack_fixed(blob, 1, len(vals), w) == vals, f"unpack_fixed width {w} failed")
    need(sm(0x8005, 16) == -5 and sm(0x0005, 16) == 5 and sm(0x80, 8) == 0, "sign-magnitude failed")
    # full synthetic message: layout asserts, bitmap popcount, R offset and scatter
    msg, expect = synth_message("20230611", rng)
    p = parse_message(msg, "20230611")
    need(p["codes"] == expect, "synthetic message decode/scatter mismatch")
    bad = bytearray(msg)
    bad[16 + 21 + 72 + 10] = 3   # section 4 parameter number -> not Haines
    try:
        parse_message(bytes(bad), "20230611")
        need(False, "layout assert did not fire on a wrong parameter")
    except GribError:
        pass
    print(f"selftest ok: {cases} template-5.3 round trips, fixed-width unpacker, sign-magnitude, "
          f"synthetic bitmap message ({p['bitmap_on']} on cells)")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def read_plan(plan_path: Path) -> list[tuple[str, int, int, str]]:
    """Rows (date, offset, length, sha256) of the days present upstream.

    plan.tsv lists every date of the pinned grid exactly once, in order. A day whose
    file was missing upstream when the plan was pinned has offset/length 'missing'
    and is dropped (never substituted with another day or cycle)."""
    rows, dates = [], []
    for line in plan_path.read_text().splitlines():
        if not line.strip() or line.startswith("date\t") or line.startswith("#"):
            continue
        date, off, length, sha = line.split("\t")
        dates.append(date)
        if off == "missing":
            need(length == "missing" and sha == "-", f"{date}: malformed missing row")
            continue
        rows.append((date, int(off), int(length), sha))
    need(dates == date_grid(), "plan dates are not exactly the pinned grid (every 10th day 2021-04-01..2025-12-31)")
    need(len(rows) >= 150, f"only {len(rows)} days present in plan")
    return rows


def check(grib_file: str, date: str) -> None:
    p = parse_message(Path(grib_file).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({k: p[k] for k in ("nbits", "ngroups", "width_bits", "len_bits", "len_ref",
                                 "len_incr", "last_len", "h1", "h2", "hmin", "bitmap_on", "bitmap_sha256")})
    st["date"] = date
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
    for date, off, length, sha in plan:
        src = dl / "grib" / f"{date}.grib2"
        need(src.is_file(), f"missing {src}; run download.sh")
        buf = src.read_bytes()
        need(len(buf) == length, f"{date}: message length {len(buf)} != pinned {length}")
        got_sha = hashlib.sha256(buf).hexdigest()
        if sha != "-":
            need(got_sha == sha, f"{date}: message sha256 {got_sha} != pinned {sha}")
        p = parse_message(buf, date)
        codes = p["codes"]
        st = field_stats(codes)
        need(not st["other_codes"], f"{date}: unexpected codes {st['other_codes']}")
        need(st["distinct_classes"] >= 4, f"{date}: only {st['distinct_classes']} Haines classes present")
        need(st["top_code_fraction"] < MAX_TOP_CODE_FRACTION,
             f"{date}: one code ({st['top_code']}) covers {st['top_code_fraction']:.3f} of the grid")
        digest = hashlib.sha256(codes).hexdigest()
        need(digest not in seen, f"{date}: duplicate sample")
        seen.add(digest)
        rel = f"samples/{dataset_id}/{SERIES_ID}/{date}.bin"
        (root / rel).write_bytes(codes)
        row = {
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(codes),
            "value_count": len(codes),
            "sample_shape": [NJ, NI],
            "sample_axes": ["latitude_north_to_south", "longitude_east_from_0"],
            "reference_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T{CYCLE:02d}:00:00Z",
            "forecast_hour": FHOUR,
            "physical_value_formula": "Haines class = (R + X * 2**E) / 10**D = 2 + X; 255 = bitmap-off (no value)",
            "missing_sentinel": SENTINEL,
            "grib_scan_mode": "0x00 (rows north to south from 90N, columns eastward from 0E), kept as stored",
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_group_reference_bits": p["nbits"],
            "grib_number_of_groups": p["ngroups"],
            "grib_group_width_bits": p["width_bits"],
            "grib_group_length_bits": p["len_bits"],
            "bitmap_on_count": p["bitmap_on"],
            "bitmap_sha256": p["bitmap_sha256"],
            "min": st["class_min"],
            "max": SENTINEL,
            "class_min": st["class_min"],
            "class_max": st["class_max"],
            "distinct_classes": st["distinct_classes"],
            "class_counts": st["class_counts"],
            "sentinel_fraction": round(st["sentinel_fraction"], 6),
            "top_code": st["top_code"],
            "top_code_fraction": round(st["top_code_fraction"], 6),
            "source_url": message_url(date),
            "source_byte_offset": off,
            "source_byte_length": length,
            "source_message_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        lf = st["land_fraction_by_class"]
        print(f"{date} nbits={p['nbits']} groups={p['ngroups']} on={p['bitmap_on']} "
              f"classes={st['class_min']}..{st['class_max']} "
              f"land%: " + " ".join(f"{c}={lf[c]:.3f}" for c in sorted(lf))
              + f" sentinel={st['sentinel_fraction']:.4f}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["reference_time_utc", "grib_group_reference_bits", "grib_number_of_groups", "bitmap_on_count",
                "class_min", "class_max", "distinct_classes", "sentinel_fraction", "top_code_fraction",
                "source_byte_length", "bitmap_sha256", "source_message_sha256"]
        fh.write("\t".join(cols + ["class_counts"]) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\t" + json.dumps(row["class_counts"]) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"built samples={len(rows)} bytes={total} values={sum(r['value_count'] for r in rows)} "
          f"nbits_values={sorted({r['grib_group_reference_bits'] for r in rows})} "
          f"bitmap_on_range={min(r['bitmap_on_count'] for r in rows)}..{max(r['bitmap_on_count'] for r in rows)} "
          f"distinct_bitmaps={len({r['bitmap_sha256'] for r in rows})}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
    elif len(argv) == 2 and argv[1] == "grid":
        print(" ".join(date_grid()))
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
