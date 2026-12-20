#!/usr/bin/env python3
"""Pure-stdlib reader for the first bulletin (YKUB01) of NOAA NDFD CONUS
significant-wave-height YKUZ98 files (s3://noaa-ndfd-pds/wmo/waveh/).

File layout (WMO/AWIPS framing, every NDFD wmo/ file):
    "****" + 10-digit file length + "****\\n"            19 bytes
    "YKUZ98 KWBN DDHHMM\\r\\r\\n"                          21 bytes
    "****" + 10-digit bulletin length + "****\\n"         19 bytes
    "YKUB01 KWBN DDHHMM\\r\\r\\n"                          21 bytes
    GRIB2 message (bulletin length - 21 bytes)
    "****...****\\nYKUB02 ..." next bulletin, and so on (48 bulletins)
Only the 80-byte prefix plus the first GRIB2 message are fetched.

Subcommands
  selftest
      Round-trip synthetic fields with interleaved missing values through a
      test-only template-5.2/5.3 encoder (primary missing-value management)
      and the decoder below.
  header <file> <yyyymmdd>
      Parse the WMO framing and GRIB2 sections 0-6 of a partial (>= 1 KB)
      fetch, assert the pinned layout, print one TSV line:
      prefix_len  grib_len  ref_time  forecast_minutes  drs_template
  check <file> <yyyymmdd>
      Fully decode one truncated bulletin; print stats JSON.
  build <data_root> <dataset_id> <sources.tsv>
      Decode every downloaded bulletin into one uint8 code sample (missing ->
      255) and write the sample index and per-field stats.

Everything the recipe depends on is asserted; any deviation is fatal.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_ndfd_conus_marine_wave_height_decimetre_u8"
SERIES_ID = "wave_height_dm_u8"
NX, NY = 2145, 1377
NPTS = NX * NY  # 2,953,665
MISSING_CODE = 255
BUCKET = "https://noaa-ndfd-pds.s3.amazonaws.com"
PREFIX_LEN = 80

# Section 3 of every NDFD CONUS 2.5 km message (template 3.30 Lambert conformal,
# 2145 x 1377, La1 20.191999 N, Lo1 238.445999 E, LaD = Latin1 = Latin2 = 25 N,
# LoV 265 E, Dx = Dy = 2539.703 m, scan mode 0x50). Pinned byte for byte.
S3_HEX = ("000000510300002d11c10000001e01000061378000000000000000000000000008610000"
          "056101341aff0e3665af00017d78400fcb94400026c0b70026c0b70050017d7840017d78"
          "40855d4a8000000000")
# Section 4 of the YKUB01 bulletin: product template 4.0, discipline-10 category 0
# parameter 5 (significant height of combined wind waves and swell), generating
# process type 2 (forecast), time unit minute, forecast time 30 min, surface 1.
S4_HEX = "000000220400000000000502000000ffff000000001e010000000000ff81ffffffff"

WMO_RE = re.compile(
    rb"\*\*\*\*(\d{10})\*\*\*\*\n(YKUZ98) (KWBN) (\d{6})\r\r\n"
    rb"\*\*\*\*(\d{10})\*\*\*\*\n(YKUB01) (KWBN) (\d{6})\r\r\n")


class GribError(ValueError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GribError(msg)


def sm(raw: int, nbits: int) -> int:
    """GRIB2 sign-magnitude integer of nbits total bits."""
    top = 1 << (nbits - 1)
    return -(raw & (top - 1)) if raw & top else raw


def key_url(key: str) -> str:
    return f"{BUCKET}/{key}"


# --------------------------------------------------------------------------
# Template 5.2 / 5.3 decoding with primary missing-value management
# --------------------------------------------------------------------------

def unpack_fixed(data: bytes, byte_pos: int, count: int, width: int) -> list[int]:
    """count unsigned big-endian MSB-first values of `width` bits from byte_pos."""
    if width == 0:
        return [0] * count
    out: list[int] = []
    mask = (1 << width) - 1
    chunk_vals = 512  # 512 * width bits is a whole number of bytes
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


def decode_drs5x(p: dict, s7: bytes, npts: int) -> tuple[bytes, dict]:
    """Decode section 7 (template 5.2 or 5.3, missing management 0 or 1) into
    uint8 codes X (R=0, E=0 so X is the stored integer), missing -> 255.

    Follows WMO GRIB2 / NCEP g2clib comunpack: in a group of width w > 0 a packed
    value of 2^w - 1 is the primary missing value; a width-0 group whose reference
    equals 2^nbits - 1 is entirely missing. Spatial differencing (5.3) runs over the
    non-missing values only (h1/h2 are the first non-missing values)."""
    tmpl = p["template"]
    mm = p["missing_mgmt"]
    need(tmpl in (2, 3), f"template 5.{tmpl} unsupported")
    need(mm in (0, 1), f"missing value management {mm} unsupported")
    data = memoryview(s7)[5:].tobytes()
    pos = 0
    h1 = h2 = hmin = 0
    order = 0
    if tmpl == 3:
        order = p["order"]
        nb = p["extra_octets"]
        need(order in (1, 2), f"spatial differencing order {order} unsupported")
        need(1 <= nb <= 4, f"extra descriptor octets {nb}")
        h1 = sm(int.from_bytes(data[0:nb], "big"), nb * 8)
        pos += nb
        if order == 2:
            h2 = sm(int.from_bytes(data[pos:pos + nb], "big"), nb * 8)
            pos += nb
        hmin = sm(int.from_bytes(data[pos:pos + nb], "big"), nb * 8)
        pos += nb
    ng = p["ngroups"]
    nbits = p["nbits"]
    need(ng >= 1, "no groups")
    need(1 <= nbits <= 30, f"group reference bits {nbits}")
    refs = unpack_fixed(data, pos, ng, nbits)
    pos += (ng * nbits + 7) // 8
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
    need(max(widths) <= 30, f"group width {max(widths)} too large")
    total_bits = sum(w * l for w, l in zip(widths, lens))
    end = pos + (total_bits + 7) // 8
    need(end <= len(data), f"section 7 too short: need {end} have {len(data)}")
    need(len(data) - end < 8, f"unexplained trailing bytes in section 7 ({len(data) - end})")

    # vals: reference + packed value for present points, -1 for missing points
    vals: list[int] = []
    ext = vals.extend
    bitpos = pos * 8
    ref_missing = (1 << nbits) - 1
    nmiss_groups = 0
    for ref, w, ln in zip(refs, widths, lens):
        if w == 0:
            if mm == 1 and ref == ref_missing:
                ext([-1] * ln)
                nmiss_groups += 1
            else:
                ext([ref] * ln)
            continue
        nbit = w * ln
        b0 = bitpos >> 3
        b1 = (bitpos + nbit + 7) >> 3
        big = int.from_bytes(data[b0:b1], "big")
        big >>= (b1 * 8 - bitpos - nbit)
        mask = (1 << w) - 1
        raw = [(big >> (w * (ln - 1 - i))) & mask for i in range(ln)]
        if mm == 1:
            ext([-1 if v == mask else ref + v for v in raw])
        else:
            ext([ref + v for v in raw])
        bitpos += nbit
    need(len(vals) == npts, f"unpacked {len(vals)} values != {npts}")

    present = [v for v in vals if v >= 0]
    npresent = len(present)
    need(npresent >= max(order, 1), f"only {npresent} non-missing values")
    if order == 2:
        present[0] = h1
        present[1] = h2
        a, b = h1, h2
        for i in range(2, npresent):
            c = present[i] + hmin + 2 * b - a
            present[i] = c
            a, b = b, c
    elif order == 1:
        present[0] = h1
        b = h1
        for i in range(1, npresent):
            b = present[i] + hmin + b
            present[i] = b
    lo, hi = min(present), max(present)
    need(lo >= 0 and hi < MISSING_CODE,
         f"decoded codes outside 0..{MISSING_CODE - 1}: min {lo} max {hi}")
    it = iter(present)
    out = bytes(MISSING_CODE if v < 0 else next(it) for v in vals)
    return out, {"h1": h1, "h2": h2, "hmin": hmin, "total_packed_bits": total_bits,
                 "missing_count": npts - npresent, "all_missing_groups": nmiss_groups}


def parse_s5(s5: bytes) -> dict:
    need(len(s5) >= 47, f"section5 length {len(s5)} < 47")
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
        "missing_primary": struct.unpack(">f", s5[23:27])[0],
        "ngroups": struct.unpack(">I", s5[31:35])[0],
        "width_ref": s5[35],
        "width_bits": s5[36],
        "len_ref": struct.unpack(">I", s5[37:41])[0],
        "len_incr": s5[41],
        "last_len": struct.unpack(">I", s5[42:46])[0],
        "len_bits": s5[46],
        "order": 0,
        "extra_octets": 0,
    }
    if tmpl5 == 3:
        need(len(s5) == 49, f"template 5.3 section5 length {len(s5)} != 49")
        p["order"] = s5[47]
        p["extra_octets"] = s5[48]
    else:
        need(len(s5) == 47, f"template 5.{tmpl5} section5 length {len(s5)} != 47")
    return p


# --------------------------------------------------------------------------
# WMO framing and GRIB2 sections with the pinned layout
# --------------------------------------------------------------------------

def parse_wmo(buf: bytes, date: str) -> dict:
    m = WMO_RE.match(buf[:PREFIX_LEN])
    need(m is not None and m.end() == PREFIX_LEN,
         f"WMO/AWIPS framing is not YKUZ98 KWBN + YKUB01 KWBN: {buf[:PREFIX_LEN]!r}")
    file_len, _, _, outer_dhm, bull_len, _, _, inner_dhm = m.groups()
    need(outer_dhm[:2].decode() == date[6:8], f"outer header day {outer_dhm!r} != {date}")
    need(buf[PREFIX_LEN:PREFIX_LEN + 4] == b"GRIB", "no GRIB message after the 80-byte prefix")
    need(len(buf) >= PREFIX_LEN + 16, "prefix too short for GRIB section 0")
    grib_len = struct.unpack(">Q", buf[PREFIX_LEN + 8:PREFIX_LEN + 16])[0]
    need(int(bull_len) == grib_len + 21, f"bulletin length {int(bull_len)} != GRIB length {grib_len} + 21")
    need(100_000 <= grib_len <= 2_000_000, f"implausible GRIB length {grib_len}")
    return {"file_len": int(file_len), "outer_ddhhmm": outer_dhm.decode(),
            "inner_ddhhmm": inner_dhm.decode(), "grib_len": grib_len,
            "prefix_len": PREFIX_LEN + grib_len}


def walk_sections(m: bytes, partial: bool) -> dict[int, bytes]:
    need(m[:4] == b"GRIB", "missing GRIB magic")
    need(m[7] == 2, f"edition {m[7]} != 2")
    need(m[6] == 10, f"discipline {m[6]} != 10 (oceanographic)")
    total = struct.unpack(">Q", m[8:16])[0]
    if not partial:
        need(total == len(m), f"section0 total length {total} != {len(m)}")
        need(m[-4:] == b"7777", "missing 7777 end marker")
    sections: dict[int, bytes] = {}
    order: list[int] = []
    pos = 16
    limit = total - 4
    while pos < limit:
        if partial and pos + 5 > len(m):
            break
        length, num = struct.unpack(">IB", m[pos:pos + 5])
        need(length >= 5 and pos + length <= limit, f"bad section {num} length {length}")
        need(num not in sections, f"repeated section {num} (multi-field message)")
        order.append(num)
        if partial and pos + length > len(m):
            break
        sections[num] = m[pos:pos + length]
        pos += length
    if not partial:
        need(pos == limit, "sections do not end at 7777")
        need(order == [1, 3, 4, 5, 6, 7], f"unexpected section order {order}")
    else:
        need(order[:6] == [1, 3, 4, 5, 6, 7][:len(order)], f"unexpected section order {order}")
        need(all(k in sections for k in (1, 3, 4, 5, 6)), "partial fetch does not cover sections 1-6")
    return sections


def check_layout(sections: dict[int, bytes], date: str) -> dict:
    s1 = sections[1]
    need(len(s1) == 21, f"section1 length {len(s1)} != 21")
    centre, subcentre = struct.unpack(">HH", s1[5:9])
    need(centre == 8 and subcentre == 65535, f"centre/subcentre {centre}/{subcentre} != 8/65535 (NWS TG)")
    need(s1[11] == 1, f"significance of reference time {s1[11]} != 1")
    year = struct.unpack(">H", s1[12:14])[0]
    ref_date = f"{year:04d}{s1[14]:02d}{s1[15]:02d}"
    need(ref_date == date, f"reference date {ref_date} != {date}")
    need(s1[20] == 1, f"type of data {s1[20]} != 1 (forecast)")
    ref_time = f"{ref_date}T{s1[16]:02d}{s1[17]:02d}{s1[18]:02d}"
    need(sections[3].hex() == S3_HEX, "grid definition (section 3) differs from the pinned NDFD CONUS 2.5 km grid")
    s4 = sections[4]
    need(s4.hex() == S4_HEX, f"product definition (section 4) differs from pinned waveh first projection: {s4.hex()}")
    p = parse_s5(sections[5])
    need(p["template"] in (2, 3), f"data representation template 5.{p['template']} not in (5.2, 5.3)")
    need(p["npts"] == NPTS, f"section5 points {p['npts']} != {NPTS}")
    need(p["R"] == 0.0, f"reference value R {p['R']!r} != 0.0")
    need(p["E"] == 0, f"binary scale E {p['E']} != 0")
    need(p["D"] == 1, f"decimal scale D {p['D']} != 1")
    need(p["orig_type"] == 0, f"original field type {p['orig_type']} != 0")
    need(p["split_method"] == 1, f"group splitting method {p['split_method']} != 1")
    need(p["missing_mgmt"] == 1, f"missing value management {p['missing_mgmt']} != 1")
    need(p["missing_primary"] == 9999.0, f"primary missing substitute {p['missing_primary']} != 9999")
    need(p["len_incr"] >= 1, "group length increment 0")
    if p["template"] == 3:
        need(p["order"] in (1, 2), f"spatial differencing order {p['order']}")
        need(p["extra_octets"] in (1, 2, 3, 4), f"extra descriptor octets {p['extra_octets']}")
    s6 = sections[6]
    need(len(s6) == 6 and s6[5] == 255, "bitmap indicator != 255 (a bitmap is present)")
    p["ref_time"] = ref_time
    p["forecast_minutes"] = struct.unpack(">I", s4[18:22])[0]
    return p


def parse_bulletin(buf: bytes, date: str) -> dict:
    w = parse_wmo(buf, date)
    need(len(buf) == w["prefix_len"], f"file length {len(buf)} != 80 + GRIB length {w['grib_len']}")
    m = buf[PREFIX_LEN:]
    sections = walk_sections(m, partial=False)
    p = check_layout(sections, date)
    codes, extra = decode_drs5x(p, sections[7], NPTS)
    p.update(extra)
    p.update(w)
    p["codes"] = codes
    return p


def parse_header(buf: bytes, date: str) -> dict:
    w = parse_wmo(buf, date)
    sections = walk_sections(buf[PREFIX_LEN:], partial=True)
    p = check_layout(sections, date)
    p.update(w)
    return p


def field_stats(codes: bytes) -> dict:
    hist = [0] * 256
    for v in codes:
        hist[v] += 1
    n = len(codes)
    valid = [(c, k) for c, k in enumerate(hist) if k and c != MISSING_CODE]
    nvalid = n - hist[MISSING_CODE]
    top_valid = max(valid, key=lambda ck: ck[1]) if valid else (None, 0)
    return {
        "missing_fraction": hist[MISSING_CODE] / n,
        "valid_count": nvalid,
        "valid_min": min(c for c, _ in valid) if valid else None,
        "valid_max": max(c for c, _ in valid) if valid else None,
        "distinct_valid_codes": len(valid),
        "top_valid_code": top_valid[0],
        "top_valid_fraction_of_valid": (top_valid[1] / nvalid) if nvalid else 0.0,
        "top_code_fraction": max(hist) / n,
    }


# --------------------------------------------------------------------------
# Synthetic encoder (test only)
# --------------------------------------------------------------------------

def _bits(v: int) -> int:
    return v.bit_length()


def _put(bits: list, value: int, width: int) -> None:
    for i in range(width - 1, -1, -1):
        bits.append((value >> i) & 1)


def _to_bytes(bits: list) -> bytes:
    while len(bits) % 8:
        bits.append(0)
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


def encode_drs5x(x: list, tmpl: int, order: int, extra_octets: int, len_ref: int, len_incr: int,
                 rng: random.Random) -> tuple[dict, bytes]:
    """Test-only template-5.2/5.3 encoder with primary missing values (None in x)."""
    n = len(x)
    present = [v for v in x if v is not None]
    hmin = 0
    if tmpl == 3:
        if order == 2:
            body = [present[i] - 2 * present[i - 1] + present[i - 2] for i in range(2, len(present))]
        else:
            body = [present[i] - present[i - 1] for i in range(1, len(present))]
        hmin = min(body) if body else 0
        f_present = [0] * order + [v - hmin for v in body]
    else:
        f_present = list(present)
    it = iter(f_present)
    f = [None if v is None else next(it) for v in x]
    lens, left = [], n
    while left > 0:
        ln = len_ref + rng.randint(0, 6) * len_incr
        if ln >= left or rng.random() < 0.02:
            ln = left
        lens.append(ln)
        left -= ln
    groups, pos = [], 0
    for ln in lens:
        g = f[pos:pos + ln]
        pos += ln
        pv = [v for v in g if v is not None]
        if not pv:
            groups.append(("allmiss", 0, g))
            continue
        r = min(pv)
        rng_ = max(pv) - r
        has_miss = len(pv) < len(g)
        if rng_ == 0 and not has_miss:
            w = 0
        else:
            w = max(1, _bits(rng_ + 1))  # all-ones reserved for missing
        groups.append((r, w, g))
    max_ref = max([r for r, _, _ in groups if r != "allmiss"] + [0])
    nbits = max(1, _bits(max_ref + 1))  # 2^nbits - 1 reserved for all-missing groups
    allmiss_ref = (1 << nbits) - 1
    groups = [(allmiss_ref, 0, g) if r == "allmiss" else (r, w, g) for r, w, g in groups]
    wref = min(w for _, w, _ in groups)
    wbits = _bits(max(w for _, w, _ in groups) - wref)
    for ln in lens[:-1]:
        assert (ln - len_ref) % len_incr == 0 and ln >= len_ref
    scaled = [(ln - len_ref) // len_incr for ln in lens[:-1]] + [0]
    lbits = _bits(max(scaled))
    bits: list[int] = []
    if tmpl == 3:
        nb = extra_octets * 8
        _put(bits, _sm_encode(present[0], nb), nb)
        if order == 2:
            _put(bits, _sm_encode(present[1], nb), nb)
        _put(bits, _sm_encode(hmin, nb), nb)
    for r, _, _ in groups:
        _put(bits, r, nbits)
    while len(bits) % 8:
        bits.append(0)
    for _, w, _ in groups:
        _put(bits, w - wref, wbits)
    while len(bits) % 8:
        bits.append(0)
    for s in scaled:
        _put(bits, s, lbits)
    while len(bits) % 8:
        bits.append(0)
    for r, w, g in groups:
        if w == 0:
            continue
        for v in g:
            _put(bits, (1 << w) - 1 if v is None else v - r, w)
    payload = _to_bytes(bits)
    s7 = struct.pack(">IB", 5 + len(payload), 7) + payload
    p = {"template": tmpl, "missing_mgmt": 1, "order": order if tmpl == 3 else 0,
         "extra_octets": extra_octets if tmpl == 3 else 0, "ngroups": len(groups), "nbits": nbits,
         "width_ref": wref, "width_bits": wbits, "len_ref": len_ref, "len_incr": len_incr,
         "last_len": lens[-1], "len_bits": lbits}
    return p, s7


def synthetic_field(rng: random.Random, n: int, kind: int) -> list:
    """Marine-like field: piecewise-constant runs on a 3-dm lattice with land gaps."""
    x: list = []
    v = rng.randint(0, 30)
    land = rng.random() < 0.5
    while len(x) < n:
        run = rng.randint(1, 120)
        if kind == 0:     # long missing stretches, lattice values
            if land:
                x.extend([None] * run)
            else:
                v = 3 * rng.randint(0, 20)
                x.extend([v] * run)
            land = not land if rng.random() < 0.6 else land
        elif kind == 1:   # isolated missing points interleaved with noisy values
            for _ in range(run):
                x.append(None if rng.random() < 0.3 else rng.randint(0, 254))
        elif kind == 2:   # no missing at all, smooth
            for _ in range(run):
                v = max(0, min(254, v + rng.randint(-3, 3)))
                x.append(v)
        else:             # mostly missing, few valid points
            for _ in range(run):
                x.append(rng.randint(0, 90) if rng.random() < 0.05 else None)
    x = x[:n]
    if sum(1 for v in x if v is not None) < 3:
        x[0], x[1], x[2] = 12, 15, 9
    return x


def selftest() -> None:
    rng = random.Random(20240115)
    cases = 0
    for trial in range(64):
        n = rng.choice([5, 64, 513, 2000, 6007])
        kind = trial % 4
        x = synthetic_field(rng, n, kind)
        tmpl = 2 if trial % 3 == 0 else 3
        order = 2 if trial % 2 else 1
        extra = rng.choice([1, 2, 2, 4])
        len_ref = rng.randint(1, 9)
        len_incr = rng.choice([1, 1, 2, 3])
        try:
            p, s7 = encode_drs5x(x, tmpl, order, extra, len_ref, len_incr, rng)
        except OverflowError:
            p, s7 = encode_drs5x(x, tmpl, order, 4, len_ref, len_incr, rng)
        got, info = decode_drs5x(p, s7, n)
        want = bytes(MISSING_CODE if v is None else v for v in x)
        need(got == want, f"selftest round-trip failed (trial {trial}, n {n}, kind {kind}, 5.{tmpl})")
        need(info["missing_count"] == sum(1 for v in x if v is None), "selftest missing count wrong")
        cases += 1
    for w in (1, 3, 7, 10, 13, 16, 17):
        vals = [rng.randrange(1 << w) for _ in range(1500)]
        bits: list[int] = []
        for v in vals:
            _put(bits, v, w)
        blob = b"\xab" + _to_bytes(bits)
        need(unpack_fixed(blob, 1, len(vals), w) == vals, f"unpack_fixed width {w} failed")
    need(sm(0x8005, 16) == -5 and sm(0x0005, 16) == 5 and sm(0x80, 8) == 0, "sign-magnitude failed")
    print(f"selftest ok: {cases} template-5.2/5.3 round trips with primary missing values, "
          f"fixed-width unpacker, sign-magnitude")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def read_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text().splitlines()
    need(lines and lines[0].split("\t") == ["date", "key", "prefix_len", "sha256"],
         "sources.tsv header must be date key prefix_len sha256")
    for line in lines[1:]:
        if not line.strip():
            continue
        date, key, plen, sha = line.split("\t")
        need(re.fullmatch(rf"wmo/waveh/{date[:4]}/{date[4:6]}/{date[6:]}/YKUZ98_KWBN_{date}\d{{4}}", key)
             is not None, f"bad key {key} for {date}")
        rows.append({"date": date, "key": key, "prefix_len": int(plen), "sha256": sha})
    dates = [r["date"] for r in rows]
    need(dates == sorted(set(dates)), "sources dates not unique and sorted")
    return rows


def local_name(row: dict) -> str:
    return row["key"].rsplit("/", 1)[1] + ".ykub01"


def header(path: str, date: str) -> None:
    p = parse_header(Path(path).read_bytes(), date)
    print("\t".join(str(v) for v in (p["prefix_len"], p["grib_len"], p["ref_time"],
                                     p["forecast_minutes"], f"5.{p['template']}")))


def check(path: str, date: str) -> None:
    p = parse_bulletin(Path(path).read_bytes(), date)
    st = field_stats(p["codes"])
    st.update({k: p[k] for k in ("template", "order", "extra_octets", "nbits", "ngroups", "width_bits",
                                 "len_bits", "missing_count", "all_missing_groups", "ref_time",
                                 "forecast_minutes", "grib_len")})
    st["date"] = date
    print(json.dumps(st, sort_keys=True))


def build(data_root: str, dataset_id: str, sources_file: str) -> None:
    root = Path(data_root)
    dl = root / "downloads" / dataset_id / "bulletins"
    rows_in = read_sources(Path(sources_file))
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
    for src_row in rows_in:
        date = src_row["date"]
        src = dl / local_name(src_row)
        need(src.is_file(), f"missing {src}; run download.sh")
        buf = src.read_bytes()
        need(len(buf) == src_row["prefix_len"], f"{date}: length {len(buf)} != pinned {src_row['prefix_len']}")
        got_sha = hashlib.sha256(buf).hexdigest()
        if src_row["sha256"] != "-":
            need(got_sha == src_row["sha256"], f"{date}: sha256 {got_sha} != pinned {src_row['sha256']}")
        p = parse_bulletin(buf, date)
        codes = p["codes"]
        st = field_stats(codes)
        need(st["distinct_valid_codes"] >= 3, f"{date}: only {st['distinct_valid_codes']} distinct valid codes")
        need(st["missing_fraction"] < 0.80, f"{date}: missing fraction {st['missing_fraction']:.3f} >= 0.80")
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
            "sample_shape": [NY, NX],
            "sample_axes": ["lambert_y_south_to_north", "lambert_x_boustrophedon_grib_scan_0x50"],
            "missing_code": MISSING_CODE,
            "reference_time_utc": p["ref_time"],
            "forecast_minutes": p["forecast_minutes"],
            "physical_value_formula": "significant_wave_height_m = (R + X * 2**E) / 10**D = X / 10 (X != 255)",
            "grib_data_template": f"5.{p['template']}",
            "grib_spatial_differencing_order": p["order"],
            "grib_reference_value_R": p["R"],
            "grib_binary_scale_E": p["E"],
            "grib_decimal_scale_D": p["D"],
            "grib_group_reference_bits": p["nbits"],
            "grib_number_of_groups": p["ngroups"],
            "missing_count": p["missing_count"],
            "missing_fraction": round(st["missing_fraction"], 6),
            "min": st["valid_min"],
            "max": st["valid_max"],
            "distinct_valid_codes": st["distinct_valid_codes"],
            "source_url": key_url(src_row["key"]),
            "source_byte_range": f"0-{src_row['prefix_len'] - 1}",
            "wmo_outer_header": f"YKUZ98 KWBN {p['outer_ddhhmm']}",
            "wmo_bulletin_header": f"YKUB01 KWBN {p['inner_ddhhmm']}",
            "source_prefix_sha256": got_sha,
            "sample_sha256": digest,
        }
        rows.append(row)
        print(f"{date} 5.{p['template']} order={p['order']} nbits={p['nbits']} groups={p['ngroups']} "
              f"missing={st['missing_fraction']:.4f} min={st['valid_min']} max={st['valid_max']} "
              f"distinct={st['distinct_valid_codes']}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "field_stats.tsv", "w") as fh:
        cols = ["reference_time_utc", "grib_data_template", "grib_spatial_differencing_order",
                "grib_group_reference_bits", "grib_number_of_groups", "missing_fraction", "min", "max",
                "distinct_valid_codes", "source_byte_range", "source_prefix_sha256"]
        fh.write("\t".join(cols) + "\n")
        for row in rows:
            fh.write("\t".join(str(row[c]) for c in cols) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"built samples={len(rows)} bytes={total} "
          f"templates={sorted({r['grib_data_template'] for r in rows})} "
          f"max_missing={max(r['missing_fraction'] for r in rows):.4f}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "selftest":
        selftest()
    elif len(argv) == 4 and argv[1] == "header":
        header(argv[2], argv[3])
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
