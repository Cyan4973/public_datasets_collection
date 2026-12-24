#!/usr/bin/env python3
"""Synthetic self-test of the decode path, the block/record policy and the
independent verifier, run before every download/build/verify.

Builds small NETWORK-encoded (big-endian) CDF v3 files with the THEMIS L1 FBK
identity attributes, 8 data blocks (2,048 records) and 8 header blocks: tha_fb2 / tha_fb1
CDF_UINT1 [6] split over several plain VVR leaves (a VXRnext chain plus a
child VXR, leaves written in reverse order with junk between them),
tha_fbk_hed [16], tha_fb2_src, tha_fbk_hed_time, tha_fbk_time,
tha_fbk_srcchar and tha_fbk_fcenter. As in the real 2008-07-14 file, header 1
(src 0) has no data block, so data blocks 1..6 pair with headers 2..7 by
tha_fbk_hed_time (offset -0.09 s), and data block 7 matches no header. Data
block 0 is good but holds one NaN time and one all-zero record, block 1 has
src 6 (e12dc), block 2 config 0x08, block 3 a code 240 in tha_fb2, block 4 a
code 230 in tha_fb1 only, block 5 speed 0x30, block 6 is good, block 7 is
unmatched. Checks that:
  * the cdfrange decode equals the expected bytes and the policy keeps exactly
    blocks 0 and 6 minus the two bad records, with exact drop counts;
  * the independent verifier decodes and filters identically;
  * band streams are the stored columns;
  * a GZIP-compressed tha_fb2, wrong dims, wrong type, a wrong
    Logical_file_id and srcchar[9] != 'scm1' are rejected.
"""
from __future__ import annotations

import calendar
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_fbk as T  # noqa: E402
import verify_samples as V  # noqa: E402
from cdfrange import BytesSource, CDFError, write_synthetic  # noqa: E402

DATE = "20150410"
T0 = calendar.timegm((2015, 4, 10, 0, 10, 6))
NBLK = 8  # data blocks
NHED = 8  # header blocks (header 1 has no data; data block 7 has no header)
NREC = NBLK * 256


def content():
    fb2 = bytearray()
    fb1 = bytearray()
    for r in range(NREC):
        fb2 += bytes((60 + (r * 7 + b * 13) % 50 + 20 * b) % 200 + 1 for b in range(6))
        fb1 += bytes((r * 3 + b * 17) % 190 for b in range(6))
    # data block 0 at T0, data blocks 1.. shifted by one missing 1024-s block;
    # data block 7 sits 500 s away from every header time
    tm = [T0 + 4.0 * r + (1024.0 if r >= 256 else 0.0) + (500.0 if r >= 7 * 256 else 0.0)
          for r in range(NREC)]
    tm[5] = float("nan")
    fb2[6 * 9:6 * 10] = b"\0" * 6
    fb2[6 * (3 * 256 + 17) + 2] = 240
    fb1[6 * (4 * 256 + 100) + 4] = 230
    src = [9, 0, 6, 9, 9, 9, 9, 9]  # per header; header k >= 2 describes data block k - 1
    hed = bytearray()
    for k in range(NHED):
        h = bytearray(16)
        h[12] = 0x08 if k == 3 else 0x32
        h[14] = 0x30 if k == 6 else 0x20
        h[15] = 0x96
        hed += h
    ht = [T0 - 0.09 + 1024.0 * k for k in range(NHED)]
    return bytes(fb2), bytes(fb1), tm, bytes(src), bytes(hed), ht


def build_file(fb2_gzip=False, fb2_dims=(6,), fb2_type=11, file_id=None, scm="scm1") -> tuple[bytes, dict]:
    fb2, fb1, tm, src, hed, ht = content()
    if fb2_dims != (6,):
        fb2 = fb2[:NREC * fb2_dims[0]]
    names = ["v1", "v2", "v3", "v4", "v5", "v6", "e12dc", "e34dc", "e56dc", scm] + [""] * 22
    srcchar = b"".join(n.encode().ljust(7, b" ") for n in names)
    variables = [
        {"name": "tha_fb1", "dtype": 11, "dims": [6], "records": fb1, "nrec": NREC,
         "split": [NREC], "gzip": False},
        {"name": "tha_fb2", "dtype": fb2_type, "dims": list(fb2_dims), "records": fb2, "nrec": NREC,
         "split": [500, 300, 700, 548], "gzip": fb2_gzip},
        {"name": "tha_fb2_src", "dtype": 11, "dims": [], "records": src, "nrec": NHED,
         "split": [4, 4], "gzip": False},
        {"name": "tha_fbk_srcchar", "dtype": 51, "dims": [224], "records": srcchar, "nrec": 1,
         "split": [1], "gzip": False},
        {"name": "tha_fbk_fcenter", "dtype": 21, "dims": [6],
         "records": struct.pack(">6f", *T.FCENTER_HZ), "nrec": 1, "split": [1], "gzip": False},
        {"name": "tha_fbk_time", "dtype": 22, "dims": [],
         "records": struct.pack(f">{NREC}d", *tm), "nrec": NREC, "split": [1000, 1048], "gzip": False},
        {"name": "tha_fbk_hed", "dtype": 11, "dims": [16], "records": hed, "nrec": NHED,
         "split": [NHED], "gzip": False},
        {"name": "tha_fbk_hed_time", "dtype": 22, "dims": [],
         "records": struct.pack(f">{NHED}d", *ht), "nrec": NHED, "split": [3, 5], "gzip": False},
    ]
    gattrs = [("Project", "themis"), ("Source_name", "tha>THEMIS Probe A"),
              ("Data_type", "l1>L1 raw data"), ("Descriptor", "fbk>Filter Bank and HF data"),
              ("Logical_source", "tha_l1_fbk"),
              ("Logical_file_id", file_id or "tha_l1_fbk_00000000_v01"),
              ("Generated_by", "THEMIS SOC"), ("Rules_of_use", "Open Data for Scientific Use")]
    vattrs = [("FILLVAL", "tha_fb2", 11, b"\xff", 1), ("FILLVAL", "tha_fb1", 11, b"\xff", 1),
              ("CATDESC", "tha_fb2", 51, b"[ADC UNITS ONLY] Source #2, Raw Spectra", 39)]
    blob = write_synthetic(variables, gattrs, vattrs, encoding=1)
    keep = bytearray()
    for k in (0, 6):
        for i in range(256):
            r = k * 256 + i
            if r in (5, 9):
                continue
            keep += fb2[6 * r:6 * r + 6]
    counts = {"source_records": NREC, "source_blocks": NBLK, "header_blocks": NHED,
              "dropped_unmatched_blocks": 1, "shifted_blocks": 6, "kept_records": 510, "kept_blocks": 2,
              "dropped_src_blocks": 1, "dropped_config_blocks": 1, "dropped_speed_blocks": 1,
              "dropped_corrupt_blocks": 2, "dropped_time_records": 1, "dropped_zero_records": 1,
              "src_blocks": {"6": 1, "9": 6}, "config_blocks": {"0x08": 1, "0x32": 6}}
    return blob, {"fb2": fb2, "kept": bytes(keep), "counts": counts}


def expect_fail(blob: bytes, what: str) -> None:
    try:
        T.open_day(BytesSource(blob), len(blob), DATE)
    except CDFError:
        return
    raise SystemExit(f"selftest: {what} was not rejected")


def main() -> int:
    blob, info = build_file()
    d = T.decode_day(BytesSource(blob), len(blob), DATE)
    if d["fb2"] != info["fb2"]:
        raise SystemExit("selftest: tha_fb2 decode mismatch")
    kept, counts = T.apply_policy(d, DATE)
    if kept != info["kept"] or counts != info["counts"]:
        raise SystemExit(f"selftest: policy mismatch {counts} vs {info['counts']}")
    for f in T.SERIES:
        col = bytes(info["kept"][6 * i + f - 1] for i in range(len(info["kept"]) // 6))
        if T.band_stream(kept, f) != col:
            raise SystemExit(f"selftest: band {f} stream is not the stored column")
    vd = V.independent_decode(V.Whole(blob))
    for k in ("fb2", "fb1", "hed", "src", "hed_time"):
        if vd[k] != d[k]:
            raise SystemExit(f"selftest: independent decode of {k} differs")
    if [x for x in vd["time"] if x == x] != [x for x in d["time"] if x == x]:
        raise SystemExit("selftest: independent time decode differs")
    vkept, vcnt = V.filter_records(vd, DATE)
    if vkept != kept or any(vcnt[k] != counts[k] for k in vcnt):
        raise SystemExit(f"selftest: independent filter disagrees {vcnt}")
    st = T.sample_stats(T.band_stream(kept, 3) * 3)
    if V.check_values(T.band_stream(kept, 3) * 3, "synthetic") != st:
        raise SystemExit("selftest: stats disagree")
    T.MIN_KEPT_RECORDS, saved = 100, T.MIN_KEPT_RECORDS
    try:
        if T.skip_reason(kept) is not None:
            raise SystemExit(f"selftest: synthetic day unexpectedly skipped: {T.skip_reason(kept)}")
    finally:
        T.MIN_KEPT_RECORDS = saved
    if T.skip_reason(kept) is None:
        raise SystemExit("selftest: short day not skipped")
    # The same file under its own Logical_file_id is accepted too.
    T.open_day(BytesSource(build_file(file_id=f"tha_l1_fbk_{DATE}_v01")[0]), len(blob), DATE)
    for bad, what in ((build_file(fb2_gzip=True)[0], "GZIP-compressed tha_fb2"),
                      (build_file(fb2_dims=(5,))[0], "5-band tha_fb2"),
                      (build_file(fb2_type=12)[0], "CDF_UINT2 tha_fb2"),
                      (build_file(file_id="tha_l1_fbk_20150411_v01")[0], "wrong Logical_file_id"),
                      (build_file(scm="scm2")[0], "srcchar[9] != scm1")):
        expect_fail(bad, what)
    try:
        V.independent_decode(V.Whole(build_file(fb2_gzip=True)[0]))
        raise SystemExit("selftest: verifier accepted a compressed variable")
    except V.VerifyError:
        pass
    print(f"selftest ok: {len(blob)}-byte synthetic CDF, {NBLK} data / {NHED} header blocks, kept "
          f"{counts['kept_records']}/{NREC} records, verifier agrees")
    return 0


if __name__ == "__main__":
    sys.exit(main())
