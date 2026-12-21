#!/usr/bin/env python3
"""Self-test of both FITS walkers, both DQ decoders and the rejection paths on a synthetic
JWST rate-like FITS file (PRIMARY, SCI f32, ERR f32, DQ int32 + BZERO 2**31). No network."""
from __future__ import annotations

import struct
import sys
import tempfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_payload as cp  # noqa: E402
import jwst_dq as jd  # noqa: E402
import verify as vf  # noqa: E402

N = 2048
NAME = "jw00001001001_02101_00001_nrca1_rate.fits"
REF_WORD = 2151153665  # bits 0, 19, 20, 21, 31 (DO_NOT_USE + reference-pixel bits)


def card(key: str, value) -> bytes:
    if isinstance(value, str) and not value in ("T", "F"):
        text = f"{key:<8}= '{value:<8}'"
    else:
        text = f"{key:<8}= {str(value):>20}"
    return text.ljust(80).encode("ascii")


def header(cards: list[tuple[str, object]]) -> bytes:
    raw = b"".join(card(k, v) for k, v in cards) + b"END".ljust(80)
    return raw + b" " * (jd.padded(len(raw)) - len(raw))


def image_hdu(extname: str, bitpix: int, data: bytes, extra=()) -> bytes:
    h = header([("XTENSION", "IMAGE"), ("BITPIX", bitpix), ("NAXIS", 2), ("NAXIS1", N), ("NAXIS2", N),
                ("PCOUNT", 0), ("GCOUNT", 1), *extra, ("EXTNAME", extname)])
    return h + data + b"\x00" * (jd.padded(len(data)) - len(data))


def synthetic_words() -> list[int]:
    words = [0] * (N * N)
    for i in range(N * N):
        r, c = divmod(i, N)
        if r < 4 or r >= N - 4 or c < 4 or c >= N - 4:
            words[i] = REF_WORD
        elif i % 9 == 0:
            words[i] = 4                     # JUMP_DET
        elif i % 97 == 1:
            words[i] = 1 | 2048              # DO_NOT_USE | HOT
        elif i % 1013 == 5:
            words[i] = (1 << 24) | (1 << 16)  # UNRELIABLE_FLAT-like high bits
    return words


def be_int32_of(words: list[int]) -> bytes:
    return struct.pack(f">{len(words)}i", *[w - 2 ** 31 for w in words])


def build_file(words: list[int], dq_extra=None) -> bytes:
    prim = header([("SIMPLE", "T"), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", "T"), ("FILENAME", NAME),
                   ("TELESCOP", "JWST"), ("INSTRUME", "NIRCAM"), ("DATAMODL", "ImageModel"),
                   ("PROGRAM", "00001"), ("OBSERVTN", "001"), ("VISIT", "001"), ("EXP_TYPE", "NRC_IMAGE"),
                   ("CHANNEL", "SHORT"), ("DETECTOR", "NRCA1"), ("FILTER", "F200W"), ("PUPIL", "CLEAR"),
                   ("SUBARRAY", "FULL"), ("SUBSTRT1", 1), ("SUBSTRT2", 1), ("SUBSIZE1", N), ("SUBSIZE2", N),
                   ("EFFEXPTM", "1000.0"), ("DATE-OBS", "2023-01-01"), ("CAL_VER", "9.9.9"),
                   ("CRDS_CTX", "jwst_0000.pmap")])
    f32 = b"\x3f\x80\x00\x00" * (N * N)
    dq_cards = dq_extra if dq_extra is not None else [("BZERO", 2147483648), ("BSCALE", 1)]
    return (prim + image_hdu("SCI", -32, f32) + image_hdu("ERR", -32, f32)
            + image_hdu("DQ", 32, be_int32_of(words), dq_cards) + image_hdu("VAR_POISSON", -32, f32))


def split(buf: bytes) -> tuple[dict, Path]:
    layout = jd.walk(jd.Pieces({0: buf}), NAME)
    src = {
        "filename": NAME, "detector": "NRCA1", "filter": "F200W", "pupil": "CLEAR", "program": "00001",
        "observation": "001", "cal_ver": "9.9.9", "crds_ctx": "jwst_0000.pmap", "effexptm": "1000.0",
        "date_obs": "2023-01-01",
        "sci_header_offset": str(layout["primary_len"]), "sci_data_offset": str(layout["sci"]["data_offset"]),
        "err_header_offset": str(layout["err"]["header_offset"]), "err_header_len": str(layout["err"]["header_len"]),
        "dq_header_offset": str(layout["dq"]["header_offset"]), "dq_data_offset": str(layout["dq"]["data_offset"]),
        "dq_sha256": "",
    }
    d = Path(tempfile.mkdtemp(prefix="jwst_dq_selftest_"))
    (d / "a.bin").write_bytes(buf[:layout["sci"]["data_offset"]])
    eo, el = layout["err"]["header_offset"], layout["err"]["header_len"]
    (d / "b.bin").write_bytes(buf[eo:eo + el])
    (d / "dq.bin").write_bytes(buf[layout["dq"]["header_offset"]:layout["dq"]["data_offset"] + jd.DQ_BYTES])
    return src, d


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except (jd.DQError, SystemExit):
        return
    raise SystemExit(f"selftest: {what} was not rejected")


def main() -> int:
    # 1. BZERO conversion on edge values (incl. the screener's 0, 4, 2151153665).
    edge = [0, 4, 2151153665, 1, 2 ** 31 - 1, 2 ** 31, 2 ** 32 - 1]
    raw = be_int32_of(edge)
    got = array("I")
    got.frombytes(jd.decode_dq_le(raw))
    if sys.byteorder == "big":
        got.byteswap()
    if list(got) != edge:
        raise SystemExit(f"selftest: jwst_dq decode {list(got)} != {edge}")
    if raw[:4] != b"\x80\x00\x00\x00" or raw[8:12] != bytes.fromhex("00380001"):
        raise SystemExit("selftest: synthetic BE int32 encoding is wrong")
    if struct.unpack("<7I", jd.decode_dq_le(raw)) != tuple(edge):
        raise SystemExit("selftest: struct cross-check of the decode failed")

    # 2. Full synthetic file through both walkers and both decoders.
    words = synthetic_words()
    buf = build_file(words)
    src, d = split(buf)
    pieces, dq = cp.load_pieces(d, src)
    layout = cp.check_layout(pieces, src)
    hlen = layout["dq"]["header_len"]
    sample = jd.decode_dq_le(dq[hlen:])
    w = array("I")
    w.frombytes(sample)
    if sys.byteorder == "big":
        w.byteswap()
    if list(w) != words:
        raise SystemExit("selftest: build decode differs from the synthetic words")
    sem = cp.dq_semantics(w)
    raw_dq, primary = vf.rederive(d, src)
    rw = array("I")
    rw.frombytes(raw_dq)
    if sys.byteorder == "little":
        rw.byteswap()
    if int.from_bytes(rw.tobytes(), "little") ^ int.from_bytes(sample, "little") != vf.MASK_INT:
        raise SystemExit("selftest: verify XOR method disagrees with the build decode")
    if not vf.border_ok(w) or primary["DETECTOR"] != "NRCA1":
        raise SystemExit("selftest: verify border/primary check failed on a good file")

    # 3. Rejection paths.
    bad = build_file(words, dq_extra=[("BZERO", 0), ("BSCALE", 1)])
    expect_fail(lambda: jd.walk(jd.Pieces({0: bad}), NAME), "BZERO 0")
    expect_fail(lambda: jd.walk(jd.Pieces({0: buf}), "jw00001001001_02101_00001_nrca2_rate.fits"), "wrong FILENAME")
    nob31 = array("I", w)
    nob31[N * 10] = 1
    expect_fail(lambda: cp.dq_semantics(nob31), "border word without bit 31")
    inner31 = array("I", w)
    inner31[N * 10 + 10] |= 1 << 31
    expect_fail(lambda: cp.dq_semantics(inner31), "interior word with bit 31")
    mostly0 = array("I", (x if x == REF_WORD else 0 for x in w))
    expect_fail(lambda: cp.dq_semantics(mostly0), "zero fraction > 0.92")
    shifted = dict(src, dq_header_offset=str(int(src["dq_header_offset"]) + 2880))
    expect_fail(lambda: vf.rederive(d, shifted), "verify with a wrong DQ offset")
    expect_fail(lambda: cp.check_layout(pieces, dict(src, detector="NRCB1")), "detector pin mismatch")
    hdr = d / "resp.hdr"
    body = d / "resp.body"
    body.write_bytes(b"x" * 10)
    rsrc = {"size_bytes": "1000", "etag": "abc-2", "version_id": "v1"}
    hdr.write_text("HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 5-14/1000\r\nETag: \"abc-2\"\r\n"
                   "x-amz-version-id: v1\r\n\r\n", encoding="latin-1")
    cp.check_response(hdr, body, rsrc, 5, 14)
    expect_fail(lambda: cp.check_response(hdr, body, dict(rsrc, etag="zzz"), 5, 14), "ETag mismatch")
    expect_fail(lambda: cp.check_response(hdr, body, rsrc, 4, 13), "Content-Range mismatch")
    hdr.write_text("HTTP/1.1 200 OK\r\nETag: \"abc-2\"\r\n\r\n", encoding="latin-1")
    expect_fail(lambda: cp.check_response(hdr, body, rsrc, 5, 14), "HTTP 200 whole-file reply")
    for p in d.iterdir():
        p.unlink()
    d.rmdir()
    print(f"selftest ok: edge values {edge} round-trip; synthetic zero_fraction={sem['zero_fraction']:.4f}; "
          f"10 rejection paths fire")
    return 0


if __name__ == "__main__":
    sys.exit(main())
