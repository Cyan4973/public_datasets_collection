#!/usr/bin/env python3
"""Decode OpenType 'gvar' glyph point deltas from TrueType variable fonts.

Pure standard library. Subcommands:

  check-downloads         validate downloaded fonts + OFL texts against the pinned list
  selftest                round-trip a synthetic gvar through the decoder
  build                   decode every pinned font into raw int16 samples + index
  verify                  independently re-decode and check samples, index, stats

Two single-component outputs per font: X (horizontal) deltas and Y (vertical)
deltas. Order inside each: glyph id ascending; for each glyph, its tuple
variations in stored order; for each tuple, the explicitly stored deltas of
that component in stored point-number order. Sparse tuples are NOT
interpolated (no IUP): only stored deltas are emitted. Re-interleaving per tuple
(X block then Y block) recovers the combined stream of the previous recipe
revision (checked in verify against scripts/combined_stream_sha256.tsv).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "google_fonts_ofl_gvar_glyph_deltas_i16"
SERIES_X = "gvar_point_deltas_x_i16"
SERIES_Y = "gvar_point_deltas_y_i16"
SERIES_IDS = (SERIES_X, SERIES_Y)
OLD_COMBINED_SERIES = "gvar_point_deltas_i16"
REQUIRED_UPM = 1000
PHANTOM_POINTS = 4


class GvarError(Exception):
    pass


# ----------------------------------------------------------------------------
# sfnt helpers
# ----------------------------------------------------------------------------

def read_tables(data: bytes) -> dict[str, bytes]:
    if len(data) < 12:
        raise GvarError("file shorter than sfnt header")
    flavor = data[:4]
    if flavor != b"\x00\x01\x00\x00":
        raise GvarError(f"not a TrueType-flavoured sfnt: {flavor!r}")
    num_tables = struct.unpack_from(">H", data, 4)[0]
    if 12 + 16 * num_tables > len(data):
        raise GvarError("table directory truncated")
    tables = {}
    for i in range(num_tables):
        tag, _cs, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if off + length > len(data):
            raise GvarError(f"table {tag!r} out of bounds")
        tables[tag.decode("latin1")] = data[off:off + length]
    for need in ("head", "maxp", "loca", "glyf", "gvar"):
        if need not in tables:
            raise GvarError(f"missing table {need}")
    return tables


def font_header(tables: dict[str, bytes]) -> tuple[int, int, int]:
    head = tables["head"]
    if len(head) < 54 or struct.unpack_from(">I", head, 12)[0] != 0x5F0F3CF5:
        raise GvarError("bad head table / magic")
    upm = struct.unpack_from(">H", head, 18)[0]
    loca_format = struct.unpack_from(">h", head, 50)[0]
    num_glyphs = struct.unpack_from(">H", tables["maxp"], 4)[0]
    return upm, loca_format, num_glyphs


def glyph_point_counts(tables: dict[str, bytes], loca_format: int, num_glyphs: int) -> list[int]:
    """Number of gvar points per glyph: outline points (or component count) + 4 phantoms."""
    loca = tables["loca"]
    glyf = tables["glyf"]
    if loca_format == 0:
        need = 2 * (num_glyphs + 1)
        if len(loca) < need:
            raise GvarError("short loca")
        offs = [2 * v for v in struct.unpack_from(f">{num_glyphs + 1}H", loca, 0)]
    elif loca_format == 1:
        need = 4 * (num_glyphs + 1)
        if len(loca) < need:
            raise GvarError("short loca")
        offs = list(struct.unpack_from(f">{num_glyphs + 1}I", loca, 0))
    else:
        raise GvarError(f"bad indexToLocFormat {loca_format}")
    counts = []
    for g in range(num_glyphs):
        a, b = offs[g], offs[g + 1]
        if b < a or b > len(glyf):
            raise GvarError(f"glyph {g}: bad loca range")
        if b == a:
            counts.append(PHANTOM_POINTS)
            continue
        if b - a < 10:
            raise GvarError(f"glyph {g}: truncated header")
        n_contours = struct.unpack_from(">h", glyf, a)[0]
        if n_contours > 0:
            pos = a + 10 + 2 * (n_contours - 1)
            if pos + 2 > b:
                raise GvarError(f"glyph {g}: truncated endPts")
            counts.append(struct.unpack_from(">H", glyf, pos)[0] + 1 + PHANTOM_POINTS)
        elif n_contours == 0:
            counts.append(PHANTOM_POINTS)
        else:
            pos = a + 10
            ncomp = 0
            while True:
                if pos + 4 > b:
                    raise GvarError(f"glyph {g}: truncated component")
                flags = struct.unpack_from(">H", glyf, pos)[0]
                pos += 4
                pos += 4 if flags & 0x0001 else 2  # ARG_1_AND_2_ARE_WORDS
                if flags & 0x0008:  # WE_HAVE_A_SCALE
                    pos += 2
                elif flags & 0x0040:  # WE_HAVE_AN_X_AND_Y_SCALE
                    pos += 4
                elif flags & 0x0080:  # WE_HAVE_A_TWO_BY_TWO
                    pos += 8
                ncomp += 1
                if not flags & 0x0020:  # MORE_COMPONENTS
                    break
            if pos > b:
                raise GvarError(f"glyph {g}: component overrun")
            counts.append(ncomp + PHANTOM_POINTS)
    return counts


# ----------------------------------------------------------------------------
# gvar decoding
# ----------------------------------------------------------------------------

def read_packed_points(buf: bytes, pos: int, end: int, num_points: int) -> tuple[list[int] | None, int]:
    """Return (point list or None for 'all points', new position)."""
    if pos >= end:
        raise GvarError("packed points: no count byte")
    count = buf[pos]
    pos += 1
    if count & 0x80:
        if pos >= end:
            raise GvarError("packed points: truncated count")
        count = ((count & 0x7F) << 8) | buf[pos]
        pos += 1
    if count == 0:
        return None, pos
    points = []
    last = 0
    while len(points) < count:
        if pos >= end:
            raise GvarError("packed points: truncated run header")
        ctrl = buf[pos]
        pos += 1
        run = (ctrl & 0x7F) + 1
        if len(points) + run > count:
            raise GvarError("packed points: run exceeds count")
        if ctrl & 0x80:
            if pos + 2 * run > end:
                raise GvarError("packed points: truncated word run")
            vals = struct.unpack_from(f">{run}H", buf, pos)
            pos += 2 * run
        else:
            if pos + run > end:
                raise GvarError("packed points: truncated byte run")
            vals = buf[pos:pos + run]
            pos += run
        for v in vals:
            last += v
            points.append(last)
    for p in points:
        if p >= num_points:
            raise GvarError(f"point number {p} >= point count {num_points}")
    return points, pos


def read_packed_deltas(buf: bytes, pos: int, end: int, count: int, out: list[int], stats: dict) -> int:
    got = 0
    while got < count:
        if pos >= end:
            raise GvarError("packed deltas: truncated run header")
        ctrl = buf[pos]
        pos += 1
        run = (ctrl & 0x3F) + 1
        if got + run > count:
            raise GvarError("packed deltas: run exceeds count")
        kind = ctrl & 0xC0
        if kind == 0x80:
            out.extend([0] * run)
            stats["zero_runs"] += 1
        elif kind == 0x40:
            if pos + 2 * run > end:
                raise GvarError("packed deltas: truncated word run")
            out.extend(struct.unpack_from(f">{run}h", buf, pos))
            pos += 2 * run
            stats["word_runs"] += 1
        elif kind == 0x00:
            if pos + run > end:
                raise GvarError("packed deltas: truncated byte run")
            out.extend(struct.unpack_from(f">{run}b", buf, pos))
            pos += run
            stats["byte_runs"] += 1
        else:
            raise GvarError("packed deltas: DELTAS_ARE_LONGS (32-bit) run not allowed in gvar int16 stream")
        got += run
    return pos


def decode_gvar(tables: dict[str, bytes], point_counts: list[int], glyph_keys: list | None = None,
                tuple_lengths: list | None = None) -> tuple[array, array, dict]:
    """Return (x_values, y_values, stats). tuple_lengths, if given, receives each tuple's block length n."""
    gvar = tables["gvar"]
    if len(gvar) < 20:
        raise GvarError("short gvar header")
    major, minor, axis_count, shared_count, shared_off, glyph_count, flags, data_off = struct.unpack_from(
        ">HHHHIHHI", gvar, 0)
    if major != 1:
        raise GvarError(f"unsupported gvar version {major}.{minor}")
    if glyph_count != len(point_counts):
        raise GvarError(f"gvar glyphCount {glyph_count} != maxp numGlyphs {len(point_counts)}")
    if axis_count < 1:
        raise GvarError("gvar axisCount 0")
    if shared_off + 2 * axis_count * shared_count > len(gvar):
        raise GvarError("shared tuples out of bounds")
    if flags & 1:
        offs = list(struct.unpack_from(f">{glyph_count + 1}I", gvar, 20))
    else:
        offs = [2 * v for v in struct.unpack_from(f">{glyph_count + 1}H", gvar, 20)]
    out: list[int] = []  # combined X-block/Y-block stream, split into components at the end
    lengths: list[int] = []
    stats = {
        "axis_count": axis_count,
        "shared_tuple_count": shared_count,
        "glyph_count": glyph_count,
        "glyphs_with_variations": 0,
        "tuples": 0,
        "embedded_peak_tuples": 0,
        "intermediate_tuples": 0,
        "shared_point_glyphs": 0,
        "private_point_tuples": 0,
        "sparse_tuples": 0,
        "all_point_tuples": 0,
        "zero_runs": 0,
        "byte_runs": 0,
        "word_runs": 0,
        "padding_bytes": 0,
    }
    for g in range(glyph_count):
        start = data_off + offs[g]
        stop = data_off + offs[g + 1]
        if stop < start or stop > len(gvar):
            raise GvarError(f"glyph {g}: bad gvar offset range")
        if stop == start:
            continue
        if stop - start < 4:
            raise GvarError(f"glyph {g}: truncated GlyphVariationData")
        stats["glyphs_with_variations"] += 1
        npts = point_counts[g]
        tvc, sdo = struct.unpack_from(">HH", gvar, start)
        ntuples = tvc & 0x0FFF
        if tvc & 0x7000:
            raise GvarError(f"glyph {g}: reserved tupleVariationCount bits set")
        hpos = start + 4
        headers = []
        for _ in range(ntuples):
            if hpos + 4 > stop:
                raise GvarError(f"glyph {g}: truncated tuple header")
            size, tidx = struct.unpack_from(">HH", gvar, hpos)
            hpos += 4
            if tidx & 0x1000:
                raise GvarError(f"glyph {g}: reserved tupleIndex bit set")
            if tidx & 0x8000:
                hpos += 2 * axis_count
                stats["embedded_peak_tuples"] += 1
            elif (tidx & 0x0FFF) >= shared_count:
                raise GvarError(f"glyph {g}: shared tuple index out of range")
            if tidx & 0x4000:
                hpos += 4 * axis_count
                stats["intermediate_tuples"] += 1
            headers.append((size, tidx))
        if hpos > stop:
            raise GvarError(f"glyph {g}: tuple headers overrun")
        dpos = start + sdo
        if dpos < hpos or dpos > stop:
            raise GvarError(f"glyph {g}: bad serialized data offset")
        glyph_hash = hashlib.blake2b(digest_size=12)
        glyph_weight = 0
        shared_points = None
        if tvc & 0x8000:
            stats["shared_point_glyphs"] += 1
            shared_points, dpos = read_packed_points(gvar, dpos, stop, npts)
        for size, tidx in headers:
            tend = dpos + size
            if tend > stop:
                raise GvarError(f"glyph {g}: tuple data overruns glyph data")
            if tidx & 0x2000:
                stats["private_point_tuples"] += 1
                points, dpos = read_packed_points(gvar, dpos, tend, npts)
            else:
                points = shared_points
            n = npts if points is None else len(points)
            if points is None:
                stats["all_point_tuples"] += 1
            else:
                stats["sparse_tuples"] += 1
            base = len(out)
            dpos = read_packed_deltas(gvar, dpos, tend, n, out, stats)  # X
            dpos = read_packed_deltas(gvar, dpos, tend, n, out, stats)  # Y
            if dpos != tend:
                raise GvarError(f"glyph {g}: tuple data not consumed exactly ({tend - dpos} bytes left)")
            stats["tuples"] += 1
            lengths.append(n)
            if glyph_keys is not None:
                # outline-only fingerprint (phantom-point deltas excluded) for near-duplicate detection
                pts = range(npts) if points is None else points
                keep = [(p, out[base + i], out[base + n + i]) for i, p in enumerate(pts) if p < npts - PHANTOM_POINTS]
                glyph_hash.update(struct.pack(">I", len(keep)))
                glyph_hash.update(array("i", [v for t in keep for v in t]).tobytes())
                glyph_weight += 2 * len(keep)
        if glyph_keys is not None and glyph_weight:
            glyph_keys.append((glyph_hash.digest(), glyph_weight))
        pad = stop - dpos
        if pad < 0 or pad > 3 or any(gvar[dpos:stop]):
            raise GvarError(f"glyph {g}: {pad} unexpected trailing bytes after tuple data")
        stats["padding_bytes"] += pad
    xs = array("h")
    ys = array("h")
    pos = 0
    for n in lengths:
        xs.extend(out[pos:pos + n])
        ys.extend(out[pos + n:pos + 2 * n])
        pos += 2 * n
    if pos != len(out) or len(xs) != len(ys):
        raise GvarError("internal: component split did not consume the combined stream")
    if tuple_lengths is not None:
        tuple_lengths.extend(lengths)
    return xs, ys, stats


def decode_font(data: bytes, glyph_keys: list | None = None,
                tuple_lengths: list | None = None) -> tuple[array, array, dict]:
    tables = read_tables(data)
    upm, loca_format, num_glyphs = font_header(tables)
    if upm != REQUIRED_UPM:
        raise GvarError(f"unitsPerEm {upm} != {REQUIRED_UPM}")
    counts = glyph_point_counts(tables, loca_format, num_glyphs)
    xs, ys, stats = decode_gvar(tables, counts, glyph_keys, tuple_lengths)
    stats["units_per_em"] = upm
    stats["num_glyphs"] = num_glyphs
    return xs, ys, stats


def interleave(xs: array, ys: array, lengths: list[int]) -> array:
    """Rebuild the per-tuple X-block/Y-block stream from the two components."""
    out = array("h")
    pos = 0
    for n in lengths:
        out.extend(xs[pos:pos + n])
        out.extend(ys[pos:pos + n])
        pos += n
    if pos != len(xs) or pos != len(ys):
        raise GvarError("interleave: tuple lengths do not cover the components")
    return out


def value_stats(values: array) -> dict:
    n = len(values)
    if n == 0:
        return {"value_count": 0}
    zeros = 0
    outside_i8 = 0
    distinct = set()
    for v in values:
        if v == 0:
            zeros += 1
        elif v < -128 or v > 127:
            outside_i8 += 1
        distinct.add(v)
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "zero_count": zeros,
        "outside_int8_count": outside_i8,
        "distinct_values": len(distinct),
    }


def to_le_bytes(values: array) -> bytes:
    arr = array("h", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


# ----------------------------------------------------------------------------
# synthetic self-test
# ----------------------------------------------------------------------------

def _enc_points(points: list[int] | None) -> bytes:
    if points is None:
        return b"\x00"
    n = len(points)
    out = bytearray([n]) if n < 128 else bytearray([0x80 | (n >> 8), n & 0xFF])
    diffs = []
    last = 0
    for p in points:
        diffs.append(p - last)
        last = p
    i = 0
    while i < len(diffs):
        words = diffs[i] > 255
        j = i
        while j < len(diffs) and j - i < 128 and (diffs[j] > 255) == words:
            j += 1
        run = diffs[i:j]
        out.append((0x80 if words else 0) | (len(run) - 1))
        out += struct.pack(f">{len(run)}H", *run) if words else bytes(run)
        i = j
    return bytes(out)


def _enc_deltas(vals: list[int]) -> bytes:
    out = bytearray()
    i = 0
    while i < len(vals):
        v = vals[i]
        kind = 0x80 if v == 0 else (0x00 if -128 <= v <= 127 else 0x40)
        j = i
        while j < len(vals) and j - i < 64:
            w = vals[j]
            k = 0x80 if w == 0 else (0x00 if -128 <= w <= 127 else 0x40)
            if k != kind:
                break
            j += 1
        run = vals[i:j]
        out.append(kind | (len(run) - 1))
        if kind == 0x00:
            out += struct.pack(f">{len(run)}b", *run)
        elif kind == 0x40:
            out += struct.pack(f">{len(run)}h", *run)
        i = j
    return bytes(out)


def _build_synthetic_font(seed: int = 7) -> tuple[bytes, list[int], list[int]]:
    import random
    rng = random.Random(seed)
    axis_count = 2
    # glyph 0: empty; glyph 1: simple 2 contours (12 points); glyph 2: composite of 3
    # components; glyph 3: simple 200 points; glyph 4: simple 5 points, no variations
    glyf = bytearray()
    loca = [0]

    def simple(npts: int) -> bytes:
        endpts = [npts // 2 - 1, npts - 1]
        b = struct.pack(">hhhhh", 2, 0, 0, 100, 100) + struct.pack(">HH", *endpts)
        b += struct.pack(">H", 0) + bytes([0x31] * npts)  # on-curve, x/y same
        return b

    def composite(ncomp: int) -> bytes:
        b = struct.pack(">hhhhh", -1, 0, 0, 100, 100)
        for c in range(ncomp):
            flags = 0x0001 | (0x0020 if c < ncomp - 1 else 0) | (0x0008 if c == 1 else 0) | (0x0080 if c == 2 else 0)
            b += struct.pack(">HH", flags, 1) + struct.pack(">hh", 10, -10)
            if flags & 0x0008:
                b += struct.pack(">h", 0x4000)
            if flags & 0x0080:
                b += struct.pack(">hhhh", 0x4000, 0, 0, 0x4000)
        return b

    for gb in (b"", simple(12), composite(3), simple(400), simple(5)):
        glyf += gb
        if len(glyf) % 2:
            glyf += b"\x00"
        loca.append(len(glyf))
    npts = [4, 16, 7, 404, 9]
    exp_x: list[int] = []
    exp_y: list[int] = []
    gdata = []
    for g, n in enumerate(npts):
        if g in (0, 4):
            gdata.append(b"")
            continue
        tuples = []
        use_shared = g == 3
        shared = ([0] + sorted(rng.sample(range(300, n), 80))) if use_shared else None
        specs = [
            (0x0000, None),                       # shared tuple 0, shared/all points
            (0x8000 | 0x2000, sorted(rng.sample(range(n), max(1, n // 3)))),  # embedded, private sparse
            (0x8000 | 0x4000 | 0x2000, None),     # embedded intermediate, private all points
            (0x0001, None),                       # shared tuple 1
        ]
        for tidx, priv in specs:
            if tidx & 0x2000:
                pts = priv
                pdata = _enc_points(priv)
            else:
                pts = shared
                pdata = b""
            cnt = n if pts is None else len(pts)
            xs = [rng.choice([0, 0, 0, rng.randint(-127, 127), rng.randint(-700, 700)]) for _ in range(cnt)]
            ys = [rng.choice([0, rng.randint(-5, 5), rng.randint(-32768, 32767)]) for _ in range(cnt)]
            if cnt > 70:
                xs[0:70] = [0] * 70  # zero run longer than 64
            body = pdata + _enc_deltas(xs) + _enc_deltas(ys)
            hdr = struct.pack(">HH", len(body), tidx)
            if tidx & 0x8000:
                hdr += struct.pack(f">{axis_count}h", 0x4000, -0x4000)
            if tidx & 0x4000:
                hdr += struct.pack(f">{2 * axis_count}h", 0, -0x4000, 0x4000, 0)
            tuples.append((hdr, body))
            exp_x.extend(xs)
            exp_y.extend(ys)
        headers = b"".join(h for h, _ in tuples)
        sp = _enc_points(shared) if use_shared else b""
        tvc = len(tuples) | (0x8000 if use_shared else 0)
        blob = struct.pack(">HH", tvc, 4 + len(headers)) + headers + sp + b"".join(b for _, b in tuples)
        if len(blob) % 2:
            blob += b"\x00"
        gdata.append(blob)
    shared_tuples = struct.pack(f">{2 * axis_count}h", 0x4000, 0, 0, 0x4000)
    nglyph = len(npts)
    hdr_len = 20 + 2 * (nglyph + 1)
    shared_off = hdr_len
    data_off = shared_off + len(shared_tuples)
    offs = [0]
    for b in gdata:
        offs.append(offs[-1] + len(b))
    gvar = struct.pack(">HHHHIHHI", 1, 0, axis_count, 2, shared_off, nglyph, 0, data_off)
    gvar += struct.pack(f">{nglyph + 1}H", *[o // 2 for o in offs]) + shared_tuples + b"".join(gdata)
    head = bytearray(54)
    struct.pack_into(">I", head, 12, 0x5F0F3CF5)
    struct.pack_into(">H", head, 18, 1000)
    struct.pack_into(">h", head, 50, 0)
    maxp = struct.pack(">IH", 0x00010000, nglyph) + bytes(26)
    loca_b = struct.pack(f">{nglyph + 1}H", *[o // 2 for o in loca])
    tabs = {"glyf": bytes(glyf), "gvar": gvar, "head": bytes(head), "loca": loca_b, "maxp": maxp}
    tags = sorted(tabs)
    off = 12 + 16 * len(tags)
    dirb = b""
    body = b""
    for t in tags:
        d = tabs[t]
        dirb += struct.pack(">4sIII", t.encode(), 0, off + len(body), len(d))
        body += d + b"\x00" * ((4 - len(d) % 4) % 4)
    font = struct.pack(">IHHHH", 0x00010000, len(tags), 0, 0, 0) + dirb + body
    return font, exp_x, exp_y


def selftest() -> None:
    for seed in (1, 7, 42):
        font, exp_x, exp_y = _build_synthetic_font(seed)
        lengths: list = []
        xs, ys, stats = decode_font(font, None, lengths)
        if list(xs) != exp_x or list(ys) != exp_y:
            raise SystemExit(f"selftest seed {seed}: decoded X/Y values differ from encoded")
        if len(interleave(xs, ys, lengths)) != len(xs) + len(ys) or sum(lengths) != len(xs):
            raise SystemExit(f"selftest seed {seed}: interleave/tuple lengths inconsistent")
        if stats["tuples"] != 12 or stats["intermediate_tuples"] != 3 or stats["embedded_peak_tuples"] != 6:
            raise SystemExit(f"selftest seed {seed}: unexpected tuple stats {stats}")
        if not (stats["zero_runs"] and stats["byte_runs"] and stats["word_runs"]):
            raise SystemExit(f"selftest seed {seed}: run kinds not all exercised")
        # corruption must be detected: change a tuple size
        bad = bytearray(font)
        idx = bytes(bad).find(b"gvar")
        goff = struct.unpack_from(">I", bad, idx + 8)[0]
        shared_off = struct.unpack_from(">I", bad, goff + 8)[0]
        data_off = struct.unpack_from(">I", bad, goff + 16)[0]
        g1 = goff + data_off + 2 * struct.unpack_from(">H", bad, goff + 20 + 2)[0]
        size = struct.unpack_from(">H", bad, g1 + 4)[0]
        struct.pack_into(">H", bad, g1 + 4, size + 1)
        try:
            decode_font(bytes(bad))
        except GvarError:
            pass
        else:
            raise SystemExit("selftest: corrupted tuple size was not detected")
        del shared_off
    print(f"selftest ok: 3 synthetic fonts, {len(exp_x)}+{len(exp_y)} X+Y values in last; zero/byte/word runs, "
          "shared+private+all points, embedded+intermediate tuples, composite+empty glyphs, corruption detected")


# ----------------------------------------------------------------------------
# pinned list, build, verify
# ----------------------------------------------------------------------------

DUP_SHARE_THRESHOLD = 0.5
MIN_VALUES = 1000


def load_pinned(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    paths = [r["path"] for r in rows]
    if paths != sorted(paths) or len(set(paths)) != len(paths):
        raise SystemExit("pinned font list must be unique and sorted by path")
    return rows


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def cmd_check_downloads(args: argparse.Namespace) -> None:
    """Semantic validation of downloaded payloads; invalid files are deleted so a re-run refetches them."""
    pinned = load_pinned(Path(args.fonts_tsv))
    dl = Path(args.download_dir)
    bad = []
    sums = []
    for rec in pinned:
        fpath = dl / rec["local_name"]
        lpath = dl / (rec["local_name"].rsplit(".", 1)[0] + ".OFL.txt")
        try:
            data = fpath.read_bytes()
            if len(data) != int(rec["size_bytes"]):
                raise GvarError(f"size {len(data)} != {rec['size_bytes']}")
            if git_blob_sha1(data) != rec["git_blob_sha1"]:
                raise GvarError("git blob SHA-1 mismatch")
            tables = read_tables(data)
            upm, _lf, _ng = font_header(tables)
            if upm != int(rec["units_per_em"]) or upm != REQUIRED_UPM:
                raise GvarError(f"unitsPerEm {upm} != {REQUIRED_UPM}")
            if "fvar" not in tables:
                raise GvarError("no fvar table")
            sums.append(f"{hashlib.sha256(data).hexdigest()}  {rec['local_name']}")
        except (OSError, GvarError) as exc:
            bad.append(f"{rec['local_name']}: {exc}")
            fpath.unlink(missing_ok=True)
        try:
            lic = lpath.read_bytes()
            if git_blob_sha1(lic) != rec["ofl_git_blob_sha1"]:
                raise GvarError("OFL.txt git blob SHA-1 mismatch")
            text = lic.decode("utf-8", "replace")
            if "SIL Open Font License" not in text or "Version 1.1" not in text:
                raise GvarError("OFL.txt does not contain the SIL OFL 1.1 text")
            sums.append(f"{hashlib.sha256(lic).hexdigest()}  {lpath.name}")
        except (OSError, GvarError) as exc:
            bad.append(f"{lpath.name}: {exc}")
            lpath.unlink(missing_ok=True)
    (dl / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    if bad:
        for b in bad:
            print(f"INVALID {b}")
        raise SystemExit(f"{len(bad)} invalid downloaded payloads (deleted; re-run download.sh)")
    print(f"validated {len(pinned)} fonts (size, git blob SHA-1, sfnt, unitsPerEm=1000, fvar) and {len(pinned)} OFL.txt")


def select_and_decode(pinned: list[dict], dl: Path):
    """Deterministic pass in pinned (path) order.

    Yields (rec, (xs, ys) or None, stats, tuple_lengths, drop_reason or None). Drops are per font,
    never per component."""
    seen_keys: set[bytes] = set()
    for rec in pinned:
        data = (dl / rec["local_name"]).read_bytes()
        if len(data) != int(rec["size_bytes"]) or git_blob_sha1(data) != rec["git_blob_sha1"]:
            raise SystemExit(f"{rec['local_name']}: size/blob mismatch against pinned list")
        keys: list = []
        lengths: list = []
        try:
            xs, ys, st = decode_font(data, keys, lengths)
        except GvarError as exc:
            yield rec, None, None, None, f"parse_error: {exc}"
            continue
        total_w = sum(w for _k, w in keys)
        dup_w = sum(w for k, w in keys if k in seen_keys)
        share = dup_w / total_w if total_w else 1.0
        st["outline_dup_share"] = round(share, 6)
        # same rule as before the X/Y split: total stored values (X + Y) of the font
        n_total = len(xs) + len(ys)
        if n_total < MIN_VALUES:
            yield rec, (xs, ys), st, lengths, f"degenerate: only {n_total} values"
            continue
        if share >= DUP_SHARE_THRESHOLD:
            yield rec, (xs, ys), st, lengths, f"near_duplicate: {share:.4f} of outline-delta weight already in earlier kept fonts"
            continue
        seen_keys.update(k for k, _w in keys)
        yield rec, (xs, ys), st, lengths, None


def _new_totals() -> dict:
    return {"samples": 0, "total_bytes": 0, "value_count": 0, "zero_count": 0, "outside_int8_count": 0,
            "min": None, "max": None}


def _add_totals(tot: dict, vs: dict, nbytes: int) -> None:
    tot["samples"] += 1
    tot["total_bytes"] += nbytes
    for k in ("value_count", "zero_count", "outside_int8_count"):
        tot[k] += vs[k]
    tot["min"] = vs["min"] if tot["min"] is None else min(tot["min"], vs["min"])
    tot["max"] = vs["max"] if tot["max"] is None else max(tot["max"], vs["max"])


def _finish_totals(tot: dict, counts: list[int]) -> dict:
    counts = sorted(counts)
    return {**tot,
            "zero_share": tot["zero_count"] / max(1, tot["value_count"]),
            "outside_int8_share": tot["outside_int8_count"] / max(1, tot["value_count"]),
            "median_values": counts[len(counts) // 2] if counts else 0,
            "min_values": counts[0] if counts else 0,
            "max_values": counts[-1] if counts else 0}


def sample_name(rec: dict) -> str:
    return rec["local_name"].rsplit(".", 1)[0] + ".i16le.bin"


def cmd_build(args: argparse.Namespace) -> None:
    pinned = load_pinned(Path(args.fonts_tsv))
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    old_dir = samples_dir / OLD_COMBINED_SERIES
    if old_dir.is_dir():  # combined X/Y output of the previous recipe revision
        for old in old_dir.glob("*.bin"):
            old.unlink()
        old_dir.rmdir()
    out_dirs = {}
    for sid in SERIES_IDS:
        out_dirs[sid] = samples_dir / sid
        out_dirs[sid].mkdir(parents=True, exist_ok=True)
        for old in out_dirs[sid].glob("*.bin"):
            old.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows, per_font, dropped = [], [], []
    totals = {sid: _new_totals() for sid in SERIES_IDS}
    counts = {sid: [] for sid in SERIES_IDS}
    for rec, comps, st, lengths, reason in select_and_decode(pinned, dl):
        if reason:
            dropped.append({"path": rec["path"], "reason": reason})
            print(f"DROP {rec['path']}: {reason}", flush=True)
            continue
        font_entry = {"path": rec["path"], **st, "tuple_block_count": len(lengths),
                      "tuple_block_median_points": sorted(lengths)[len(lengths) // 2] if lengths else 0}
        msg = []
        for sid, values in zip(SERIES_IDS, comps):
            vs = value_stats(values)
            payload = to_le_bytes(values)
            spath = out_dirs[sid] / sample_name(rec)
            spath.write_bytes(payload)
            sha = hashlib.sha256(payload).hexdigest()
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(spath.relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "min": vs["min"],
                "max": vs["max"],
                "sha256": sha,
                "source_path": rec["path"],
                "source_git_blob_sha1": rec["git_blob_sha1"],
                "axis_count": st["axis_count"],
                "tuples": st["tuples"],
            })
            font_entry[sid] = {**vs, "sha256": sha}
            _add_totals(totals[sid], vs, len(payload))
            counts[sid].append(len(values))
            msg.append(f"{sid[-5]}: n={vs['value_count']} range={vs['min']}..{vs['max']}")
        per_font.append(font_entry)
        print(f"ok {rec['path']}: axes={st['axis_count']} tuples={st['tuples']} {'; '.join(msg)} "
              f"dup_share={st['outline_dup_share']}", flush=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    series_summary = {sid: _finish_totals(totals[sid], counts[sid]) for sid in SERIES_IDS}
    summary = {
        "fonts_pinned": len(pinned),
        "fonts_kept": len(per_font),
        "samples": len(rows),
        "dropped": dropped,
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "series": series_summary,
        "fonts": per_font,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("fonts_pinned", "fonts_kept", "samples", "total_bytes")}))
    for sid in SERIES_IDS:
        print(sid, json.dumps(series_summary[sid], sort_keys=True))
    print(f"dropped={len(dropped)}")


def load_combined_reference(path: Path) -> dict[str, tuple[int, str]]:
    ref = {}
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                row = dict(zip(header, line.rstrip("\n").split("\t")))
                if row["source_path"] in ref:
                    raise SystemExit(f"duplicate combined reference row {row['source_path']}")
                ref[row["source_path"]] = (int(row["value_count"]), row["sha256"])
    return ref


def cmd_verify(args: argparse.Namespace) -> None:
    import tomllib
    pinned = load_pinned(Path(args.fonts_tsv))
    combined_ref = load_combined_reference(Path(args.fonts_tsv).parent / "combined_stream_sha256.tsv")
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SERIES_IDS):
        raise SystemExit(f"manifest series {sorted(mseries)} != {sorted(SERIES_IDS)}")
    if (Path(args.data_root) / "samples" / DATASET_ID / OLD_COMBINED_SERIES).exists():
        raise SystemExit("stale combined output directory still present")
    if not rows:
        raise SystemExit("empty index")
    by_key = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                raise SystemExit(f"{r.get('sample_path')}: index field {k}={r.get(k)!r} != {v!r}")
        if r.get("series_id") not in SERIES_IDS:
            raise SystemExit(f"{r.get('sample_path')}: unknown series_id {r.get('series_id')!r}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{r['series_id']}/"):
            raise SystemExit(f"{r['sample_path']}: path not under its series directory")
        key = (r["series_id"], r["source_path"])
        if key in by_key:
            raise SystemExit(f"duplicate index row {key}")
        by_key[key] = r
    recorded_drops = {d["path"]: d["reason"] for d in stats["dropped"]}
    totals = {sid: _new_totals() for sid in SERIES_IDS}
    counts = {sid: [] for sid in SERIES_IDS}
    signatures = set()
    kept = 0
    for rec, comps, _st, lengths, reason in select_and_decode(pinned, dl):
        src = rec["path"]
        if reason:
            if any((sid, src) in by_key for sid in SERIES_IDS):
                raise SystemExit(f"{src}: re-derived as dropped ({reason}) but present in index")
            if recorded_drops.get(src) != reason:
                raise SystemExit(f"{src}: drop reason mismatch {recorded_drops.get(src)!r} != {reason!r}")
            continue
        kept += 1
        xs, ys = comps
        if len(xs) != len(ys) or sum(lengths) != len(xs):
            raise SystemExit(f"{src}: X/Y component lengths differ ({len(xs)} vs {len(ys)})")
        # lossless split: re-interleaving per tuple reproduces the previous combined stream
        ref = combined_ref.get(src)
        if ref is None:
            raise SystemExit(f"{src}: kept but absent from combined_stream_sha256.tsv")
        comb = to_le_bytes(interleave(xs, ys, lengths))
        if len(comb) != 2 * ref[0] or hashlib.sha256(comb).hexdigest() != ref[1]:
            raise SystemExit(f"{src}: re-interleaved X/Y stream differs from the recorded combined stream")
        for sid, values in zip(SERIES_IDS, comps):
            r = by_key.get((sid, src))
            if r is None:
                raise SystemExit(f"{src}: re-derived as kept but {sid} row missing from index")
            payload = to_le_bytes(values)
            sample = (data_root / r["sample_path"]).read_bytes()
            if sample != payload:
                raise SystemExit(f"{r['sample_path']}: sample bytes differ from re-decoded font")
            if len(sample) != r["sample_size_bytes"] or len(values) != r["value_count"] or len(sample) != 2 * len(values):
                raise SystemExit(f"{r['sample_path']}: size/value_count mismatch")
            sha = hashlib.sha256(sample).hexdigest()
            if sha != r["sha256"] or r["source_git_blob_sha1"] != rec["git_blob_sha1"]:
                raise SystemExit(f"{r['sample_path']}: sha256/source blob mismatch")
            stored = array("h")
            stored.frombytes(sample)
            if sys.byteorder != "little":
                stored.byteswap()
            vs = value_stats(stored)
            if vs["min"] != r["min"] or vs["max"] != r["max"]:
                raise SystemExit(f"{r['sample_path']}: min/max mismatch")
            if vs["value_count"] < MIN_VALUES or vs["distinct_values"] < 3 or vs["zero_count"] == vs["value_count"]:
                raise SystemExit(f"{r['sample_path']}: degenerate component series {vs}")
            signatures.add(sha)
            _add_totals(totals[sid], vs, len(sample))
            counts[sid].append(len(values))
    if len(combined_ref) != kept:
        raise SystemExit(f"combined reference lists {len(combined_ref)} fonts, re-derived kept {kept}")
    if 2 * kept != len(rows) or len(signatures) != len(rows):
        raise SystemExit("index rows / re-derived kept set / unique payloads disagree")
    if len(rows) != stats["samples"] or kept != stats["fonts_kept"]:
        raise SystemExit("ingest stats sample counts disagree with re-derived totals")
    grand = 0
    for sid in SERIES_IDS:
        fin = _finish_totals(totals[sid], counts[sid])
        rec_s = stats["series"][sid]
        for k in ("samples", "total_bytes", "value_count", "zero_count", "outside_int8_count", "min", "max"):
            if rec_s[k] != fin[k]:
                raise SystemExit(f"{sid}: ingest stats {k}={rec_s[k]} != re-derived {fin[k]}")
        ms = mseries[sid]
        if ms["sample_count"] != fin["samples"] or ms["total_size_bytes"] != fin["total_bytes"]:
            raise SystemExit(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/"
                             f"{ms['total_size_bytes']} != realized {fin['samples']}/{fin['total_bytes']}")
        if ms.get("role") != "primary":
            raise SystemExit(f"{sid}: manifest role must be primary")
        grand += fin["total_bytes"]
        print(f"verify ok {sid}: {fin['samples']} samples, {fin['value_count']} values, {fin['total_bytes']} bytes, "
              f"range {fin['min']}..{fin['max']}, median {fin['median_values']} values, "
              f"zero share {fin['zero_share']:.4f}, outside int8 {fin['outside_int8_share']:.4%}")
    if grand != stats["total_bytes"]:
        raise SystemExit("ingest stats total_bytes disagree")
    if grand > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify ok: {kept} fonts x 2 components, {grand} bytes total, dropped {len(recorded_drops)}; "
          f"X/Y re-interleave matches the recorded combined stream for every font")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-downloads")
    p.add_argument("--fonts-tsv", required=True)
    p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--fonts-tsv", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--samples-dir", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        cmd_check_downloads(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
