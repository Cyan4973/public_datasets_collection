#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the NOAA NAM CONUS-nest composite reflectivity (REFC)
message of nam.t00z.conusnest.hiresf01.tm00.grib2.

The template-5.3 decoder core (complex packing + spatial differencing) is the one of
the accepted noaa_hrrr_conus_sfc_cape_grib_codes_u16 / noaa_gefs_chem_aod550_total_
grib_codes_u16 recipes. New here: the message carries a section-6 bitmap (indicator 0),
so section 5 counts only the bitmap-present points (ndata = 1,905,065 of 1,905,141)
and the differencing/packing run over the present points only. The emitted sample is
exactly that present-point code sequence in GRIB scan order.

Subcommands
  selftest
      Round-trip synthetic fields through a test-only template-5.3 encoder
      (order-1/2 differencing, variable-length groups, sign-magnitude extra
      descriptors), plus a synthetic bitmap section.
  hdr <header_file> <yyyymmdd>
      Parse sections 0-5 and the section-6 indicator of a message prefix
      (>= 400 bytes); print one JSON line with the identity / packing values and
      the list of deviations from the pinned layout ("deviations": [] = keep).
  pick-idx <idx_file> <yyyymmdd>
      Validate one NAM .idx file; print '<offset> <length>' of the unique
      'REFC:entire atmosphere (considered as a single layer):1 hour fcst' line
      (length = next line's offset - offset).
  check-idx <idx_file> <yyyymmdd> <offset> <length>
      Same validation; fail unless the REFC line still sits at the pinned range.
  check <grib_file> <yyyymmdd>
      Fully decode one message with the pinned layout asserted; print stats JSON.
  build <data_root> <dataset_id> <plan.tsv>
      Decode every downloaded message into one little-endian uint16 code sample
      and write the sample index and per-field stats.

Every structural property the recipe depends on is asserted; any deviation is
fatal in download/build/verify (deviating dates are dropped at discovery time,
never mixed or rescaled).
"""
from __future__ import annotations

import array
import hashlib
import json
import random
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_nam_conusnest_refc_composite_reflectivity_codes_u16"
SERIES_ID = "refc_codes_u16"
NX, NY = 1799, 1059
NPTS = NX * NY            # 1,905,141 grid points
NDATA = 1_905_065         # bitmap-present points (76 masked)
BITMAP_BYTES = (NPTS + 7) // 8
BUCKET = "https://noaa-nam-pds.s3.amazonaws.com"
IDX_LABEL = ("REFC", "entire atmosphere (considered as a single layer)", "1 hour fcst")

# Pinned packing: dBZ = (R + X * 2**E) / 10**D = (X - 2000) / 100.
PINNED_R, PINNED_E, PINNED_D = -2000.0, 0, 2
PINNED_NBITS = 15

# Pinned section 3 (template 3.30, Lambert conformal; realized on every candidate).
PINNED_S3 = {
    "s3_len": 81, "source": 0, "npts": NPTS, "template": 30, "earth_shape": 6,
    "nx": NX, "ny": NY, "la1": 21138000, "lo1": 237280000, "res_flags": 0x38,
    "lad": 38500000, "lov": 262500000, "dx": 3000000, "dy": 3000000,
    "proj_centre": 0, "scan_mode": 0x40, "latin1": 38500000, "latin2": 38500000,
}
# Pinned section 4 (template 4.0): category 16 (forecast radar imagery), parameter
# 196 (NCEP local: REFC composite reflectivity), generating process 2 (forecast)
# with process id 84 (NAM), hour unit, forecast time 1, surface type 200 (entire
# atmosphere considered as a single layer), no second surface.
PINNED_S4 = {
    "s4_len": 34, "ncoord": 0, "template": 0, "category": 16, "number": 196,
    "gen_type": 2, "gen_process": 84, "time_unit": 1, "forecast_time": 1,
    "surface1": 200, "surface2": 255,
}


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
    return f"{BUCKET}/nam.{date}/nam.t00z.conusnest.hiresf01.tm00.grib2"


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


def decode_drs53(p: dict, s7: bytes, n: int) -> tuple[array.array, dict]:
    """Decode section 7 of a template-5.3 message into n integers X (before R/E/D)."""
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
    need(sum(lens) == n, f"group lengths sum {sum(lens)} != ndata {n}")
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
    need(len(vals) == n, f"unpacked {len(vals)} values != {n}")

    if p["order"] == 2:
        vals[0] = h1
        if n > 1:
            vals[1] = h2
        a, b = h1, h2
        for i in range(2, n):
            c = vals[i] + hmin + 2 * b - a
            vals[i] = c
            a, b = b, c
    else:
        vals[0] = h1
        b = h1
        for i in range(1, n):
            b = vals[i] + hmin + b
            vals[i] = b
    lo, hi = min(vals), max(vals)
    need(lo >= 0 and hi <= 0xFFFF, f"decoded codes outside uint16: min {lo} max {hi}")
    out = array.array("H", vals)
    return out, {"h1": h1, "h2": h2, "hmin": hmin, "total_packed_bits": total_bits}


def parse_s5_template3(s5: bytes) -> dict:
    need(len(s5) == 49, f"section5 length {len(s5)} != 49")
    ndata, tmpl5 = struct.unpack(">IH", s5[5:11])
    return {
        "ndata": ndata,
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
# Section walk and pinned layout
# --------------------------------------------------------------------------

def walk_sections(buf: bytes, complete: bool) -> dict[int, bytes]:
    """Split a GRIB2 message (or, with complete=False, a prefix) into sections."""
    need(buf[:4] == b"GRIB", "missing GRIB magic")
    need(buf[7] == 2, f"edition {buf[7]} != 2")
    need(buf[6] == 0, f"discipline {buf[6]} != 0 (meteorological)")
    total = struct.unpack(">Q", buf[8:16])[0]
    if complete:
        need(buf[-4:] == b"7777", "missing 7777 end marker")
        need(total == len(buf), f"section0 total length {total} != {len(buf)} (not exactly one message)")
    sections: dict[int, bytes] = {}
    order: list[int] = []
    pos = 16
    end = len(buf) - 4 if complete else len(buf)
    while pos + 5 <= end:
        length, num = struct.unpack(">IB", buf[pos:pos + 5])
        need(length >= 5, f"bad section {num} length {length}")
        need(num not in sections, f"repeated section {num} (multi-field message)")
        if pos + length > end:
            need(not complete, f"section {num} overruns the message")
            sections[num] = buf[pos:end]  # truncated (prefix only)
            order.append(num)
            break
        sections[num] = buf[pos:pos + length]
        order.append(num)
        pos += length
    if complete:
        need(pos == len(buf) - 4, "sections do not end at 7777")
        need(order == [1, 3, 4, 5, 6, 7], f"unexpected section order {order}")
    return sections


def s1_info(s1: bytes) -> dict:
    need(len(s1) >= 21, "section1 too short")
    year = struct.unpack(">H", s1[12:14])[0]
    return {
        "centre": struct.unpack(">H", s1[5:7])[0],
        "ref_significance": s1[11],
        "reference_time": f"{year:04d}{s1[14]:02d}{s1[15]:02d}{s1[16]:02d}{s1[17]:02d}{s1[18]:02d}",
        "data_type": s1[20],
    }


def s3_info(s3: bytes) -> dict:
    need(len(s3) >= 81, f"section3 length {len(s3)} too short for template 3.30")
    u4 = lambda a: struct.unpack(">I", s3[a:a + 4])[0]  # noqa: E731
    return {
        "s3_len": len(s3), "source": s3[5], "npts": u4(6),
        "template": struct.unpack(">H", s3[12:14])[0], "earth_shape": s3[14],
        "nx": u4(30), "ny": u4(34), "la1": sm(u4(38), 32), "lo1": u4(42),
        "res_flags": s3[46], "lad": sm(u4(47), 32), "lov": u4(51),
        "dx": u4(55), "dy": u4(59), "proj_centre": s3[63], "scan_mode": s3[64],
        "latin1": sm(u4(65), 32), "latin2": sm(u4(69), 32),
    }


def s4_info(s4: bytes) -> dict:
    need(len(s4) >= 34, f"section4 length {len(s4)} too short for template 4.0")
    return {
        "s4_len": len(s4), "ncoord": struct.unpack(">H", s4[5:7])[0],
        "template": struct.unpack(">H", s4[7:9])[0], "category": s4[9], "number": s4[10],
        "gen_type": s4[11], "gen_process": s4[13], "time_unit": s4[17],
        "forecast_time": struct.unpack(">I", s4[18:22])[0], "surface1": s4[22], "surface2": s4[28],
    }


def deviations(secs: dict[int, bytes], date: str) -> tuple[list[str], dict]:
    """All deviations of sections 1, 3, 4, 5 and the section-6 indicator from the pin."""
    dev: list[str] = []
    s1 = s1_info(secs[1])
    if s1["centre"] != 7:
        dev.append(f"centre {s1['centre']}")
    if s1["ref_significance"] != 1:
        dev.append(f"reference significance {s1['ref_significance']}")
    if s1["reference_time"] != f"{date}000000":
        dev.append(f"reference time {s1['reference_time']}")
    s3 = s3_info(secs[3])
    for k, v in PINNED_S3.items():
        if s3[k] != v:
            dev.append(f"s3 {k}={s3[k]} (pinned {v})")
    s4 = s4_info(secs[4])
    for k, v in PINNED_S4.items():
        if s4[k] != v:
            dev.append(f"s4 {k}={s4[k]} (pinned {v})")
    p = parse_s5_template3(secs[5])
    want5 = {"template": 3, "ndata": NDATA, "R": PINNED_R, "E": PINNED_E, "D": PINNED_D,
             "nbits": PINNED_NBITS, "orig_type": 0, "split_method": 1, "missing_mgmt": 0,
             "order": 2, "extra_octets": 2}
    for k, v in want5.items():
        if p[k] != v:
            dev.append(f"s5 {k}={p[k]} (pinned {v})")
    if p["len_incr"] < 1:
        dev.append("s5 group length increment 0")
    s6 = secs.get(6, b"")
    ind = s6[5] if len(s6) > 5 else None
    if ind != 0:
        dev.append(f"bitmap indicator {ind} (pinned 0)")
    if len(s6) >= 4 and struct.unpack(">I", s6[0:4])[0] != 6 + BITMAP_BYTES:
        dev.append(f"section6 length {struct.unpack('>I', s6[0:4])[0]} != {6 + BITMAP_BYTES}")
    info = {"reference_time": s1["reference_time"], **{f"s5_{k}": p[k] for k in
            ("R", "E", "D", "nbits", "ngroups", "width_bits", "len_bits", "order", "extra_octets", "ndata")},
            "bitmap_indicator": ind}
    return dev, info


def header_info(buf: bytes, date: str) -> dict:
    secs = walk_sections(buf, complete=False)
    for k in (1, 3, 4, 5, 6):
        need(k in secs, f"prefix lacks section {k}")
    dev, info = deviations(secs, date)
    info["deviations"] = dev
    info["message_length"] = struct.unpack(">Q", buf[8:16])[0]
    return info


def bitmap_present(s6: bytes) -> tuple[bytes, int]:
    """Return (bitmap bytes, present count); padding bits after NPTS must be zero."""
    bm = s6[6:]
    need(len(bm) == BITMAP_BYTES, f"bitmap {len(bm)} bytes != {BITMAP_BYTES}")
    pad = BITMAP_BYTES * 8 - NPTS
    need(bm[-1] & ((1 << pad) - 1) == 0, "nonzero bitmap padding bits")
    return bm, int.from_bytes(bm, "big").bit_count()


def parse_message(buf: bytes, date: str) -> dict:
    secs = walk_sections(buf, complete=True)
    dev, info = deviations(secs, date)
    need(not dev, f"{date}: layout deviates from the pin: {'; '.join(dev)}")
    bm, present = bitmap_present(secs[6])
    need(present == NDATA, f"bitmap present count {present} != ndata {NDATA}")
    p = parse_s5_template3(secs[5])
    codes, extra = decode_drs53(p, secs[7], NDATA)
    need(len(codes) == NDATA, "decoded count != ndata")
    p.update(extra)
    p["codes"] = codes
    p["bitmap_sha256"] = hashlib.sha256(bm).hexdigest()
    return p


def masked_points(bm: bytes) -> list[tuple[int, int]]:
    """(row, column) in scan order (scan mode 0x40: row 0 = southernmost) of 0-bits."""
    out = []
    for bi, byte in enumerate(bm):
        if byte == 0xFF:
            continue
        for j in range(8):
            k = bi * 8 + j
            if k < NPTS and not (byte >> (7 - j)) & 1:
                out.append((k // NX, k % NX))
    return out


def le_bytes(codes: array.array) -> bytes:
    if sys.byteorder == "little":
        return codes.tobytes()
    c = array.array("H", codes)
    c.byteswap()
    return c.tobytes()


def field_stats(codes: array.array) -> dict:
    hist: dict[int, int] = {}
    for v in codes:
        hist[v] = hist.get(v, 0) + 1
    n = len(codes)
    top_code, top_count = max(hist.items(), key=lambda kv: kv[1])
    ge20 = sum(c for v, c in hist.items() if v >= 4000)  # >= 20 dBZ (precipitation echo)
    return {
        "code_min": min(hist),
        "code_max": max(hist),
        "distinct_codes": len(hist),
        "floor_fraction": hist.get(0, 0) / n,
        "top_code": top_code,
        "top_code_fraction": top_count / n,
        "ge20dbz_fraction": ge20 / n,
    }


def dbz(code: int) -> float:
    return (PINNED_R + code * 2.0 ** PINNED_E) / 10.0 ** PINNED_D


# --------------------------------------------------------------------------
# .idx handling
# --------------------------------------------------------------------------

def read_idx(idx_file: str, date: str) -> list[list[str]]:
    lines = [l for l in Path(idx_file).read_text(encoding="ascii").splitlines() if l.strip()]
    need(len(lines) >= 100, f"idx has only {len(lines)} lines")
    rows = []
    prev = -1
    for line in lines:
        parts = line.split(":")
        need(len(parts) >= 7, f"malformed idx line {line!r}")
        need(parts[2] == f"d={date}00", f"idx reference {parts[2]!r} != d={date}00")
        off = int(parts[1])
        # sub-messages (e.g. '15.1' UGRD / '15.2' VGRD) share one offset
        need(off >= prev, "idx offsets decreasing")
        prev = off
        rows.append(parts)
    return rows


def refc_range(idx_file: str, date: str) -> tuple[int, int]:
    rows = read_idx(idx_file, date)
    hits = [k for k, r in enumerate(rows) if tuple(r[3:6]) == IDX_LABEL]
    need(len(hits) == 1, f"{len(hits)} REFC entire-atmosphere f01 lines in idx")
    k = hits[0]
    need("." not in rows[k][0], f"REFC is a sub-message ({rows[k][0]})")
    # the REFC message ends where the next distinct offset starts
    nxt = [int(r[1]) for r in rows[k + 1:] if int(r[1]) > int(rows[k][1])]
    need(len(nxt) > 0, "REFC is the last idx message (no end offset)")
    off = int(rows[k][1])
    length = nxt[0] - off
    need(300_000 <= length <= 4_000_000, f"implausible REFC message length {length}")  # bitmap alone is 238,149 B
    return off, length


# --------------------------------------------------------------------------
# Synthetic encoder (test only)
# --------------------------------------------------------------------------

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
        body = [x[i] - 2 * x[i - 1] + x[i - 2] for i in range(2, n)]
    else:
        body = [x[i] - x[i - 1] for i in range(1, n)]
    hmin = min(body) if body else 0
    f = [0] * order + [v - hmin for v in body]
    f = f[:n]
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
        groups.append((r, (max(g) - r).bit_length(), g))
    nbits = max(1, max(r for r, _, _ in groups).bit_length())
    wref = min(w for _, w, _ in groups)
    wbits = (max(w for _, w, _ in groups) - wref).bit_length()
    scaled = [(ln - len_ref) // len_incr for ln in lens[:-1]] + [0]
    for ln in lens[:-1]:
        assert (ln - len_ref) % len_incr == 0 and ln >= len_ref
    lbits = max(scaled).bit_length()
    bits: list[int] = []
    nb = extra_octets * 8
    _put(bits, _sm_encode(x[0], nb), nb)
    if order == 2:
        _put(bits, _sm_encode(x[1] if n > 1 else 0, nb), nb)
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
    rng = random.Random(20261222)
    cases = 0
    for trial in range(40):
        n = rng.choice([3, 7, 64, 513, 2000, 5003])
        kind = trial % 4
        if kind == 0:   # reflectivity-like: floor 0 with echo patches up to ~9500
            x, v, inside = [], 0, False
            for _ in range(n):
                if rng.random() < 0.03:
                    inside = not inside
                v = max(0, min(9500, v + rng.randint(-150, 150))) if inside else 0
                if inside and v == 0:
                    v = rng.randint(1000, 4000)
                x.append(v)
        elif kind == 1:  # white noise across most of uint16
            x = [rng.randint(0, 65535) for _ in range(n)]
        elif kind == 2:  # constant (all groups width 0)
            x = [rng.randint(0, 900)] * n
        else:            # ramp + noise
            x = [min(65535, max(0, i * rng.randint(0, 3) + rng.randint(0, 40))) for i in range(n)]
        order = 2 if trial % 5 else 1
        extra = 2 if trial % 3 else rng.choice([1, 3, 4])
        len_ref = rng.randint(1, 9)
        len_incr = rng.choice([1, 1, 2, 3])
        try:
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        except OverflowError:
            extra = 4
            p, s7 = encode_drs53(x, order, extra, len_ref, len_incr, rng)
        got, _ = decode_drs53(p, s7, n)
        need(list(got) == x, f"selftest round-trip failed (trial {trial}, n {n}, kind {kind})")
        cases += 1
    for w in (1, 3, 7, 10, 13, 15, 16, 17):
        vals = [rng.randrange(1 << w) for _ in range(1500)]
        bits: list[int] = []
        for v in vals:
            _put(bits, v, w)
        blob = b"\xab" + _to_bytes(bits)
        need(unpack_fixed(blob, 1, len(vals), w) == vals, f"unpack_fixed width {w} failed")
    need(sm(0x8005, 16) == -5 and sm(0x0005, 16) == 5 and sm(0x80, 8) == 0, "sign-magnitude failed")
    # synthetic full-size bitmap with 76 masked points
    masked = sorted(rng.sample(range(NPTS), NPTS - NDATA))
    big = (1 << NPTS) - 1
    for k in masked:
        big ^= 1 << (NPTS - 1 - k)
    bm = (big << (BITMAP_BYTES * 8 - NPTS)).to_bytes(BITMAP_BYTES, "big")
    s6 = struct.pack(">IBB", 6 + BITMAP_BYTES, 6, 0) + bm
    got_bm, present = bitmap_present(s6)
    need(present == NDATA, f"synthetic bitmap present {present} != {NDATA}")
    need([r * NX + c for r, c in masked_points(got_bm)] == masked, "masked point positions wrong")
    print(f"selftest ok: {cases} template-5.3 round trips, fixed-width unpacker, sign-magnitude, "
          f"synthetic {NPTS}-point bitmap with {NPTS - NDATA} masked points")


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
    need(len(rows) >= 1, "empty plan")
    need([r[0] for r in rows] == sorted({r[0] for r in rows}), "plan dates not unique and sorted")
    return rows


def check(grib_file: str, date: str) -> None:
    p = parse_message(Path(grib_file).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({k: p[k] for k in ("R", "E", "D", "nbits", "ngroups", "width_bits", "len_bits", "len_ref",
                                 "len_incr", "last_len", "extra_octets", "h1", "h2", "hmin", "bitmap_sha256")})
    st["dbz_max"] = round(dbz(st["code_max"]), 2)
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
    bitmap_ref = None
    for date, off, length, sha in plan:
        src = dl / "grib" / f"{date}.grib2"
        need(src.is_file(), f"missing {src}; run download.sh")
        buf = src.read_bytes()
        need(len(buf) == length, f"{date}: message length {len(buf)} != pinned {length}")
        got_sha = hashlib.sha256(buf).hexdigest()
        if sha != "-":
            need(got_sha == sha, f"{date}: message sha256 {got_sha} != pinned {sha}")
        p = parse_message(buf, date)
        if bitmap_ref is None:
            bitmap_ref = p["bitmap_sha256"]
        need(p["bitmap_sha256"] == bitmap_ref, f"{date}: bitmap differs from the first message")
        codes = p["codes"]
        st = field_stats(codes)
        need(st["code_max"] > st["code_min"], f"{date}: constant field")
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
            "sample_layout": "bitmap-present grid points in GRIB scan order (scan mode 0x40, 1059 rows x 1799 columns, 76 masked points omitted)",
            "reference_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T00:00:00Z",
            "valid_time_utc": f"{date[:4]}-{date[4:6]}-{date[6:]}T01:00:00Z",
            "forecast_hour": 1,
            "physical_value_formula": "dBZ = (R + X * 2**E) / 10**D = (X - 2000) / 100",
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_group_reference_bits": p["nbits"],
            "grib_number_of_groups": p["ngroups"],
            "grib_bitmap_sha256": p["bitmap_sha256"],
            "min": st["code_min"],
            "max": st["code_max"],
            "distinct_codes": st["distinct_codes"],
            "floor_fraction": round(st["floor_fraction"], 6),
            "top_code_fraction": round(st["top_code_fraction"], 6),
            "ge20dbz_fraction": round(st["ge20dbz_fraction"], 6),
            "dbz_max": round(dbz(st["code_max"]), 2),
            "source_url": message_url(date),
            "source_byte_offset": off,
            "source_byte_length": length,
            "source_message_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        print(f"{date} nbits={p['nbits']} groups={p['ngroups']} max={st['code_max']} ({row['dbz_max']} dBZ) "
              f"distinct={st['distinct_codes']} floor={st['floor_fraction']:.4f} ge20dBZ={st['ge20dbz_fraction']:.4f}",
              flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["valid_time_utc", "grib_group_reference_bits", "grib_number_of_groups", "min", "max", "dbz_max",
                "distinct_codes", "floor_fraction", "ge20dbz_fraction", "source_byte_length", "source_message_sha256"]
        fh.write("\t".join(cols) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    floors = sorted(r["floor_fraction"] for r in rows)
    over = sum(1 for f in floors if f >= 0.80)
    print(f"built samples={len(rows)} bytes={total} values={sum(r['value_count'] for r in rows)} "
          f"floor_fraction min/median/max={floors[0]:.4f}/{floors[len(floors) // 2]:.4f}/{floors[-1]:.4f} "
          f"samples_with_floor>=0.80={over}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
    elif len(argv) == 4 and argv[1] == "hdr":
        print(json.dumps(header_info(Path(argv[2]).read_bytes(), argv[3]), sort_keys=True))
    elif len(argv) == 4 and argv[1] == "pick-idx":
        off, length = refc_range(argv[2], argv[3])
        print(off, length)
    elif len(argv) == 6 and argv[1] == "check-idx":
        off, length = refc_range(argv[2], argv[3])
        need((off, length) == (int(argv[4]), int(argv[5])),
             f"idx REFC range {off}+{length} != pinned {argv[4]}+{argv[5]} (upstream file changed)")
    elif len(argv) == 4 and argv[1] == "check":
        check(argv[2], argv[3])
    elif len(argv) == 3 and argv[1] == "masked":
        secs = walk_sections(Path(argv[2]).read_bytes(), complete=True)
        bm, _ = bitmap_present(secs[6])
        print(json.dumps(masked_points(bm)))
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
