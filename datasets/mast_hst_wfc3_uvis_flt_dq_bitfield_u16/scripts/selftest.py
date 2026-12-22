#!/usr/bin/env python3
"""Self-test of the FITS walkers and DQ decoders on a synthetic WFC3/UVIS FLT-like file.

Builds, in memory, the six byte pieces a real download would hold (headers + both DQ data
units; SCI/ERR data are never fetched) for a fake FLT, then checks:
  - hst_dq.walk finds the pinned offsets and check_payload accepts the pieces
  - hst_dq.decode_dq_le and verify.py's independent decoder agree, value by value, with the
    synthetic int16 words (edge values 0, 1, 4096, 16384, 24575 = 32767 without bit 8192)
  - rejection paths: negative word, BZERO present, BITPIX 32, wrong EXTNAME, SUBARRAY=T,
    grism filter, EXPTIME outside the window, wf3rej CR bit 8192, missing bit 4096,
    constant image, wrong CCDCHIP, header SHA mismatch
"""
from __future__ import annotations

import array
import hashlib
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_payload as cp  # noqa: E402
import hst_dq as hd  # noqa: E402
import verify as vf  # noqa: E402

FILENAME = "iabc01xyq_flt.fits"


def card(key: str, value) -> bytes:
    if isinstance(value, str) and value not in ("T", "F"):
        v = f"'{value:<8}'"
        text = f"{key:<8}= {v:<20}"
    else:
        text = f"{key:<8}= {str(value):>20}"
    return f"{text:<80}".encode("ascii")


def header(cards: list[tuple[str, object]]) -> bytes:
    out = b"".join(card(k, v) for k, v in cards) + f"{'END':<80}".encode("ascii")
    return out + b" " * ((-len(out)) % hd.BLOCK)


def primary_cards(**over) -> list:
    base = [("SIMPLE", "T"), ("BITPIX", 16), ("NAXIS", 0), ("EXTEND", "T"), ("NEXTEND", 6),
            ("FILENAME", FILENAME), ("INSTRUME", "WFC3"), ("DETECTOR", "UVIS"), ("SUBARRAY", "F"),
            ("OBSTYPE", "IMAGING"), ("OBSMODE", "ACCUM"), ("IMAGETYP", "EXT"), ("EXPFLAG", "NORMAL"),
            ("ASN_ID", "IABC01010"), ("ASN_MTYP", "EXP-DTH"), ("CRCORR", "OMIT"), ("FILTER", "F606W"),
            ("APERTURE", "UVIS"), ("EXPTIME", "500.000000"), ("DATE-OBS", "2015-01-01"),
            ("CAL_VER", "3.8.0 (Aug-24-2026)"), ("PROPOSID", 12345), ("CRDS_CTX", "hst_1377.pmap"),
            ("BPIXTAB", "iref$x_bpx.fits")]
    # pad with filler HISTORY-like keyword cards so the primary spans several blocks
    base += [(f"FILL{i:04d}", i) for i in range(60)]
    return [(k, over.get(k, v)) for k, v in base if over.get(k, v) is not None]


def ext_cards(name: str, extver: int, chip: int, **over) -> list:
    bitpix = 16 if name == "DQ" else -32
    base = [("XTENSION", "IMAGE"), ("BITPIX", bitpix), ("NAXIS", 2), ("NAXIS1", 4096),
            ("NAXIS2", 2051), ("PCOUNT", 0), ("GCOUNT", 1), ("EXTNAME", name), ("EXTVER", extver),
            ("CCDCHIP", chip)]
    base += [(f"W{i:07d}", i) for i in range(40 if name == "SCI" else 3)]
    out = [(k, over.get(k, v)) for k, v in base if over.get(k, v) is not None]
    out += [(k, v) for k, v in over.items() if k not in dict(base) and v is not None]
    return out


def dq_words(chip: int, cr_bit: int = 4096, negative: bool = False, constant: bool = False) -> list[int]:
    words = [0] * hd.DQ_VALUES
    if constant:
        return words
    pattern = [4, 16, 32, 512, 1024, 2048 | 256, cr_bit, 16384, (32767 & ~(4096 | 8192)) | cr_bit, 1, 4 | 1024 | cr_bit]
    for i in range(0, hd.DQ_VALUES, 97 + chip):
        words[i] = pattern[(i // 97) % len(pattern)]
    if negative:
        words[12345] = -2
    return words


def be16(words: list[int]) -> bytes:
    arr = array.array("h", words)
    if sys.byteorder == "little":
        arr.byteswap()
    return arr.tobytes()


def build(prim_over=None, dq_over=None, chip_words=None):
    prim_over = prim_over or {}
    dq_over = dq_over or {}
    chip_words = chip_words or {}
    pieces_at: dict[int, bytes] = {}
    raw_dq = {}
    a = header(primary_cards(**prim_over))
    off = len(a)
    plan = {}
    for extver, chip in hd.CHIPS:
        for name in ("SCI", "ERR", "DQ"):
            over = dq_over if name == "DQ" else {}
            h = header(ext_cards(name, extver, chip, **over))
            dlen = hd.NAXIS1 * hd.NAXIS2 * (2 if name == "DQ" else 4)
            plan[(name, extver)] = (off, len(h))
            if name == "DQ":
                words = chip_words.get(chip, dq_words(chip))
                data = be16(words)
                raw_dq[extver] = data
                pieces_at[off] = h + data
            else:
                pieces_at[off] = h
            off += len(h) + hd.padded(dlen)
    total = off + 2880
    # sources.tsv row
    src = {"filename": FILENAME, "size_bytes": str(total), "association": "iabc01010",
           "filter": "F606W", "aperture": "UVIS", "exptime": "500.000000", "date_obs": "2015-01-01",
           "cal_ver": "3.8.0 (Aug-24-2026)", "proposal": "12345", "crds_ctx": "hst_1377.pmap",
           "bpixtab": "iref$x_bpx.fits", "dq1_sha256": "", "dq2_sha256": ""}
    sci1_off, sci1_len = plan[("SCI", 1)]
    src.update({
        "sci1_data_offset": str(sci1_off + sci1_len),
        "err1_header_offset": str(plan[("ERR", 1)][0]), "err1_header_len": str(plan[("ERR", 1)][1]),
        "dq1_header_offset": str(plan[("DQ", 1)][0]), "dq1_data_offset": str(sum(plan[("DQ", 1)])),
        "sci2_header_offset": str(plan[("SCI", 2)][0]), "sci2_header_len": str(plan[("SCI", 2)][1]),
        "err2_header_offset": str(plan[("ERR", 2)][0]), "err2_header_len": str(plan[("ERR", 2)][1]),
        "dq2_header_offset": str(plan[("DQ", 2)][0]), "dq2_data_offset": str(sum(plan[("DQ", 2)])),
    })
    pieces = {"a": a + pieces_at[sci1_off]}
    pieces["b"] = pieces_at[plan[("ERR", 1)][0]]
    pieces["dq1"] = pieces_at[plan[("DQ", 1)][0]]
    pieces["d"] = pieces_at[plan[("SCI", 2)][0]]
    pieces["e"] = pieces_at[plan[("ERR", 2)][0]]
    pieces["dq2"] = pieces_at[plan[("DQ", 2)][0]]
    src["headers_sha256"] = cp.header_digest(pieces, src)
    return src, pieces, raw_dq


def write(tmp: Path, src: dict, pieces: dict) -> tuple[Path, Path]:
    pdir = tmp / "pieces"
    pdir.mkdir(exist_ok=True)
    for name, data in pieces.items():
        (pdir / f"{name}.bin").write_bytes(data)
    sources = tmp / "sources.tsv"
    cols = list(src)
    sources.write_text("\t".join(cols) + "\n" + "\t".join(src[c] for c in cols) + "\n", encoding="utf-8")
    return pdir, sources


def expect_reject(label: str, tmp: Path, **kw) -> None:
    src, pieces, _ = build(**kw)
    pdir, sources = write(tmp, src, pieces)
    try:
        cp.check_file(pdir, sources, FILENAME)
    except hd.DQError as exc:
        print(f"selftest reject ok: {label}: {exc}")
        return
    raise SystemExit(f"selftest FAILED: {label} was accepted")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hst_dq_selftest_") as t:
        tmp = Path(t)
        src, pieces, raw_dq = build()
        pdir, sources = write(tmp, src, pieces)
        d1, d2 = cp.check_file(pdir, sources, FILENAME)
        assert d1 == hashlib.sha256(raw_dq[1]).hexdigest() and d2 == hashlib.sha256(raw_dq[2]).hexdigest()
        # Decoder agreement, value by value, against the synthetic words.
        for extver, chip in hd.CHIPS:
            want = dq_words(chip)
            le = hd.decode_dq_le(raw_dq[extver])
            got = array.array("H")
            got.frombytes(le)
            if sys.byteorder == "big":
                got.byteswap()
            if list(got) != want:
                raise SystemExit("selftest FAILED: hst_dq decoder mismatch")
            if vf.decode_independent(raw_dq[extver]) != le:
                raise SystemExit("selftest FAILED: verify decoder disagrees with build decoder")
        # Independent header walk of verify.py over the same pieces.
        vlayout = vf.walk_independent({"a": (0, pieces["a"]),
                                       **{n: (int(src[f"{n}_header_offset"]), pieces[n])
                                          for n in ("dq1", "dq2")},
                                       "b": (int(src["err1_header_offset"]), pieces["b"]),
                                       "d": (int(src["sci2_header_offset"]), pieces["d"]),
                                       "e": (int(src["err2_header_offset"]), pieces["e"])})
        assert vlayout == (int(src["dq1_data_offset"]), int(src["dq2_data_offset"])), vlayout
        print("selftest accept ok: synthetic FLT walked, decoded and cross-checked")

        expect_reject("negative word", tmp, chip_words={2: dq_words(2, negative=True)})
        expect_reject("BZERO present", tmp, dq_over={"BZERO": 32768})
        expect_reject("BITPIX 32", tmp, dq_over={"BITPIX": 32})
        expect_reject("EXTNAME", tmp, dq_over={"EXTNAME": "XQ"})
        expect_reject("SUBARRAY T", tmp, prim_over={"SUBARRAY": "T"})
        expect_reject("grism", tmp, prim_over={"FILTER": "G280"})
        expect_reject("EXPTIME", tmp, prim_over={"EXPTIME": "1200.000000"})
        expect_reject("CRCORR PERFORM", tmp, prim_over={"CRCORR": "PERFORM"})
        expect_reject("wf3rej bit", tmp, chip_words={1: dq_words(1, cr_bit=8192)})
        expect_reject("no drizzle CR bit", tmp, chip_words={1: dq_words(1, cr_bit=4)})
        expect_reject("constant", tmp, chip_words={2: dq_words(2, constant=True)})
        expect_reject("CCDCHIP", tmp, dq_over={"CCDCHIP": 7})
        # header SHA mismatch
        src, pieces, _ = build()
        src["headers_sha256"] = "0" * 64
        pdir, sources = write(tmp, src, pieces)
        try:
            cp.check_file(pdir, sources, FILENAME)
            raise SystemExit("selftest FAILED: header SHA mismatch accepted")
        except hd.DQError as exc:
            print(f"selftest reject ok: header sha: {exc}")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
