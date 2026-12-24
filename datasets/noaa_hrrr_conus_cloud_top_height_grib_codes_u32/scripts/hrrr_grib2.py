#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the NOAA HRRR CONUS 'HGT:cloud top:anl' message.

Adapted from datasets/noaa_hrrr_conus_sfc_cape_grib_codes_u16/scripts/hrrr_grib2.py
(same template-5.3 decoder core). Differences: uint32 output with no uint16 guard,
a section-6 bitmap (indicator 0) is required and its popcount must equal the
section-5 point count, codes are emitted only for bitmap-set points in stored order,
and the pinned product/packing layout is the cloud-top height one (E=-3, D=0).

Subcommands
  selftest
      Round-trip synthetic fields (including codes above 65535) through a test-only
      template-5.3 encoder and the decoder below; bitmap popcount self-test.
  pick-idx <idx_file> <yyyymmdd>
      Validate one HRRR wgrib2-style .idx file and print "<offset> <length>" for the
      single 'HGT:cloud top:anl' line (length = next line offset - offset).
  check <grib_file> <yyyymmdd>
      Fully decode one message with the pinned layout asserted; print stats JSON.
  build <data_root> <dataset_id> <plan.tsv>
      Decode every downloaded message into one little-endian uint32 code sample and
      write the sample index and per-field stats.

Every structural property the recipe depends on is asserted; any deviation is fatal
(no rescaling, no lattice mixing).
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import random
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_hrrr_conus_cloud_top_height_grib_codes_u32"
SERIES_ID = "cloud_top_hgt_codes_u32"
NX, NY = 1799, 1059
NPTS = NX * NY  # 1,905,141 grid points
BITMAP_BYTES = (NPTS + 7) // 8  # 238,143
EXPECTED_DAYS = 144
CYCLE = "00"
BUCKET = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
IDX_KEY = ["HGT", "cloud top", "anl", ""]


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
    return f"{BUCKET}/hrrr.{date}/conus/hrrr.t{CYCLE}z.wrfsfcf00.grib2"


def expected_dates() -> list[str]:
    """1st and 15th of every month, 2021-01 .. 2026-12 (144 dates)."""
    out = []
    for y in range(2021, 2027):
        for m in range(1, 13):
            out.append(f"{y:04d}{m:02d}01")
            out.append(f"{y:04d}{m:02d}15")
    return out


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


def decode_drs53(p: dict, s7: bytes, npts: int) -> tuple[array.array, dict]:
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
        if npts > 1:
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
    lo, hi = min(vals), max(vals)
    need(lo >= 0 and hi <= 0xFFFFFFFF, f"decoded codes outside uint32: min {lo} max {hi}")
    out = array.array("I", vals)
    need(out.itemsize == 4, "array('I') is not 4 bytes on this platform")
    return out, {"h1": h1, "h2": h2, "hmin": hmin, "total_packed_bits": total_bits}


def parse_s5_template3(s5: bytes) -> dict:
    need(len(s5) == 49, f"section5 length {len(s5)} != 49")
    npts5, tmpl5 = struct.unpack(">IH", s5[5:11])
    p = {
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
    return p


def bitmap_popcount(s6: bytes) -> int:
    """Validate a section-6 explicit bitmap (indicator 0) over NPTS points; return popcount."""
    need(len(s6) >= 6, "section 6 truncated")
    ind = s6[5]
    need(ind != 255, "bitmap indicator 255 (no bitmap); cloud-top field must carry a bitmap")
    need(ind != 254, "bitmap indicator 254 (previously defined bitmap) not allowed")
    need(ind == 0, f"bitmap indicator {ind} (predefined bitmap) not allowed")
    bm = s6[6:]
    need(len(bm) == BITMAP_BYTES, f"bitmap length {len(bm)} != {BITMAP_BYTES}")
    pad = BITMAP_BYTES * 8 - NPTS
    need(bm[-1] & ((1 << pad) - 1) == 0, "bitmap padding bits are not zero")
    return int.from_bytes(bm, "big").bit_count()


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
    centre = struct.unpack(">H", s1[5:7])[0]
    need(centre == 7, f"originating centre {centre} != 7 (NCEP)")
    need(s1[11] == 1, f"significance of reference time {s1[11]} != 1")
    year = struct.unpack(">H", s1[12:14])[0]
    ref = f"{year:04d}{s1[14]:02d}{s1[15]:02d}"
    need(ref == date, f"reference date {ref} != {date}")
    need((s1[16], s1[17], s1[18]) == (int(CYCLE), 0, 0),
         f"reference time {s1[16]:02d}{s1[17]:02d}{s1[18]:02d} != {CYCLE}0000")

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
    latin1, latin2 = struct.unpack(">II", s3[65:73])
    scan = s3[64]
    need((la1, lo1) == (21138123, 237280472), f"first grid point {(la1, lo1)} differs")
    need((lad, lov, latin1, latin2) == (38500000, 262500000, 38500000, 38500000),
         f"projection {(lad, lov, latin1, latin2)} differs")
    need((dx, dy) == (3000000, 3000000), f"grid spacing {(dx, dy)} != 3 km")
    need(scan == 0x40, f"scanning mode {scan:#x} != 0x40")

    s4 = sections[4]
    ncoord, tmpl4 = struct.unpack(">HH", s4[5:9])
    need(ncoord == 0 and tmpl4 == 0, f"product template {tmpl4} (ncoord {ncoord}) != 4.0")
    need((s4[9], s4[10]) == (3, 5), f"parameter {s4[9]}/{s4[10]} != 3/5 (geopotential height)")
    need(s4[17] == 1 and struct.unpack(">I", s4[18:22])[0] == 0, "forecast time is not 0 h (analysis)")
    need(s4[22] == 3, f"first fixed surface {s4[22]} != 3 (cloud top level)")
    need(s4[28] == 255, f"second fixed surface {s4[28]} != 255 (none)")

    p = parse_s5_template3(sections[5])
    need(p["template"] == 3, f"data representation template {p['template']} != 5.3")
    need(p["E"] == -3, f"binary scale E {p['E']} != -3")
    need(p["D"] == 0, f"decimal scale D {p['D']} != 0")
    need(math.isfinite(p["R"]) and -1000.0 < p["R"] < 5000.0, f"reference value R {p['R']!r} implausible")
    need(p["orig_type"] == 0, f"original field type {p['orig_type']} != 0 (float)")
    need(p["missing_mgmt"] == 0, f"missing value management {p['missing_mgmt']} != 0")
    need(p["split_method"] == 1, f"group splitting method {p['split_method']} != 1")
    need(p["order"] == 2, f"spatial differencing order {p['order']} != 2")
    need(1 <= p["extra_octets"] <= 4, f"extra descriptor octets {p['extra_octets']} out of range")
    need(1 <= p["nbits"] <= 31, f"group reference bits {p['nbits']} out of range")
    need(p["len_incr"] >= 1, "group length increment 0")
    need(10_000 <= p["npts"] < NPTS, f"section5 point count {p['npts']} implausible for a bitmap field")

    pop = bitmap_popcount(sections[6])
    need(pop == p["npts"], f"bitmap popcount {pop} != section5 npts {p['npts']}")

    codes, extra = decode_drs53(p, sections[7], p["npts"])
    need(len(codes) == pop == p["npts"], "decoded count != bitmap popcount != npts")
    hi = max(codes)
    need(hi < (1 << p["nbits"]), f"max code {hi} >= 2^nbits ({p['nbits']})")
    need(p["R"] + hi / 8.0 < 30000.0, f"implied cloud-top height {p['R'] + hi / 8.0} m implausible")
    p.update(extra)
    p["bitmap_popcount"] = pop
    p["codes"] = codes
    return p


def le_bytes(codes: array.array) -> bytes:
    if sys.byteorder == "little":
        return codes.tobytes()
    c = array.array("I", codes)
    c.byteswap()
    return c.tobytes()


def field_stats(codes: array.array) -> dict:
    hist: dict[int, int] = {}
    for v in codes:
        hist[v] = hist.get(v, 0) + 1
    n = len(codes)
    top_code, top_count = max(hist.items(), key=lambda kv: kv[1])
    above = sum(c for v, c in hist.items() if v > 0xFFFF)
    return {
        "code_min": min(hist),
        "code_max": max(hist),
        "distinct_codes": len(hist),
        "top_code": top_code,
        "top_code_fraction": top_count / n,
        "share_above_65535": above / n,
    }


# --------------------------------------------------------------------------
# .idx handling
# --------------------------------------------------------------------------

def pick_idx(idx_file: str, date: str) -> tuple[int, int]:
    lines = [l for l in Path(idx_file).read_text(encoding="ascii").splitlines() if l.strip()]
    need(len(lines) >= 100, f"idx has only {len(lines)} lines")
    offsets = []
    hit = None
    for k, line in enumerate(lines):
        parts = line.split(":")
        need(len(parts) >= 7, f"malformed idx line {line!r}")
        need(int(parts[0]) == k + 1, f"idx message numbers not sequential at {line!r}")
        need(parts[2] == f"d={date}{CYCLE}", f"idx reference {parts[2]!r} != d={date}{CYCLE}")
        offsets.append(int(parts[1]))
        if parts[3:7] == IDX_KEY and len(parts) == 7:
            need(hit is None, "more than one HGT:cloud top:anl line")
            hit = k
    need(offsets == sorted(offsets), "idx offsets not increasing")
    need(hit is not None, "no HGT:cloud top:anl line")
    need(hit + 1 < len(lines), "HGT:cloud top:anl is the last message (no end offset)")
    off = offsets[hit]
    length = offsets[hit + 1] - off
    need(300_000 <= length <= 4_000_000, f"implausible cloud-top message length {length}")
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


def selftest() -> None:
    rng = random.Random(20210101)
    cases = 0
    for trial in range(48):
        n = rng.choice([3, 7, 64, 513, 2000, 5003])
        kind = trial % 4
        if kind == 0:   # bimodal low/high cloud tops with jumps (cloud-top-like, > 65535)
            x, v = [], rng.randint(0, 5000)
            for _ in range(n):
                if rng.random() < 0.03:
                    v = rng.choice([rng.randint(0, 20000), rng.randint(70000, 130000)])
                v = max(0, v + rng.randint(-300, 300))
                x.append(v)
        elif kind == 1:  # white noise across 20 bits
            x = [rng.randint(0, (1 << 20) - 1) for _ in range(n)]
        elif kind == 2:  # constant (all groups width 0), possibly above uint16
            x = [rng.randint(0, 200000)] * n
        else:            # ramp + noise
            x = [i * rng.randint(0, 40) + rng.randint(0, 400) for i in range(n)]
        order = 2 if trial % 5 else 1
        extra = 3 if trial % 3 else rng.choice([2, 3, 4])
        len_ref = rng.randint(1, 9)
        len_incr = rng.choice([1, 1, 2, 3])
        try:
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        except OverflowError:
            extra = 4
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        got, _ = decode_drs53(p, s7, n)
        need(got.typecode == "I" and list(got) == x,
             f"selftest round-trip failed (trial {trial}, n {n}, kind {kind})")
        if trial == 1:
            lb = le_bytes(got)
            need(lb == struct.pack(f"<{n}I", *x), "little-endian uint32 serialization failed")
        cases += 1
    for w in (1, 3, 7, 10, 13, 16, 17, 19, 23):
        vals = [rng.randrange(1 << w) for _ in range(1500)]
        bits: list[int] = []
        for v in vals:
            _put(bits, v, w)
        blob = b"\xab" + _to_bytes(bits)
        need(unpack_fixed(blob, 1, len(vals), w) == vals, f"unpack_fixed width {w} failed")
    need(sm(0x8005, 16) == -5 and sm(0x0005, 16) == 5 and sm(0x80, 8) == 0
         and sm(0x800003, 24) == -3, "sign-magnitude failed")
    # bitmap: random mask over the full grid
    mask = [1 if rng.random() < 0.37 else 0 for _ in range(NPTS)]
    bits = list(mask)
    bm = _to_bytes(bits)
    s6 = struct.pack(">IB", 6 + len(bm), 6) + b"\x00" + bm
    need(bitmap_popcount(s6) == sum(mask), "bitmap popcount failed")
    for bad in (b"\xff", b"\xfe", b"\x01"):
        try:
            bitmap_popcount(s6[:5] + bad + bm)
        except GribError:
            pass
        else:
            raise GribError(f"bitmap indicator {bad[0]} was not rejected")
    print(f"selftest ok: {cases} template-5.3 round trips (codes up to 2^20), fixed-width unpacker, "
          f"sign-magnitude, bitmap popcount/indicator checks")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def read_plan(plan_path: Path) -> list[tuple[str, int, int, str]]:
    rows = []
    for line in plan_path.read_text().splitlines():
        if not line.strip() or line.startswith("date\t"):
            continue
        date, off, length, sha = line.split("\t")
        rows.append((date, int(off), int(length), sha))
    need(len(rows) == EXPECTED_DAYS, f"plan has {len(rows)} rows, expected {EXPECTED_DAYS}")
    need([r[0] for r in rows] == expected_dates(), "plan dates differ from the 1st/15th 2021-2026 schedule")
    return rows


def check(grib_file: str, date: str) -> None:
    p = parse_message(Path(grib_file).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({k: p[k] for k in ("R", "E", "D", "npts", "nbits", "ngroups", "extra_octets", "width_bits",
                                 "len_bits", "len_ref", "len_incr", "last_len", "h1", "h2", "hmin",
                                 "bitmap_popcount")})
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
        need(st["code_max"] > st["code_min"], f"{date}: constant field")
        need(st["top_code_fraction"] < 0.80, f"{date}: one code covers {st['top_code_fraction']:.3f} of the field")
        data = le_bytes(codes)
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
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(codes),
            "sample_shape": [len(codes)],
            "sample_axes": ["bitmap_set_grid_point_in_grib_scan_order"],
            "valid_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T{CYCLE}:00:00Z",
            "forecast_hour": 0,
            "physical_value_formula": "cloud_top_height_m = (R + X * 2**E) / 10**D = R + X / 8",
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_npts": p["npts"],
            "grib_bitmap_popcount": p["bitmap_popcount"],
            "grid_points_total": NPTS,
            "cloudy_fraction": round(p["npts"] / NPTS, 6),
            "grib_group_reference_bits": p["nbits"],
            "grib_extra_descriptor_octets": p["extra_octets"],
            "grib_number_of_groups": p["ngroups"],
            "grib_group_width_bits": p["width_bits"],
            "grib_group_length_bits": p["len_bits"],
            "min": st["code_min"],
            "max": st["code_max"],
            "distinct_codes": st["distinct_codes"],
            "top_code_fraction": round(st["top_code_fraction"], 6),
            "share_above_65535": round(st["share_above_65535"], 6),
            "source_url": message_url(date),
            "source_byte_offset": off,
            "source_byte_length": length,
            "source_message_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        print(f"{date} R={p['R']:.3f} npts={p['npts']} nbits={p['nbits']} extra={p['extra_octets']} "
              f"groups={p['ngroups']} min={st['code_min']} max={st['code_max']} distinct={st['distinct_codes']} "
              f"above65535={st['share_above_65535']:.4f}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["valid_time_utc", "grib_reference_value_R", "grib_npts", "grib_group_reference_bits",
                "grib_extra_descriptor_octets", "grib_number_of_groups", "min", "max", "distinct_codes",
                "share_above_65535", "source_byte_length", "source_message_sha256"]
        fh.write("\t".join(cols) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    nvals = sum(r["value_count"] for r in rows)
    above = sum(r["share_above_65535"] * r["value_count"] for r in rows) / nvals
    print(f"built samples={len(rows)} bytes={total} values={nvals} share_above_65535={above:.4f} "
          f"nbits_values={sorted({r['grib_group_reference_bits'] for r in rows})} "
          f"extra_octets={sorted({r['grib_extra_descriptor_octets'] for r in rows})}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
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
