#!/usr/bin/env python3
"""Synthetic self-test of the CDF v2.6 reader (cdf2.py), the range planner and
frame policy (sai.py) and the independent walker (verify_samples.py).

Builds a small NETWORK-encoded column-major CDF v2.6 with the variables the
recipe reads (Image_Counts split over several gzip CVVRs reached through a VXR
chain plus a child VXR, Filter, Epoch as plain VVRs, a non-record-varying
ExpandedCount), then:
  1. decodes it whole (BytesSource) and checks every value;
  2. simulates download.sh: starting from an empty 16 KiB block cache, asks
     the planner for missing runs and "fetches" them from the synthetic bytes
     until nothing is missing (must take > 1 round and stay sparse);
  3. runs the frame policy and checks which records survive;
  4. runs the independent walker of verify_samples.py on the same cache and
     compares its frames and drop counts;
  5. checks that a restrictive global attribute and a foreign ExpandedCount
     table are rejected.
"""
from __future__ import annotations

import datetime
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cdf2  # noqa: E402
import sai  # noqa: E402
import verify_samples as vs  # noqa: E402


def epoch_ms(dt: datetime.datetime) -> float:
    return (dt - datetime.datetime(1, 1, 1)).total_seconds() * 1000.0 + 366 * 86400000


def make_frames(rng: random.Random) -> list[bytes]:
    frames = []
    for k in range(9):
        b = bytearray(rng.choice(range(0, 60)) if (i % 7) else 0 for i in range(sai.FRAME))
        frames.append(bytes(b))
    frames[3] = bytes([200]) + frames[3][1:]          # overflow code
    frames[4] = bytes([5] * (sai.FRAME - 10)) + bytes(range(10))  # flat
    frames[6] = frames[0]                              # duplicate of record 0
    return frames


def build(gattr_extra=None, ec=None, date="19850321"):
    rng = random.Random(7)
    frames = make_frames(rng)
    n = len(frames)
    filt = [(12, 1300)] * n
    filt[1] = (2, 1310)
    d0 = datetime.datetime.strptime(date, "%Y%m%d")
    ep = [epoch_ms(d0 + datetime.timedelta(minutes=10 * i, milliseconds=123)) for i in range(n)]
    ep[5] = epoch_ms(d0 - datetime.timedelta(minutes=3))   # outside the file day
    ec = ec if ec is not None else sai.expanded_count_table()
    variables = [
        {"name": "Epoch", "dtype": 31, "dims": [], "records": struct.pack(f">{n}d", *ep), "nrec": n,
         "split": [n], "gzip": False},
        {"name": "Image_Counts", "dtype": 11, "dims": [sai.NCOL, sai.NROW], "records": b"".join(frames),
         "nrec": n, "split": [4, 3, 2], "gzip": True},
        {"name": "Filter", "dtype": 4, "dims": [2], "records": b"".join(struct.pack(">2i", *f) for f in filt),
         "nrec": n, "split": [5, 4], "gzip": True},
        {"name": "ExpandedCount", "dtype": 21, "dims": [128], "records": struct.pack(">128f", *ec), "nrec": 1,
         "split": [1], "gzip": True, "recvary": False},
    ]
    gattrs = [("Project", "DE>Dynamics Explorer Program"), ("Source_name", "DE-1>Dynamics Explorer 1"),
              ("Descriptor", "SAI>Spin-Scan Auroral Imager"), ("Data_type", "UV>Ultraviolet Images"),
              ("Logical_file_id", f"DE_UV_SAI_{date}_V01"), ("TEXT", "Instrument functional description")]
    if gattr_extra:
        gattrs.append(gattr_extra)
    vattrs = [("FILLVAL", "Image_Counts", 11, bytes([255]), 1), ("UNITS", "Image_Counts", 51, b"Counts", 6),
              ("DEPEND_0", "Image_Counts", 51, b"Epoch", 5),
              ("DEPEND_1", "Image_Counts", 51, b"image_column", 12),
              ("DEPEND_2", "Image_Counts", 51, b"image_row", 9),
              ("CATDESC", "Image_Counts", 51, b"Ultraviolet Image (quasi-logarithmically compressed counts)", 59)]
    data = cdf2.write_synthetic(variables, gattrs, vattrs, encoding=1, cdr_flags=2)
    return data, frames, filt, ep


def simulate_download(data: bytes, root: Path, src: dict) -> int:
    rounds = 0
    while True:
        sp = cdf2.SparseSource(root, len(data), sai.BLOCK)
        miss = sai.missing_blocks(sp, src)
        if not miss:
            return rounds
        rounds += 1
        assert rounds < 12, "planner does not converge"
        for a, c in cdf2.coalesce(miss):
            lo, hi = a * sai.BLOCK, min((a + c) * sai.BLOCK, len(data))
            root.mkdir(parents=True, exist_ok=True)
            (root / f"{a}_{c}.bin").write_bytes(data[lo:hi])


def main() -> int:
    date = "19850321"
    data, frames, filt, ep = build(date=date)
    # A large unrelated tail (like the f4 geolocation arrays) that must never be fetched.
    tail = bytes(random.Random(1).getrandbits(8) for _ in range(400000))
    gdr = struct.unpack_from(">i", data, 16)[0]
    data = data + tail
    data = data[:gdr + 20] + struct.pack(">i", len(data)) + data[gdr + 24:]
    src = {"name": f"de_uv_sai_{date}_v01.cdf", "date": date, "year": date[:4], "size": len(data),
           "stem": f"de_uv_sai_{date}_v01"}

    # 1. whole-file decode
    c = cdf2.CDF(cdf2.BytesSource(data), len(data))
    assert c.version == (2, 6) and c.encoding == 1 and not c.row_major
    assert c.read_raw("Image_Counts") == b"".join(frames)
    assert c.values("Filter") == [x for f in filt for x in f]
    assert c.values("Epoch") == ep
    assert c.values("ExpandedCount") == sai.expanded_count_table()
    assert len(c.leaves("Image_Counts")) == 3
    assert sai.expanded_count_table()[127] == 1984.0 and sai.expanded_count_table()[33] == 34.0
    assert vs.ec_table() == sai.expanded_count_table()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "ranges" / src["stem"]
        # 2. planner loop from an empty cache (initial window shrunk to one block
        #    so that the VXR/CVVR following rounds are exercised)
        saved, sai.INITIAL_BLOCKS = sai.INITIAL_BLOCKS, 1
        rounds = simulate_download(data, root, src)
        sai.INITIAL_BLOCKS = saved
        sp = cdf2.SparseSource(root, len(data), sai.BLOCK)
        cached = sum(p.stat().st_size for p in sp.run_files())
        assert rounds >= 2, rounds
        assert cached < len(data) - 300000, (cached, len(data))
        # 3. frame policy
        cs = cdf2.CDF(sp, len(data))
        kept, st = sai.extract(cs, src)
        assert [k["record"] for k in kept] == [0, 2, 7, 8], [k["record"] for k in kept]
        assert (st["dropped_filter"], st["dropped_overflow"], st["dropped_flat"], st["dropped_time"],
                st["dropped_duplicate"]) == (1, 1, 1, 1, 1), st
        for k in kept:
            assert k["bytes"] == frames[k["record"]]
        # 4. independent walker
        vframes, reasons = vs.derive(vs.Cached(root, len(data)), date)
        assert [f["record"] for f in vframes] == [0, 2, 7, 8]
        assert all(f["bytes"] == frames[f["record"]] for f in vframes)
        for k, f in zip(kept, vframes):
            for key in ("min", "max", "distinct_values", "mode_value", "mode_fraction", "zero_fraction", "sha256"):
                assert k[key] == f[key], key
            assert k["epoch_utc"] == f["epoch"].strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        assert reasons["kept"] == 4 and reasons["dropped_filter"] == 1 and reasons["dropped_time"] == 1
        assert kept[0]["epoch_utc"] == f"{date[:4]}-{date[4:6]}-{date[6:]}T00:00:00.123Z", kept[0]["epoch_utc"]

    # 5. rejections
    bad, *_ = build(gattr_extra=("Rules_of_use", "Restricted until publication"), date=date)
    try:
        sai.extract(cdf2.CDF(cdf2.BytesSource(bad), len(bad)), src)
        raise AssertionError("restrictive notice not rejected")
    except cdf2.CDFError:
        pass
    other = [float(i * 2) for i in range(128)]
    bad, *_ = build(ec=other, date=date)
    try:
        sai.extract(cdf2.CDF(cdf2.BytesSource(bad), len(bad)), src)
        raise AssertionError("foreign ExpandedCount not rejected")
    except cdf2.CDFError:
        pass
    print(f"selftest ok (planner rounds {rounds}, cached {cached} of {len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
