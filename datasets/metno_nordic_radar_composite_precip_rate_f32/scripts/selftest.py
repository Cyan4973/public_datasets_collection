#!/usr/bin/env python3
"""Synthetic self-test of both DAP2 frame parsers (build and verify paths).

Builds a full-size synthetic .dods response (exact DDS header, XDR counts,
a lattice of positive rates, exact zeros, a fill block, the time map and the
1 km nordiclcc Yc/Xc maps), checks that metno_radar.decode_frame and
verify_radar.parse_dods both accept it and agree bit-for-bit, and that
corrupted variants (HTML body, truncation, wrong epoch, NaN, negative value,
wrong grid) are rejected.
"""
import array
import contextlib
import io
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import metno_radar as mr  # noqa: E402
import verify_radar as vr  # noqa: E402

ROW = {
    "date": "20230615",
    "rel_path": mr.rel_for("20230615"),
    "time_index": "144",
    "epoch": "1686830400",
    "catalog_size_mb": "0", "catalog_modified": "-", "node_count": "35", "missing_nodes": "-",
}
EPOCH = 1686830400  # 2023-06-15T12:00:00Z
FILL_BE = bytes.fromhex("7cf00000")


def synth_words():
    # deterministic pattern: ~35% fill (first rows), ~45% zero, rest lattice
    lattice = [struct.unpack(">I", struct.pack(">f", 0.05 * (1.12 ** k)))[0] for k in range(60)]
    w = array.array("I", [0]) * mr.N
    nfill = int(mr.N * 0.35)
    for i in range(nfill):
        w[i] = mr.FILL_WORD
    x = 12345
    for i in range(nfill, mr.N):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        r = x >> 16
        if r % 100 < 30:
            w[i] = lattice[r % 60]
    return w


def make_blob(words, epoch=EPOCH, yc0=1125000.0):
    be = array.array("I", words)
    if sys.byteorder == "little":
        be.byteswap()
    out = bytearray(mr.expected_dds(ROW))
    out += struct.pack(">II", mr.N, mr.N) + be.tobytes()
    out += struct.pack(">IIi", 1, 1, epoch)
    out += struct.pack(">II", mr.NY, mr.NY) + struct.pack(">%df" % mr.NY, *[yc0 - 1000.0 * j for j in range(mr.NY)])
    out += struct.pack(">II", mr.NX, mr.NX) + struct.pack(">%df" % mr.NX, *[-796000.0 + 1000.0 * i for i in range(mr.NX)])
    return bytes(out)


def expect_reject(fn, label):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            fn()
    except SystemExit as e:
        if e.code:
            return
    raise AssertionError("corrupted input accepted: " + label)


def main():
    words = synth_words()
    good = make_blob(words)
    assert len(good) - len(mr.expected_dds(ROW)) == mr.PAYLOAD_LEN
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "f.dods")
        open(p, "wb").write(good)
        dec, st = mr.decode_frame(p, ROW)
        assert dec == words, "build decoder changed bits"
        data_be, epoch = vr.parse_dods(p, ROW["rel_path"])
        assert epoch == EPOCH
        le = dec.tobytes() if sys.byteorder == "little" else None
        if le is not None:
            for lane in range(4):
                assert le[lane::4] == data_be[3 - lane::4], "lane mismatch"
        assert st["fill_count"] == int(mr.N * 0.35)
        assert st["distinct_positive_values"] == 60
        assert abs(st["max_valid"] - struct.unpack(">f", struct.pack(">f", 0.05 * 1.12 ** 59))[0]) == 0

        def write(b):
            open(p, "wb").write(b)

        bad = [
            ("html", b"<html><body>kErrorParseHeader</body></html>"),
            ("truncated", good[:-100]),
            ("epoch", make_blob(words, epoch=EPOCH + 300)),
            ("grid", make_blob(words, yc0=1126000.0)),
        ]
        w2 = array.array("I", words)
        w2[mr.N - 1] = 0x7FC00000
        bad.append(("nan", make_blob(w2)))
        w3 = array.array("I", words)
        w3[mr.N - 1] = 0xBF800000
        bad.append(("negative", make_blob(w3)))
        w4 = array.array("I", words)
        for i in range(mr.N):
            if w4[i] != mr.FILL_WORD:
                w4[i] = 0
        bad.append(("all-dry", make_blob(w4)))
        for label, blob in bad:
            write(blob)
            expect_reject(lambda: mr.decode_frame(p, ROW), "build/" + label)
            if label in ("html", "truncated", "grid"):
                expect_reject(lambda: vr.parse_dods(p, ROW["rel_path"]), "verify/" + label)
    print("selftest ok: synthetic DAP2 frame decoded bit-exactly by both parsers; 7 corruptions rejected")


if __name__ == "__main__":
    main()
