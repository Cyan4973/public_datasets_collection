#!/usr/bin/env python3
"""Synthetic self-test for the Polar VIS Earth Camera recipe.

Builds small Polar-VIS-like CDF v3 files (NETWORK encoding = big-endian
values, column-major, single file) with the cdfrange synthetic writer:
Image_Counts CDF_UINT1 [256,256] in GZIP CVVRs (one record per CVVR, as in the
real files), a non-record-varying Sensor, and per-record Epoch (CDF_EPOCH),
D_Qual (CDF_INT4), Filter (CDF_INT4 [2]) and Int_Time_Half (CDF_DOUBLE).
Frames exercise every policy branch (filter, quality bits and FILLVAL, fill
block, near-constant and low-diversity frames) and the 160-frame thinning.
Checks that the build extractor (polar_vis.extract via cdfrange) and the
independent verifier (verify_samples.derive) agree byte for byte and field
for field with the expected policy, and that structural violations are
rejected by both.
"""
from __future__ import annotations

import datetime
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import polar_vis  # noqa: E402
import verify_samples  # noqa: E402
from cdfrange import CDF, BytesSource, CDFError, write_synthetic  # noqa: E402

DATE = "20000601"
NAME = f"po_earth-camera-full_vis_{DATE}_v01.cdf"
DAY_MS = float(((datetime.datetime(2000, 6, 1) - datetime.datetime(1, 1, 1)).days + 366) * 86400000)  # CDF_EPOCH


def make(frames, meta, sensor=0, encoding=1, cdr_flags=2, dims=(256, 256), catdesc=None, gz=True, table=None):
    n = len(frames)
    variables = [
        {"name": "Image_Counts", "dtype": 11, "dims": list(dims), "records": b"".join(frames), "nrec": n,
         "split": [1] * n, "gzip": gz},
        {"name": "Sensor", "dtype": 11, "dims": [], "records": bytes([sensor]), "nrec": 1, "split": [1],
         "gzip": gz, "recvary": False},
    ]
    variables.append({"name": "ExpandedCount", "dtype": 21, "dims": [256], "nrec": 1, "split": [1], "gzip": gz,
                      "recvary": False, "records": struct.pack(">256f", *(table or polar_vis.expanded_count_table()))})
    for name, dt, fmt, dd in (("Epoch", 31, ">d", []), ("D_Qual", 4, ">i", []), ("Filter", 4, ">2i", [2]),
                              ("Int_Time_Half", 22, ">d", [])):
        vals = meta[name]
        recs = b"".join(struct.pack(fmt, *(v if isinstance(v, tuple) else (v,))) for v in vals)
        variables.append({"name": name, "dtype": dt, "dims": dd, "nrec": n, "split": [n // 2, n - n // 2],
                          "records": recs, "gzip": gz})
    gattrs = [("Logical_source", "po_earth-camera-full_vis"), ("Logical_file_id", NAME[:-4]),
              ("Source_name", "POLAR>Polar Plasma Laboratory"), ("Descriptor", "VIS>Visible Imaging System")]
    cd = catdesc or "256 x 256 Ultra-Violet Image (quasi-logarithmically compressed counts)"
    vattrs = [("FILLVAL", "Image_Counts", 11, b"\xff", 1), ("UNITS", "Image_Counts", 51, b"Counts", 6),
              ("DEPEND_1", "Image_Counts", 51, b"image_column", 12),
              ("DEPEND_2", "Image_Counts", 51, b"image_row", 9),
              ("CATDESC", "Image_Counts", 51, cd.encode(), len(cd))]
    return write_synthetic(variables, gattrs, vattrs, encoding=encoding, cdr_flags=cdr_flags)


def scenario():
    rng = random.Random(1996)
    base = bytes(min(254, int(abs(rng.gauss(60, 25)))) for _ in range(polar_vis.FRAME))
    frames, meta = [], {"Epoch": [], "D_Qual": [], "Filter": [], "Int_Time_Half": []}
    expect = {"dropped_filter": 0, "dropped_quality": 0, "dropped_fill_block": 0, "dropped_flat": 0}
    for r in range(200):
        k = (r * 7919) % polar_vis.FRAME
        f = bytearray(base[k:] + base[:k])
        f[r % 256] = 255  # a few overflow codes stay (allowed)
        for row in range(256):
            f[row * 256] = 186  # leftmost-column marker, native content
        filt, dq = (0, 1304), 0
        if r == 3:
            filt = (3, 4500)
            expect["dropped_filter"] += 1
        elif r in (5, 6, 7):
            dq = {5: 4, 6: 1, 7: -2147483648}[r]
            expect["dropped_quality"] += 1
        elif r == 9:
            f[:3000] = b"\xff" * 3000
            expect["dropped_fill_block"] += 1
        elif r == 11:
            f[:int(0.81 * polar_vis.FRAME)] = bytes(int(0.81 * polar_vis.FRAME))
            expect["dropped_flat"] += 1
        elif r == 13:
            f = bytearray(v % 20 for v in f)
            expect["dropped_flat"] += 1
        elif r == 15:
            f[:2048] = b"\xff" * 2048  # exactly at the limit (minus other 255s below) -> kept
            f[2048:] = bytes(v if v != 255 else 254 for v in f[2048:])
        frames.append(bytes(f))
        meta["Epoch"].append(DAY_MS + 3600000.0 + r * 54000.0)
        meta["D_Qual"].append(dq)
        meta["Filter"].append(filt)
        meta["Int_Time_Half"].append(18000.0)
    return frames, meta, expect


def src_of(blob: bytes) -> dict:
    return {"year": DATE[:4], "date": DATE, "key": polar_vis.KEY_PREFIX + f"{DATE[:4]}/{NAME}",
            "size": len(blob), "name": NAME}


def run_both(blob: bytes, tmp: Path):
    p = tmp / NAME
    p.write_bytes(blob)
    s = src_of(blob)
    a, sa = polar_vis.extract(polar_vis.open_cdf(p, s), s)
    b, sb = verify_samples.derive(p, DATE)
    return a, sa, b, sb


def expect_reject(blob: bytes, tmp: Path, what: str) -> None:
    p = tmp / NAME
    p.write_bytes(blob)
    s = src_of(blob)
    try:
        polar_vis.extract(polar_vis.open_cdf(p, s), s)
    except (CDFError, ValueError):
        pass
    else:
        raise SystemExit(f"selftest: extractor accepted {what}")
    try:
        verify_samples.derive(p, DATE)
    except (ValueError, OSError, struct.error):
        pass
    else:
        if what != "wrong CATDESC":  # the verifier does not re-check text attributes
            raise SystemExit(f"selftest: verifier accepted {what}")


def main() -> int:
    frames, meta, expect = scenario()
    blob = make(frames, meta)
    c = CDF(BytesSource(blob), len(blob))
    assert c.encoding == 1 and not c.row_major and c.read_raw("Image_Counts") == b"".join(frames)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        a, sa, b, sb = run_both(blob, tmp)
        cands = 200 - sum(expect.values())
        want = {"source_records": 200, **expect, "candidates": cands, "selected": 160}
        if sa != want or sb != want:
            raise SystemExit(f"selftest: stats {sa} / {sb} != {want}")
        kept_records = [r for r in range(200) if r not in (3, 5, 6, 7, 9, 11, 13)]
        pick = [kept_records[((2 * j + 1) * cands) // 320] for j in range(160)]
        if [x["record"] for x in a] != pick or [x[0] for x in b] != pick:
            raise SystemExit("selftest: thinning picked unexpected records")
        for x, (r, f, m) in zip(a, b):
            if x["bytes"] != f or x["bytes"] != frames[r]:
                raise SystemExit(f"selftest: frame {r} bytes differ")
            for k, v in m.items():
                if x[k] != v:
                    raise SystemExit(f"selftest: frame {r} field {k} {x[k]!r} != {v!r}")
        if 15 in pick and a[pick.index(15)]["count_255"] != 2048:
            raise SystemExit("selftest: fill-limit frame miscounted")
        if a[0]["epoch_utc"] != "2000-06-01T01:00:00.000Z" or a[0]["filter_wavelength_angstrom"] != 1304:
            raise SystemExit(f"selftest: epoch/filter decode wrong: {a[0]['epoch_utc']}")
        # small day: all candidates kept
        a2, sa2, b2, sb2 = run_both(make(frames[:20], {k: v[:20] for k, v in meta.items()}), tmp)
        if sa2 != sb2 or sa2["selected"] != sa2["candidates"] or [x["record"] for x in a2] != [x[0] for x in b2]:
            raise SystemExit(f"selftest: small-day selection mismatch {sa2} {sb2}")
        # uncompressed variant decodes identically
        a3, _, b3, _ = run_both(make(frames[:20], {k: v[:20] for k, v in meta.items()}, gz=False), tmp)
        if [x["bytes"] for x in a3] != [x["bytes"] for x in a2] or [x[1] for x in b3] != [x[1] for x in b2]:
            raise SystemExit("selftest: plain VVR variant differs")
        small = (frames[:20], {k: v[:20] for k, v in meta.items()})
        expect_reject(make(*small, sensor=1), tmp, "Sensor 1")
        expect_reject(make(*small, encoding=6), tmp, "IBMPC encoding")
        expect_reject(make(*small, cdr_flags=3), tmp, "row-major file")
        expect_reject(make([f[:32768] for f in small[0]], small[1], dims=(128, 256)), tmp, "wrong dims")
        expect_reject(make(*small, catdesc="256 x 256 image"), tmp, "wrong CATDESC")
        expect_reject(make(*small, table=[float(v) for v in range(256)]), tmp, "other ExpandedCount table")
        bad_meta = {k: list(v) for k, v in small[1].items()}
        bad_meta["Epoch"][4] = DAY_MS + 2 * 86400000.0
        expect_reject(make(small[0], bad_meta), tmp, "Epoch outside the day")
        good = bytearray(make(*small))
        i = good.find(b"\x1f\x8b\x08")
        good[i + 40:i + 60] = b"\x00" * 20
        expect_reject(bytes(good), tmp, "corrupted gzip member")
    print("selftest ok: extractor and verifier agree on 160/193 thinned frames; policy, plain VVR and "
          "8 rejection cases checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
