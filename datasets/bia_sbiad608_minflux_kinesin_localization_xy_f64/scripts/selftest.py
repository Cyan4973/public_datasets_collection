#!/usr/bin/env python3
"""Offline self-test: synthetic Imspector-style structured npy files (both the
2021 718-byte and 2022 830-byte schemas, npy v1.0 and v2.0 headers) inside a
Deflate zip, run through build_samples.extract_member and
verify_samples.rederive, and compared with the expected x,y values.

usage: selftest.py WORK_DIR   (WORK_DIR must be a scratch directory)
"""
from __future__ import annotations

import math
import os
import random
import struct
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_samples  # noqa: E402
import verify_samples  # noqa: E402
from npy_struct import layout  # noqa: E402

ITR_2022 = [("itr", "<i4"), ("tic", "<u8"), ("loc", "<f8", (3,)), ("lnc", "<f8", (3,)), ("eco", "<i4"),
            ("ecc", "<i4"), ("efo", "<f8"), ("efc", "<f8"), ("sta", "<i4"), ("cfr", "<f8"), ("dcr", "<f8"),
            ("ext", "<f8", (3,)), ("gvy", "<f8"), ("gvx", "<f8"), ("eoy", "<f8"), ("eox", "<f8"), ("dmz", "<f8"),
            ("lcy", "<f8"), ("lcx", "<f8"), ("lcz", "<f8"), ("fbg", "<f8")]
ITR_2021 = [e for e in ITR_2022 if e[0] != "lnc"]
ITR_2021 = [("tic", "<u4") if e[0] == "tic" else e for e in ITR_2021]
TOP = [("sqi", "<u4"), ("gri", "<u4"), ("tim", "<f8"), ("tid", "<i4"), ("vld", "|b1"), ("act", "|b1"),
       ("dos", "<i4"), ("sky", "<i4")]


def descr_for(itr):
    return [("itr", itr, (4,))] + TOP


def pack_scalar(code, v):
    return struct.pack({"<i4": "<i", "<u4": "<I", "<u8": "<Q", "<f8": "<d", "|b1": "<?"}[code], v)


def make_npy(descr, records, version):
    """records: list of dict(itr=[dict per iteration], top fields...)"""
    hdr = "{'descr': %r, 'fortran_order': False, 'shape': (%d,), }" % (descr, len(records))
    pre = 10 if version == 1 else 12
    total = pre + len(hdr) + 1
    pad = (64 - total % 64) % 64
    hdr = hdr + " " * pad + "\n"
    out = bytearray(b"\x93NUMPY" + bytes([version, 0]))
    out += struct.pack("<H", len(hdr)) if version == 1 else struct.pack("<I", len(hdr))
    out += hdr.encode("latin1")
    itr_descr = descr[0][1]
    for rec in records:
        for k in range(4):
            it = rec["itr"][k]
            for e in itr_descr:
                name, code = e[0], e[1]
                if len(e) == 3:
                    for v in it[name]:
                        out += pack_scalar(code, v)
                else:
                    out += pack_scalar(code, it[name])
        for name, code in TOP:
            out += pack_scalar(code, rec[name])
    return bytes(out)


def synth_records(rng, n, itr_descr, invalid_every):
    recs, expect = [], []
    x0, y0 = rng.uniform(-5e-6, 5e-6), rng.uniform(-5e-6, 5e-6)
    for i in range(n):
        vld = (i % invalid_every) != 3
        its = []
        for k in range(4):
            it = {}
            for e in itr_descr:
                name, code = e[0], e[1]
                if len(e) == 3:
                    it[name] = [rng.uniform(-1, 1) for _ in range(3)]
                elif code == "<f8":
                    it[name] = rng.uniform(-1, 1)
                else:
                    it[name] = rng.randrange(0, 1000)
            it["itr"] = k
            # earlier iterations carry decoy positions; only k == 3 must be taken
            it["loc"] = [x0 + rng.gauss(0, 4e-9) + k * 1e-7, y0 + rng.gauss(0, 4e-9) - k * 1e-7, 0.0]
            if not vld:
                it["loc"] = [math.nan, math.nan, math.nan]
            its.append(it)
        x0 += 8e-9 if i % 50 == 0 else 0.0
        rec = {"itr": its, "sqi": i, "gri": 0, "tim": i * 1e-3, "tid": i // 400, "vld": vld, "act": True,
               "dos": 0, "sky": 0}
        recs.append(rec)
        if vld:
            expect.extend(its[3]["loc"][:2])
    return recs, expect


def main():
    work = sys.argv[1]
    os.makedirs(work, exist_ok=True)
    rng = random.Random(608)
    # layout sanity against the real Imspector item sizes
    assert layout(descr_for(ITR_2022))[1] == 830, layout(descr_for(ITR_2022))[1]
    assert layout(descr_for(ITR_2021))[1] == 718, layout(descr_for(ITR_2021))[1]
    cases = [("a/2022_v1.npy", ITR_2022, 1, 1500, 7), ("b_2021_v1.npy", ITR_2021, 1, 1300, 5),
             ("c_2022_v2.npy", ITR_2022, 2, 900, 11)]
    zpath = os.path.join(work, "synthetic.zip")
    expects, rows = {}, {}
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, itr, ver, n, inv in cases:
            recs, exp = synth_records(rng, n, itr, inv)
            blob = make_npy(descr_for(itr), recs, ver)
            zf.writestr(name, blob)
            expects[name] = exp
            hb = len(blob) - n * layout(descr_for(itr))[1]
            rows[name] = {"n_records": n, "itemsize": layout(descr_for(itr))[1], "uncompressed_size": len(blob),
                          "last_itr_index": 3, "header_bytes": hb}
    with zipfile.ZipFile(zpath) as zf:
        for name, _, _, n, _ in cases:
            info, last, vals, n_rec, n_valid, n_tid = build_samples.extract_member(zf, name, rows[name])
            assert last == 3 and n_rec == n, (last, n_rec)
            assert list(vals) == expects[name], name
            assert n_valid * 2 == len(expects[name])
            raw2, n_valid2, n_rec2 = verify_samples.rederive(zf, name)
            assert raw2 == vals.tobytes() and n_valid2 == n_valid and n_rec2 == n
            print(f"selftest ok {name} itemsize={info['itemsize']} version={info['version']} "
                  f"records={n_rec} valid={n_valid} tracks={n_tid}")
    # negative cases: wrong last-iteration index, non-zero z
    bad = dict(rows["b_2021_v1.npy"], last_itr_index=2)
    with zipfile.ZipFile(zpath) as zf:
        try:
            build_samples.extract_member(zf, "b_2021_v1.npy", bad)
        except ValueError as exc:
            print("selftest ok: rejected wrong itr index:", str(exc)[:60])
        else:
            raise AssertionError("wrong itr index not rejected")
    recs, _ = synth_records(rng, 600, ITR_2022, 9)
    recs[10]["itr"][3]["loc"][2] = 1e-9
    zbad = os.path.join(work, "bad.zip")
    blob = make_npy(descr_for(ITR_2022), recs, 1)
    with zipfile.ZipFile(zbad, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("z.npy", blob)
    with zipfile.ZipFile(zbad) as zf:
        try:
            build_samples.extract_member(zf, "z.npy", {"n_records": 600, "itemsize": 830,
                                                       "uncompressed_size": len(blob), "last_itr_index": 3})
        except ValueError as exc:
            print("selftest ok: rejected non-zero z:", str(exc)[:60])
        else:
            raise AssertionError("non-zero z not rejected")
    print("selftest passed")


if __name__ == "__main__":
    main()
