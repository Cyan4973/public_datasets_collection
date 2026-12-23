#!/usr/bin/env python3
"""Synthetic self-test of bat_fits / check_payload (run by build.sh first).

Builds an in-memory Swift-BAT-like FITS file (primary HDU, BAT_DPH with the
pinned 11-column layout and 3 rows, a trailing EBOUNDS-like table), writes
the real DATASUM, gzips it, and checks: HDU walk by EXTNAME, regime checks,
DATASUM (against an independent 32-bit end-around-carry implementation and
a corrupted copy), channel-0/79 removal and DETY/DETX/channel ordering
against a naive reference, row decisions (keep / DATA_FLAGS / wrap guard /
TNULL), and failure on values outside 0..255.
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bat_fits as bf  # noqa: E402
import check_payload as cp  # noqa: E402


def card(key: str, value) -> bytes:
    if isinstance(value, str):
        v = "'" + value.replace("'", "''").ljust(8) + "'"
        s = f"{key:<8}= {v:<20}"
    else:
        s = f"{key:<8}= {str(value):>20}"
    return s.ljust(80).encode("ascii")


def header(cards: list[tuple[str, object]]) -> bytes:
    b = b"".join(card(k, v) for k, v in cards) + b"END".ljust(80)
    return b + b" " * (bf.padded(len(b)) - len(b))


def ref_datasum(unit: bytes) -> int:
    s = 0
    for (w,) in struct.iter_unpack(">I", unit):
        s += w
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


def make_row(rng: random.Random, inband_cap: int, flags: int, edge_val: int, spike=None) -> tuple[bytes, list[int]]:
    lo = bytearray(rng.randbytes(bf.NVAL))
    table = bytes(b * inband_cap // 255 for b in range(256))
    lo = bytearray(lo.translate(table))
    lo[0::80] = bytes([edge_val]) * (bf.NVAL // 80)
    lo[79::80] = bytes([255]) * (bf.NVAL // 80)
    lo[80 * 1000:80 * 1500] = bytes(80 * 500)  # a structural gap (all channels zero)
    if spike is not None:
        lo[spike[0]] = spike[1]
    counts = bytearray(2 * bf.NVAL)
    counts[1::2] = lo
    row = struct.pack(">dd", 5.0e8, 300.0) + bytes(counts)
    row += struct.pack(">hii", flags, 721, 1955) + b"LDPNAME".ljust(240) + struct.pack(">H", 0)
    row += struct.pack(">ihi", 32768, 567, 51673)
    assert len(row) == bf.NAXIS1
    return row, list(lo)


def main() -> None:
    rng = random.Random(20261223)
    rows, los = [], []
    for args in ((200, 0, 7, None), (200, 1, 9, None), (200, 0, 3, (80 * 7 + 40, 252))):
        r, lo = make_row(rng, *args)
        rows.append(r)
        los.append(lo)
    data = b"".join(rows)
    unit = data + b"\0" * (bf.padded(len(data)) - len(data))
    dsum = ref_datasum(unit)
    assert bf.datasum(unit) == dsum, "datasum implementation disagrees with reference"
    prim = header([("SIMPLE", "T"), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", "T"),
                   ("TELESCOP", "SWIFT"), ("INSTRUME", "BAT"), ("OBS_ID", "00012345001")])
    # bool keywords must be unquoted
    prim = prim.replace(b"SIMPLE  = 'T       '          ", b"SIMPLE  =                    T")
    prim = prim.replace(b"EXTEND  = 'T       '          ", b"EXTEND  =                    T")
    cols = [("TIME", "1D"), ("EXPOSURE", "1D"), ("DPH_COUNTS", "3958240I"), ("DATA_FLAGS", "1I"),
            ("GAIN_INDEX", "1J"), ("OFFSET_INDEX", "1J"), ("LDPNAME", "240A15"), ("BLOCK_MAP", "1I"),
            ("NUM_DETS", "1J"), ("APID", "1I"), ("LDP", "1J")]
    dc = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", bf.NAXIS1), ("NAXIS2", 3),
          ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 11)]
    for i, (n, t) in enumerate(cols, 1):
        dc += [(f"TTYPE{i}", n), (f"TFORM{i}", t)]
        if i == 3:
            dc += [("TNULL3", -32768), ("TDIM3", "(80,286,173)")]
        if i == 8:
            dc += [("TZERO8", 32768)]
    dc += [("1CTYP3", "CHANNEL"), ("2CTYP3", "DETX"), ("3CTYP3", "DETY"), ("EXTNAME", "BAT_DPH"),
           ("TELESCOP", "SWIFT"), ("INSTRUME", "BAT"), ("DATAMODE", "Survey_80"), ("OBS_ID", "00012345001"),
           ("OBS_MODE", "POINTING"), ("LDPEBINS", 80), ("DATE-OBS", "2020-01-19T22:54:16"),
           ("CHECKSUM", "synthetic0000000"), ("DATASUM", str(dsum))]
    dhdr = header(dc)
    eb = header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 10), ("NAXIS2", 80),
                 ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 3), ("TTYPE1", "CHANNEL"), ("TFORM1", "1I"),
                 ("TTYPE2", "E_MIN"), ("TFORM2", "1E"), ("TTYPE3", "E_MAX"), ("TFORM3", "1E"),
                 ("EXTNAME", "EBOUNDS")]) + bytes(bf.padded(800))
    raw = prim + dhdr + unit + eb

    p, d, dpos = bf.find_hdu(raw, "BAT_DPH")
    assert dpos == len(prim) + len(dhdr)
    assert bf.regime_problems(p, d, "00012345001") == [], bf.regime_problems(p, d, "00012345001")
    assert bf.regime_problems(p, d, "00099999001"), "OBS_ID mismatch not detected"
    offs = bf.column_offsets(d)
    assert offs["DPH_COUNTS"] == (16, 2 * bf.NVAL) and offs["NUM_DETS"][0] == 16 + 2 * bf.NVAL + 252
    bf.check_datasum(raw, d, dpos)
    bad = bytearray(raw)
    bad[dpos + 100] ^= 0x01
    try:
        bf.check_datasum(bytes(bad), d, dpos)
        raise AssertionError("corrupted DATASUM not detected")
    except bf.FitsError:
        pass

    probe = bf.decode_row(raw[dpos:dpos + bf.NAXIS1])
    assert bf.row_decision(dict(probe, exposure=7.0)) == "short_exposure_lt_20s"
    assert bf.row_decision(dict(probe, exposure=20.0)) == "keep"
    assert bf.row_decision(dict(probe, exposure=0.0)) == "nonpositive_exposure"

    want = ["keep", "data_flags_1", "inband_max_252_ge_250"]
    for r in range(3):
        dec = bf.decode_row(raw[dpos + r * bf.NAXIS1:dpos + (r + 1) * bf.NAXIS1])
        assert bf.row_decision(dec) == want[r], (r, bf.row_decision(dec))
        kept, lo = dec["kept"], los[r]
        assert len(kept) == bf.OUT_VALUES
        assert dec["edge_max"] == [max(lo[0::80]), 255]
        for _ in range(20000):
            y, x, c = rng.randrange(173), rng.randrange(286), rng.randrange(1, 79)
            assert kept[(y * 286 + x) * 78 + (c - 1)] == lo[(y * 286 + x) * 80 + c]
        assert kept[1000 * 78:1500 * 78] == bytes(500 * 78), "structural gap not preserved"
        assert dec["num_dets"] == 32768 and dec["gain_index"] == 721

    row0 = bytearray(rows[0])
    struct.pack_into(">h", row0, 16 + 2 * 12345, -32768)
    dec = bf.decode_row(bytes(row0))
    assert dec["has_null"] and dec["null_count"] == 1 and bf.row_decision(dec) == "null_values"
    for v in (256, -1, 300):
        r2 = bytearray(rows[0])
        struct.pack_into(">h", r2, 16 + 2 * 54321, v)
        try:
            bf.decode_row(bytes(r2))
            raise AssertionError(f"value {v} accepted")
        except bf.FitsError:
            pass

    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "sw00012345001bsvpbo0000g0000.dph.gz"
        f.write_bytes(gzip.compress(raw, compresslevel=1))
        src = {"obsid": "00012345001", "size_bytes": str(f.stat().st_size), "naxis2": "3",
               "dph_checksum": "synthetic0000000", "dph_datasum": str(dsum),
               "date_obs": "2020-01-19T22:54:16", "dph_data_offset": str(dpos)}
        cp.check_file(f, src)
        try:
            cp.check_file(f, {**src, "dph_datasum": "1"})
            raise AssertionError("DATASUM pin mismatch not detected")
        except bf.FitsError:
            pass
    print("selftest ok: HDU walk, regime, DATASUM, channel drop/order, row policy, range checks")


if __name__ == "__main__":
    main()
