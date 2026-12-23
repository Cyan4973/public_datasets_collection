#!/usr/bin/env python3
"""Self-test of both FITS walkers, both CON decoders and the rejection paths on a synthetic
JWST i2d-like FITS file (PRIMARY, SCI f32, ERR f32, CON int32 [W,H,1], WHT f32, HDRTAB bintable).
No network."""
from __future__ import annotations

import hashlib
import struct
import sys
import tempfile
from array import array
from pathlib import Path

sys.dont_write_bytecode = True  # keep the recipe directory free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_payload as cp  # noqa: E402
import discover as dv  # noqa: E402
import i2d_fits as fx  # noqa: E402
import verify as vf  # noqa: E402

W, H = 61, 37
NAME = "jw00001-o001_t001_nircam_clear-f277w_i2d.fits"
EDGE32 = [0, 0x2AAAA, 0x15555, 0x7FFFFFFF, -0x80000000, -1, 0x55555555, -0x55555556]


def card(key: str, value) -> bytes:
    if isinstance(value, str) and value not in ("T", "F"):
        text = f"{key:<8}= '{value:<8}'"
    else:
        text = f"{key:<8}= {str(value):>20}"
    return text.ljust(80).encode("ascii")


def header(cards) -> bytes:
    raw = b"".join(card(k, v) for k, v in cards) + b"END".ljust(80)
    return raw + b" " * (fx.padded(len(raw)) - len(raw))


def pad(data: bytes) -> bytes:
    return data + b"\x00" * (fx.padded(len(data)) - len(data))


def synthetic_words(n_inputs: int) -> list[int]:
    """Coverage-like words: alternating module bits, partial words near edges, zero borders."""
    full = (1 << n_inputs) - 1
    a = sum(1 << k for k in range(1, n_inputs, 2))
    b = sum(1 << k for k in range(0, n_inputs, 2))
    out = []
    for r in range(H):
        for c in range(W):
            if r < 2 or c < 3:
                v = 0
            elif c < W // 2:
                v = a & ~(1 << ((r + c) % n_inputs)) if (r * c) % 11 == 0 else a
            else:
                v = b & ~(1 << ((r * 3 + c) % n_inputs)) if (r + c) % 7 == 0 else b
            if r == H - 1:
                v = full & ~(1 << (c % n_inputs))
            out.append(v - (1 << 32) if v >= 1 << 31 else v)
    return out


def build_file(words: list[int], n_inputs: int, con_extra=(), naxis3: int = 1, filename: str = NAME):
    prim = header([("SIMPLE", "T"), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", "T"), ("FILENAME", filename),
                   ("TELESCOP", "JWST"), ("INSTRUME", "NIRCAM"), ("DATAMODL", "ImageModel"),
                   ("PROGRAM", "00001"), ("OBSERVTN", "001"), ("EXP_TYPE", "NRC_IMAGE"), ("MODULE", "MULTIPLE"),
                   ("CHANNEL", "LONG"), ("FILTER", "F277W"), ("PUPIL", "CLEAR"), ("SUBARRAY", "FULL"),
                   ("DATE-OBS", "2023-01-01"), ("CAL_VER", "9.9.9"), ("CRDS_CTX", "jwst_0000.pmap"),
                   ("S_RESAMP", "COMPLETE"), ("NDRIZ", n_inputs // 2), ("PATTTYPE", "INTRAMODULEBOX"),
                   ("NUMDTHPT", 12), ("SUBPXPAT", "STANDARD"), ("EXPRIPAR", "PRIME")])
    f32 = b"\x3f\x80\x00\x00" * (W * H)

    def img(name, bitpix, data, n3=None, extra=()):
        cards = [("XTENSION", "IMAGE"), ("BITPIX", bitpix), ("NAXIS", 3 if n3 else 2), ("NAXIS1", W), ("NAXIS2", H)]
        if n3:
            cards.append(("NAXIS3", n3))
        cards += [("PCOUNT", 0), ("GCOUNT", 1), *extra, ("EXTNAME", name)]
        return header(cards), pad(data)

    con_data = struct.pack(f">{len(words)}i", *words) * naxis3
    hdus = [("SCI",) + img("SCI", -32, f32), ("ERR",) + img("ERR", -32, f32),
            ("CON",) + img("CON", 32, con_data, naxis3, con_extra), ("WHT",) + img("WHT", -32, f32)]
    tab = header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 8), ("NAXIS2", n_inputs),
                  ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 1), ("TTYPE1", "EXPSTART"), ("TFORM1", "D"),
                  ("EXTNAME", "HDRTAB")])
    hdus.append(("HDRTAB", tab, pad(b"\x00" * 8 * n_inputs)))
    buf = prim
    layout = [("PRIMARY", 0, len(prim))]
    con_data_offset = None
    for name, h, d in hdus:
        layout.append((name, len(buf), len(h)))
        if name == "CON":
            con_data_offset = len(buf) + len(h)
        buf += h + d
    return buf, layout, con_data_offset


def materialize(buf: bytes, layout, con_off: int, n_inputs: int, root: Path) -> tuple[Path, Path, dict]:
    d = Path(tempfile.mkdtemp(prefix="pieces_", dir=root))
    concat = b""
    for _, off, ln in layout:
        (d / f"h_{off}.bin").write_bytes(buf[off:off + ln])
        concat += buf[off:off + ln]
    (d / "con.bin").write_bytes(buf[con_off:con_off + W * H * 4])
    con = [x for x in layout if x[0] == "CON"][0]
    src = {"filename": NAME, "url": "https://example.invalid/x", "key": "k", "version_id": "v1", "etag": "e",
           "size_bytes": str(len(buf)), "last_modified": "", "program": "00001", "observation": "001",
           "target_id": "t001", "filter": "F277W", "pupil": "CLEAR", "module": "MULTIPLE",
           "n_inputs": str(n_inputs), "ndriz": str(n_inputs // 2), "date_obs": "2023-01-01", "cal_ver": "9.9.9",
           "crds_ctx": "jwst_0000.pmap", "sdp_ver": "", "con_header_offset": str(con[1]),
           "con_header_len": str(con[2]), "con_data_offset": str(con_off), "naxis1": str(W), "naxis2": str(H),
           "con_bytes": str(W * H * 4), "hdu_layout": ";".join(f"{n}:{o}:{ln}" for n, o, ln in layout),
           "headers_sha256": hashlib.sha256(concat).hexdigest(), "stripe_max": "", "stripe_zero_fraction": "",
           "con_sha256": "", "patttype": "INTRAMODULEBOX", "pridtpts": "", "numdthpt": "12",
           "subpxpat": "STANDARD", "subpxpts": "", "smgrdpat": "", "expripar": "PRIME"}
    tsv = d / "sources.tsv"
    cols = list(src)
    tsv.write_text("\t".join(cols) + "\n" + "\t".join(src[c] for c in cols) + "\n", encoding="utf-8")
    return d, tsv, src


def coverage_plane(h: int, w: int, n_inputs: int, dith: list[tuple[int, int]]) -> array:
    """Drizzle-context-like plane: input k = detector (k % 2) at dither position k // 2."""
    det_w = w // 3
    words = array("i", [0]) * (h * w)
    for k in range(n_inputs):
        dy, dx = dith[(k // 2) % len(dith)]
        x0 = 20 + dx + (k % 2) * (det_w + 15)
        for y in range(20 + dy, min(h, h - 60 + dy)):
            row = y * w
            for x in range(x0, min(w, x0 + det_w)):
                words[row + x] |= 1 << k
    return words


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except (fx.I2DError, vf.VerifyError, SystemExit):
        return
    raise SystemExit(f"selftest: {what} was not rejected")


def main() -> int:
    # 1. Decode edge values, incl. negative words (bit 31 set) that must stay signed int32.
    raw = struct.pack(f">{len(EDGE32)}i", *EDGE32)
    if raw[16:20] != b"\x80\x00\x00\x00" or raw[4:8] != bytes.fromhex("0002aaaa"):
        raise SystemExit("selftest: synthetic BE encoding wrong")
    le = fx.be_to_le_int32(raw)
    if list(struct.unpack(f"<{len(EDGE32)}i", le)) != EDGE32:
        raise SystemExit("selftest: be_to_le_int32 is not value-preserving")
    ba = bytearray(len(raw))
    ba[0::4], ba[1::4], ba[2::4], ba[3::4] = raw[3::4], raw[2::4], raw[1::4], raw[0::4]
    if bytes(ba) != le:
        raise SystemExit("selftest: byte-slicing decode disagrees")

    root = Path(tempfile.mkdtemp(prefix="i2d_con_selftest_"))
    try:
        for n_inputs in (18, 24, 32):
            words = synthetic_words(n_inputs)
            buf, layout, con_off = build_file(words, n_inputs)
            d, tsv, src = materialize(buf, layout, con_off, n_inputs, root)
            res = cp.check_file(d, tsv, NAME)
            got = array("i")
            got.frombytes(fx.be_to_le_int32(res["raw"]))
            if sys.byteorder == "big":
                got.byteswap()
            if list(got) != words:
                raise SystemExit(f"selftest: build decode differs (n={n_inputs})")
            vle, geo, vn = vf.rederive(d, dict(src, con_sha256=hashlib.sha256(res["raw"]).hexdigest()))
            if vle != fx.be_to_le_int32(res["raw"]) or vn != n_inputs or geo["naxis1"] != W:
                raise SystemExit(f"selftest: verify re-derivation differs (n={n_inputs})")
            vst = vf.stats(vle, vn)
            st = res["stats"]
            if (vst["min"], vst["max"], vst["distinct"], vst["top_value"]) != \
                    (st["min"], st["max"], st["distinct"], st["top_value"]):
                raise SystemExit("selftest: build and verify statistics disagree")
            if n_inputs == 32 and st["min"] >= 0:
                raise SystemExit("selftest: 32-input plane should contain negative words")

        # 2. Dither-template de-duplication (discover key, verify key registry, near-duplicate guard).
        row_a = {"n_inputs": "24", "patttype": "INTRAMODULEBOX", "pridtpts": "4", "numdthpt": "12",
                 "subpxpat": "STANDARD", "subpxpts": "3", "smgrdpat": "", "expripar": "PRIME"}
        if dv.template_key(row_a) != dv.template_key(dict(row_a)) or \
                dv.template_key(row_a) == dv.template_key(dict(row_a, numdthpt="4")):
            raise SystemExit("selftest: discover template key wrong")
        reg: dict = {}
        vf.register_template(reg, dv.template_key(row_a), "a")
        vf.register_template(reg, dv.template_key(dict(row_a, subpxpts="1")), "b")
        expect_fail(lambda: vf.register_template(reg, dv.template_key(dict(row_a)), "c"), "template-duplicate pair")
        ph, pw = 300, 420
        dith_a = [(0, 0), (6, 10), (12, 4), (3, 16)]
        dith_b = [(0, 0), (40, 60), (80, 20), (20, 100)]
        pa = coverage_plane(ph, pw, 24, dith_a)
        pa_shift = array("i", [0]) * (ph * pw)
        for y in range(ph - 3):  # same template, mosaic grid offset by (3, 5) px
            pa_shift[(y + 3) * pw + 5:(y + 4) * pw] = pa[y * pw:(y + 1) * pw - 5]
        pb = coverage_plane(ph, pw, 24, dith_b)
        same, dy, dx = vf.similarity(pa, (ph, pw), pa_shift, (ph, pw))
        diff, _, _ = vf.similarity(pa, (ph, pw), pb, (ph, pw))
        if same < 0.999 or (dy, dx) != (3, 5) or diff >= vf.NEAR_DUP_MAX:
            raise SystemExit(f"selftest: near-duplicate similarity wrong (same={same} at {dy},{dx}; diff={diff})")
        planes = {}
        for name, plane in (("a", pa), ("a_shift", pa_shift), ("b", pb)):
            path = root / f"{name}.i32"
            path.write_bytes(plane.tobytes() if sys.byteorder == "little" else
                             (lambda c: (c.byteswap(), c.tobytes())[1])(array("i", plane)))
            planes[name] = (24, (ph, pw), path)
        vf.near_duplicate_guard({k: planes[k] for k in ("a", "b")})
        expect_fail(lambda: vf.near_duplicate_guard(planes), "near-duplicate CON planes")

        # 3. Rejection paths (n = 20).
        n = 20
        words = synthetic_words(n)
        buf, layout, con_off = build_file(words, n)
        d, tsv, src = materialize(buf, layout, con_off, n, root)
        good = cp.check_file(d, tsv, NAME)
        pinned = dict(src, con_sha256=hashlib.sha256(good["raw"]).hexdigest())
        vf.rederive(d, pinned)
        expect_fail(lambda: vf.rederive(d, src), "verify with an unfrozen con_sha256")
        expect_fail(lambda: vf.rederive(d, dict(src, con_sha256="0" * 64)), "verify with a wrong con_sha256")
        vf.rederive(d, src, plan_sha=pinned["con_sha256"])  # refill row: SHA recorded by download.sh
        expect_fail(lambda: vf.rederive(d, src, plan_sha="0" * 64), "verify with a wrong download_plan SHA-256")
        expect_fail(lambda: vf.rederive(d, dict(pinned, numdthpt="9")), "template cards differ from sources.tsv")
        bad, bl, bo = build_file(words, n, con_extra=[("BZERO", 2147483648)])
        expect_fail(lambda: fx.walk(fx.Pieces({0: bad})), "CON with BZERO")
        bad, bl, bo = build_file(words, n, naxis3=2)
        expect_fail(lambda: fx.walk(fx.Pieces({0: bad})), "CON NAXIS3 = 2")
        expect_fail(lambda: fx.walk(fx.Pieces({0: buf}), "jw00002-o001_t001_nircam_clear-f277w_i2d.fits"),
                    "wrong FILENAME")
        w16 = synthetic_words(16)
        b16, l16, o16 = build_file(w16, 16)
        expect_fail(lambda: fx.check_selection(fx.walk(fx.Pieces({0: b16}))), "16 inputs")
        expect_fail(lambda: cp.con_semantics(fx.be_to_le_int32(struct.pack(f">{len(w16)}i", *w16)), 20),
                    "max word <= 0xFFFF")
        expect_fail(lambda: cp.con_semantics(fx.be_to_le_int32(raw * 100), 20), "bits beyond the input count")
        expect_fail(lambda: cp.con_semantics(fx.be_to_le_int32(struct.pack(">i", 0x2AAAA) * 500), 20),
                    "constant plane")
        expect_fail(lambda: cp.check_layout(cp.load_headers(d, src)[0], dict(src, cal_ver="1.0.0")),
                    "CAL_VER pin mismatch")
        expect_fail(lambda: cp.load_headers(d, dict(src, headers_sha256="0" * 64)), "header SHA-256 mismatch")
        shifted = dict(pinned, con_data_offset=str(int(src["con_data_offset"]) + 2880))
        expect_fail(lambda: vf.rederive(d, shifted), "verify with a wrong CON offset")
        (d / "con.bin").write_bytes(buf[con_off:con_off + W * H * 4 - 4])
        expect_fail(lambda: cp.check_file(d, tsv, NAME), "truncated con.bin")
        hdr = d / "resp.hdr"
        body = d / "resp.body"
        body.write_bytes(b"x" * 10)
        rsrc = {"size_bytes": "1000", "etag": "abc-2", "version_id": "v1"}
        hdr.write_text("HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 5-14/1000\r\nETag: \"abc-2\"\r\n"
                       "x-amz-version-id: v1\r\n\r\n", encoding="latin-1")
        cp.check_response(hdr, body, rsrc, 5, 14)
        expect_fail(lambda: cp.check_response(hdr, body, dict(rsrc, etag="zzz"), 5, 14), "ETag mismatch")
        expect_fail(lambda: cp.check_response(hdr, body, dict(rsrc, version_id="v2"), 5, 14), "version mismatch")
        expect_fail(lambda: cp.check_response(hdr, body, rsrc, 4, 13), "Content-Range mismatch")
        hdr.write_text("HTTP/1.1 200 OK\r\nETag: \"abc-2\"\r\n\r\n", encoding="latin-1")
        expect_fail(lambda: cp.check_response(hdr, body, rsrc, 5, 14), "HTTP 200 whole-file reply")
    finally:
        for p in sorted(root.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        root.rmdir()
    print("selftest ok: signed int32 edge values round-trip (incl. 0x80000000, -1); 18/24/32-input synthetic "
          "mosaics agree across both walkers/decoders; template key / near-duplicate guard (same template "
          f"{same:.3f}, distinct {diff:.3f}); 21 rejection paths fire")
    return 0


if __name__ == "__main__":
    sys.exit(main())
