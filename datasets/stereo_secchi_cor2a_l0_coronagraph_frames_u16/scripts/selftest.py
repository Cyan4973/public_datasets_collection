#!/usr/bin/env python3
"""Self-test of both FITS readers, both decoders and the regime rejections on synthetic input.

Builds an in-memory COR2-A-like FITS file (2048 x 2048 BITPIX 16 BZERO 32768 primary image
followed by a 3-row ASCII TABLE extension) and checks that sccfits/build and the independent
verify reader agree with a struct reference, and that off-regime variants are rejected.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import sccfits  # noqa: E402
import verify  # noqa: E402

NAME = "20990101_002330_d4c2A.fts"


def card(key: str, value: str, comment: str = "") -> bytes:
    text = f"{key:<8}= {value:>20}" + (f" / {comment}" if comment else "")
    return text.ljust(80)[:80].encode("ascii")


def sval(text: str) -> str:
    return f"'{text:<8}'".ljust(20)


def header(over: dict | None = None, extra: list[bytes] | None = None) -> bytes:
    vals = {
        "SIMPLE": "T", "BITPIX": "16", "NAXIS": "2", "NAXIS1": "2048", "NAXIS2": "2048", "EXTEND": "T",
        "DATE-OBS": sval("2099-01-01T00:23:30.010"), "SEB_PROG": sval("DOUBLE"), "OFFSET": "600",
        "BIASMEAN": "2064.79", "GAINMODE": sval("HIGH"), "SUMMED": "1.00000", "SUMROW": "1", "SUMCOL": "1",
        "POLAR": "1001.00", "RECTIFY": "T", "COMPRSSN": "93", "NMISSING": "0", "DIV2CORR": "T",
        "DETECTOR": sval("COR2"), "FILENAME": sval(NAME), "INSTRUME": sval("SECCHI"),
        "OBSRVTRY": sval("STEREO_A"), "CCDSUM": "1.00000", "IPSUM": "1.00000",
        "IP_PROG0": "41", "IP_PROG1": "60", "IP_PROG2": "61", "IP_PROG3": "62", "IP_PROG4": "71",
        "IP_PROG5": "72", "IP_PROG6": "76", "IP_PROG7": "130", "IP_PROG8": "93", "IP_PROG9": "0",
        "BUNIT": sval("DN"), "BLANK": "-32768", "BSCALE": "1.00000", "BZERO": "32768",
        "N_IMAGES": "3", "DATAMIN": "2048.00", "DATAMAX": "12564.0", "DATAZER": "0", "EXPTIME": "6.0037",
    }
    vals.update(over or {})
    out = b"".join(card(k, v) for k, v in vals.items() if v is not None)
    out += b"".join(extra or [])
    out += b"COMMENT Error in Status1 location detected in idecomp".ljust(80)
    out += b"HISTORY Id: scc_icerdiv2.pro".ljust(80)
    out += b"END".ljust(80)
    return out + b" " * ((-len(out)) % 2880)


def table_hdu(rows: int = 3) -> bytes:
    h = b"".join([
        card("XTENSION", sval("TABLE")), card("BITPIX", "8"), card("NAXIS", "2"), card("NAXIS1", "201"),
        card("NAXIS2", str(rows)), card("PCOUNT", "0"), card("GCOUNT", "1"), card("TFIELDS", "1"),
        card("TBCOL1", "1"), card("TFORM1", sval("F8.2")), card("TTYPE1", sval("DELTATIME")), b"END".ljust(80),
    ])
    h += b" " * ((-len(h)) % 2880)
    body = b"".join(f"{i * 10.5:8.2f}".ljust(201).encode() for i in range(rows))
    return h + body + b" " * ((-len(body)) % 2880)


def image_values() -> list[int]:
    vals = []
    for r in range(2048):
        for c in range(0, 2048):
            vals.append(2048 + 2 * ((r * 7 + c * 13 + (r * c) % 97) % 5259))
    return vals


def make_file(vals_raw: bytes, over: dict | None = None, extra_tail: bytes = b"", extra_cards=None) -> bytes:
    pad = b"\0" * sccfits.DATA_PAD
    return header(over, extra_cards) + vals_raw + pad + table_hdu() + extra_tail


def expect_reject(label: str, blob: bytes) -> None:
    hb = sccfits.parse_header(blob)[2]
    try:
        sccfits.check_layout(blob, len(blob), blob[hb + sccfits.DATA_BYTES :])
    except sccfits.RegimeError:
        pass
    else:
        raise SystemExit(f"selftest: sccfits accepted off-regime variant {label}")
    try:
        cards, hend, _ = verify.cards_of(blob)
        verify.regime(cards, NAME)
        dend = hend + 2 * verify.NVAL
        xstart = dend + (-(2 * verify.NVAL)) % 2880
        xc, xh, _ = verify.cards_of(blob, xstart)
        tb = int(xc["NAXIS1"]) * int(xc["NAXIS2"])
        if xh + tb + (-tb) % 2880 != len(blob):
            raise SystemExit("layout")
    except SystemExit:
        return
    raise SystemExit(f"selftest: verify accepted off-regime variant {label}")


def main() -> int:
    vals = image_values()
    raw = struct.pack(">%dh" % len(vals), *[v - 32768 for v in vals])
    blob = make_file(raw)
    cards, comments, hb = sccfits.parse_header(blob)
    facts = sccfits.check_layout(blob, len(blob), blob[hb + sccfits.DATA_BYTES :])
    assert facts["table_rows"] == 3 and facts["idecomp_status1_warning"] and hb % 2880 == 0 and hb >= 2880
    ref = struct.pack("<%dH" % len(vals), *vals)
    got_build = build.be_int16_bzero_to_le_uint16(blob[hb : hb + sccfits.DATA_BYTES])
    vcards, vhend, _ = verify.cards_of(blob)
    verify.regime(vcards, NAME)
    got_verify = verify.decode(blob[vhend : vhend + 2 * verify.NVAL])
    if not (got_build == ref == got_verify) or vhend != hb:
        raise SystemExit("selftest: decoders disagree with the struct reference")
    stats = build.value_stats(got_build)
    assert stats["odd_count"] == 0 and stats["min"] == 2048 and stats["count_0"] == 0, stats

    # full int16 range edge values through both decoders
    edge = [-32768, -32767, -1, 0, 1, 32766, 32767]
    eraw = struct.pack(">%dh" % len(edge), *edge)
    eref = struct.pack("<%dH" % len(edge), *[e + 32768 for e in edge])
    if build.be_int16_bzero_to_le_uint16(eraw) != eref or verify.decode(eraw) != eref:
        raise SystemExit("selftest: edge-value decode mismatch")

    expect_reject("ICER6", make_file(raw, {"COMPRSSN": "96"}))
    expect_reject("single image", make_file(raw, {"N_IMAGES": "1"}))
    expect_reject("divide-by-2 program", make_file(raw, {"IP_PROG7": "1"}))
    expect_reject("missing segments", make_file(raw, {"NMISSING": "2"}))
    expect_reject("zero pixels", make_file(raw, {"DATAZER": "17"}))
    expect_reject("polarized", make_file(raw, {"POLAR": "120.000"}))
    expect_reject("binned", make_file(raw, {"IPSUM": "2.00000"}))
    expect_reject("no div2corr", make_file(raw, {"DIV2CORR": "F"}))
    expect_reject("STEREO-B", make_file(raw, {"OBSRVTRY": sval("STEREO_B")}))
    expect_reject("extra HDU", make_file(raw, extra_tail=table_hdu()))
    print("selftest ok: parsers, decoders and 10 regime rejections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
