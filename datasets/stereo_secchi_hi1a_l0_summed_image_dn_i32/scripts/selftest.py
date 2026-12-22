#!/usr/bin/env python3
"""Self-test of both FITS readers, both decoders and the regime rejections on synthetic input.

Builds an in-memory HI-1A-like FITS file (1024 x 1024 BITPIX 32 primary image followed by a
30-row ASCII TABLE extension) and checks that hi1fits/build and the independent verify reader
agree with a struct reference, and that off-regime variants are rejected by both readers.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import hi1fits  # noqa: E402
import verify  # noqa: E402

NAME = "20990101_000831_s4h1A.fts"


def card(key: str, value: str, comment: str = "") -> bytes:
    text = f"{key:<8}= {value:>20}" + (f" / {comment}" if comment else "")
    return text.ljust(80)[:80].encode("ascii")


def sval(text: str) -> str:
    return f"'{text:<8}'".ljust(20)


def header(over: dict | None = None) -> bytes:
    vals = {
        "SIMPLE": "T", "BITPIX": "32", "NAXIS": "2", "NAXIS1": "1024", "NAXIS2": "1024", "EXTEND": "T",
        "DATE-OBS": sval("2099-01-01T00:08:31.006"), "SEB_PROG": sval("SERIES"), "EXPTIME": "1199.94",
        "RECTIFY": "T", "OFFSET": "600", "BIASMEAN": "685.157", "GAINMODE": sval("HIGH"),
        "SUMMED": "2.00000", "COMPRSSN": "7", "NMISSING": "0.00000", "DETECTOR": sval("HI1"),
        "FILENAME": sval(NAME), "INSTRUME": sval("SECCHI"), "OBSRVTRY": sval("STEREO_A"),
        "CCDSUM": "1.00000", "IPSUM": "2.00000",
        "IP_PROG0": "41", "IP_PROG1": "128", "IP_PROG2": "31", "IP_PROG3": "34", "IP_PROG4": "37",
        "IP_PROG5": "113", "IP_PROG6": "121", "IP_PROG7": "7", "IP_PROG8": "41", "IP_PROG9": "37",
        "IP_00_19": "'41128 31 34 37113121  7 41 37120129  7  0  0  0  0  0  0  0'",
        "BUNIT": sval("DN"), "BLANK": "0", "BSCALE": "1.00000", "BZERO": "0.00000",
        "N_IMAGES": "30", "DATAMIN": "30.0000", "DATAMAX": "1.83891E+06", "DATAZER": "0",
    }
    vals.update(over or {})
    out = b"".join(card(k, v) for k, v in vals.items() if v is not None)
    out += b"COMMENT EXPTIME computed onboard".ljust(80)
    out += b"HISTORY Id: secchi_reduce.pro".ljust(80)
    out += b"END".ljust(80)
    return out + b" " * ((-len(out)) % 2880)


def table_hdu(rows: int = 30) -> bytes:
    h = b"".join([
        card("XTENSION", sval("TABLE")), card("BITPIX", "8"), card("NAXIS", "2"), card("NAXIS1", "188"),
        card("NAXIS2", str(rows)), card("PCOUNT", "0"), card("GCOUNT", "1"), card("TFIELDS", "1"),
        card("TBCOL1", "1"), card("TFORM1", sval("F8.2")), card("TTYPE1", sval("DELTATIME")), b"END".ljust(80),
    ])
    h += b" " * ((-len(h)) % 2880)
    body = b"".join(f"{i * 40.0:8.2f}".ljust(188).encode() for i in range(rows))
    return h + body + b" " * ((-len(body)) % 2880)


def image_values() -> list[int]:
    vals = []
    for r in range(1024):
        for c in range(1024):
            vals.append(30 + ((r * 7919 + c * 104729 + (r * c) % 9973) % 1_965_000))
    vals[0], vals[1] = 1_965_960, 30  # extremes of the accepted range
    return vals


def make_file(raw: bytes, over: dict | None = None, extra_tail: bytes = b"", rows: int = 30) -> bytes:
    return header(over) + raw + b"\0" * hi1fits.DATA_PAD + table_hdu(rows) + extra_tail


def expect_reject(label: str, blob: bytes) -> None:
    hb = hi1fits.parse_header(blob)[2]
    try:
        hi1fits.check_layout(blob, len(blob), blob[hb + hi1fits.DATA_BYTES :])
    except hi1fits.RegimeError:
        pass
    else:
        raise SystemExit(f"selftest: hi1fits accepted off-regime variant {label}")
    try:
        cards, hend = verify.cards_of(blob)
        verify.regime(cards, NAME)
        dend = hend + 4 * verify.NVAL
        xstart = dend + (-(4 * verify.NVAL)) % 2880
        xc, xh = verify.cards_of(blob, xstart)
        tb = int(xc["NAXIS1"]) * int(xc["NAXIS2"])
        if int(xc["NAXIS2"]) != 30 or xh + tb + (-tb) % 2880 != len(blob):
            raise SystemExit("layout")
    except SystemExit:
        return
    raise SystemExit(f"selftest: verify accepted off-regime variant {label}")


def main() -> int:
    assert hi1fits.DATA_PAD == 1856
    vals = image_values()
    raw = struct.pack(">%di" % len(vals), *vals)
    blob = make_file(raw)
    cards, _, hb = hi1fits.parse_header(blob)
    assert hi1fits.ip_program(cards) == hi1fits.IP_PROGRAM, hi1fits.ip_program(cards)
    facts = hi1fits.check_layout(blob, len(blob), blob[hb + hi1fits.DATA_BYTES :])
    assert facts["table_rows"] == 30 and hb % 2880 == 0 and hb >= 2880
    ref = struct.pack("<%di" % len(vals), *vals)
    got_build = build.be_int32_to_le_int32(blob[hb : hb + hi1fits.DATA_BYTES])
    vcards, vhend = verify.cards_of(blob)
    verify.regime(vcards, NAME)
    got_verify = verify.decode(blob[vhend : vhend + 4 * verify.NVAL])
    if not (got_build == ref == got_verify) or vhend != hb:
        raise SystemExit("selftest: decoders disagree with the struct reference")
    stats = build.value_stats(got_build)
    assert stats["min"] == 30 and stats["max"] == 1_965_960 and stats["count_0"] == 0, stats

    # a frame with a few dropped blocks (zeros <= 5%) stays on regime in both readers
    zblob = make_file(raw, {"NMISSING": "2.00000", "DATAZER": "52428"})
    zc, _, _ = hi1fits.parse_header(zblob)
    assert not hi1fits.violations(zc), hi1fits.violations(zc)
    zvc, _ = verify.cards_of(zblob)
    verify.regime(zvc, NAME)
    zvals = list(vals)
    zvals[5000:5000 + 4096] = [0] * 4096
    zstats = build.value_stats(struct.pack("<%di" % len(zvals), *zvals))
    assert zstats["count_0"] == 4096 and zstats["min"] == 0 and zstats["min_nonzero"] == 30, zstats

    # full int32 range edge values through both decoders
    edge = [-2147483648, -2147483647, -1, 0, 1, 65535, 65536, 16777216, 2147483646, 2147483647]
    eraw = struct.pack(">%di" % len(edge), *edge)
    eref = struct.pack("<%di" % len(edge), *edge)
    if build.be_int32_to_le_int32(eraw) != eref or verify.decode(eraw) != eref:
        raise SystemExit("selftest: edge-value decode mismatch")

    expect_reject("HI-2 detector", make_file(raw, {"DETECTOR": sval("HI2")}))
    expect_reject("STEREO-B", make_file(raw, {"OBSRVTRY": sval("STEREO_B")}))
    expect_reject("uint16 full frame", make_file(raw, {"BITPIX": "16"}))
    expect_reject("fewer summed images", make_file(raw, {"N_IMAGES": "25"}))
    expect_reject("unbinned", make_file(raw, {"IPSUM": "1.00000"}))
    expect_reject("short exposure", make_file(raw, {"EXPTIME": "999.950"}))
    expect_reject("H-compress", make_file(raw, {"COMPRSSN": "5"}))
    expect_reject("mostly-dropout frame", make_file(raw, {"NMISSING": "40.0000", "DATAZER": "600000"}))
    expect_reject("DATAZER just over 5%", make_file(raw, {"DATAZER": "52429"}))
    expect_reject("other IP program",
                  make_file(raw, {"IP_00_19": "'41 31 34 37113121  7 41 37120129  7  0  0  0  0  0  0  0  0'"}))
    expect_reject("nonzero BZERO", make_file(raw, {"BZERO": "32768.0"}))
    expect_reject("table rows", make_file(raw, rows=29))
    expect_reject("extra HDU", make_file(raw, extra_tail=table_hdu()))
    print("selftest ok: parsers, decoders and 13 regime rejections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
