#!/usr/bin/env python3
"""Synthetic self-test of the big-endian CDF range reader, the TWINS checks,
the missing-value policy and the independent verifier. Pure stdlib; no network."""
from __future__ import annotations

import math
import random
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cdfrange  # noqa: E402
import twins  # noqa: E402
import verify_samples  # noqa: E402
from cdfrange import BytesSource, CDFError, MissingRange, SparseSource, coalesce  # noqa: E402

STEM = "twins2_l1_imager_2009050700_v01"
ROW = {"date": "20090507", "stem": STEM}
NREC = 7
REC = twins.REC_VALUES
TEXT = [
    "TWINS (Two Wide-angle Imaging Neutral-atom Spectrometers) is a Mission of Opportunity "
    "under NASA's Small Explorer (SMEX) program.",
    "The data ... from the two NASA-funded science instruments are publicly available to the "
    "scientific research community. See http://twins.swri.edu/",
]


def bef(fmt: str, *vals) -> bytes:
    return struct.pack(">" + fmt, *vals)


def make_values(rng: random.Random, fill_rec: int | None = None, nan_at: int | None = None,
                zero: bool = False, spike_rec: int | None = None) -> list[float]:
    vals = []
    for r in range(NREC):
        for e in range(9):
            for i in range(90):
                for j in range(22):
                    if zero or j < 3 or rng.random() < 0.4:  # fixed FOV mask + no counts
                        vals.append(0.0)
                    else:
                        vals.append(min(rng.lognormvariate(3 - 0.2 * e, 1.7), 9000.0))
    if fill_rec is not None:
        vals[fill_rec * REC + 100] = -1e31
    if spike_rec is not None:
        vals[spike_rec * REC + 200] = 987110.24
        vals[spike_rec * REC + 300] = 14790.0
    if nan_at is not None:
        vals[nan_at] = math.nan
    return vals


def make_file(vals: list[float], *, encoding=1, dims=(9, 90, 22), energy=None, stem=STEM,
              units=twins.UNITS_TEXT, split=(2, 1, 3, 1), plain=frozenset({2}),
              fillval=-1e31, validmax=10000.0, sw=b"Version 3.6\0") -> bytes:
    if encoding == 1:
        recs = bef(f"{len(vals)}d", *vals)
    else:
        recs = struct.pack(f"<{len(vals)}d", *vals)
    energy = energy or twins.EXPECTED_ENERGY
    variables = [
        {"name": "Epoch", "dtype": 31, "dims": [], "records": bef(f"{NREC}d", *range(NREC)),
         "nrec": NREC, "split": [NREC], "gzip": False},
        {"name": "energy_kev", "dtype": 45, "dims": [9], "records": bef("9d", *energy) * NREC,
         "nrec": NREC, "split": [NREC], "gzip": True},
        {"name": "units_of_twins_image", "dtype": 51, "dims": [9], "records": units * 9 * NREC,
         "nrec": NREC, "split": [NREC], "gzip": True},
        {"name": "sw_version", "dtype": 51, "dims": [], "records": sw * NREC,
         "nrec": NREC, "split": [NREC], "gzip": False, "num_elems": len(sw)},
        {"name": "twins_image", "dtype": 45, "dims": list(dims), "records": recs, "nrec": NREC,
         "split": list(split), "gzip": True, "plain": set(plain), "pad": bef("d", -1e30)},
    ]
    variables[2]["num_elems"] = len(units)
    gattrs = [
        ("Project", "TWINS>Two Wide-angle Imaging Neutral-atom Spectrometers"),
        ("Source_name", "TWINS2>Two Wide-angle Imaging Neutral-atom Spectrometers"),
        ("Data_type", "L1>Level 1"),
        ("Descriptor", "IMAGER>image data"),
        ("Data_version", "1"),
        ("PI_affiliation", "Southwest Research Institute"),
        ("TEXT", TEXT[0]), ("TEXT", TEXT[1]),
        ("Logical_source", "twins2_l1_imager"),
        ("Logical_file_id", stem),
    ]
    vattrs = [
        ("FILLVAL", "twins_image", 45, bef("d", fillval), 1),
        ("VALIDMIN", "twins_image", 45, bef("d", 0.0), 1),
        ("VALIDMAX", "twins_image", 45, bef("d", validmax), 1),
        ("UNITS", "twins_image", 51, twins.UNITS_ATTR.encode(), len(twins.UNITS_ATTR)),
        ("DEPEND_0", "twins_image", 51, b"Epoch", 5),
        ("DEPEND_1", "twins_image", 51, b"indexvar9", 9),
        ("CATDESC", "twins_image", 51, b"TWINS Raw Image for all energies", 32),
        ("FIELDNAM", "twins_image", 51, b"twins_raw_image", 15),
    ]
    return cdfrange.write_synthetic(variables, gattrs, vattrs, encoding=encoding)


def fill_runs(root: Path, whole: bytes, block: int, blocks: list[int]) -> None:
    for first, count in coalesce(blocks):
        (root / f"{first}_{count}.bin").write_bytes(
            whole[first * block:min((first + count) * block, len(whole))])


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except (CDFError, verify_samples.VerifyError, ValueError):
        return
    raise AssertionError(f"self-test: {what} was not rejected")


def main() -> int:
    rng = random.Random(20261221)
    assert coalesce([5, 3, 4, 9, 4]) == [(3, 3), (9, 1)]
    vals = make_values(rng)
    le_expect = struct.pack(f"<{len(vals)}d", *vals)
    whole = make_file(vals)

    # 1. Whole-file decode equals the source records (big-endian -> LE), incl. a plain VVR leaf.
    c, le = twins.decode_day(BytesSource(whole), len(whole), ROW)
    assert le == le_expect, "whole-file decode mismatch"
    assert len(c.leaves("twins_image")) == 4
    assert c.zvars["twins_image"].pad == [-1e30]
    assert verify_samples.independent_image(BytesSource(whole)) == le_expect

    # 2. Range planning over small block sizes converges, then decodes the same.
    tmp = Path(tempfile.mkdtemp(prefix="twins_selftest_"))
    try:
        for block in (97, 4096):
            root = tmp / f"b{block}"
            root.mkdir()
            rounds = 0
            while True:
                src = SparseSource(root, len(whole), block)
                miss = twins.plan_day(src, len(whole), ROW)
                if not miss:
                    break
                fill_runs(root, whole, block, miss)
                rounds += 1
                assert rounds < 400, "planning does not converge"
            src = SparseSource(root, len(whole), block)
            _, sle = twins.decode_day(src, len(whole), ROW)
            assert sle == le_expect, "range decode mismatch"
            assert verify_samples.independent_image(src) == le_expect, "independent decoder mismatch"
            cached = sum(p.stat().st_size for p in root.glob("*.bin"))
            assert cached <= len(whole)
            if block == 97:
                victim = sorted(root.glob("*.bin"))[len(list(root.glob("*.bin"))) // 2]
                victim.unlink()
                try:
                    twins.decode_day(SparseSource(root, len(whole), block), len(whole), ROW)
                    raise AssertionError("missing run not detected")
                except MissingRange:
                    pass
            print(f"selftest: block={block} rounds={rounds} cached={cached}/{len(whole)}")
    finally:
        shutil.rmtree(tmp)

    # 3. Missing-value policy: records with FILLVAL/pad are dropped whole; both paths agree.
    kept, st = twins.split_records(le)
    assert kept == le and st["kept_records"] == NREC and st["dropped_fill_records"] == 0
    fvals = make_values(rng, fill_rec=3)
    fle = struct.pack(f"<{len(fvals)}d", *fvals)
    kept, st = twins.split_records(fle)
    vk, nk, vd, vf, vvd, vvv = verify_samples.filter_records(fle)
    assert kept == vk and st["kept_records"] == nk == NREC - 1
    assert st["dropped_fill_records"] == vd == 1 and st["fill_values_dropped"] == vf == 1
    assert st["dropped_validmax_records"] == vvd == 0
    # VALIDMAX: a record with any value > 1e4 is dropped whole; both paths agree.
    svals = make_values(rng, spike_rec=4)
    sle = struct.pack(f"<{len(svals)}d", *svals)
    kept, st = twins.split_records(sle)
    vk, nk, vd, vf, vvd, vvv = verify_samples.filter_records(sle)
    assert kept == vk and st["kept_records"] == nk == NREC - 1 and vd == 0
    assert st["dropped_validmax_records"] == vvd == 1 and st["validmax_values_dropped"] == vvv == 2
    assert kept == sle[:4 * REC * 8] + sle[5 * REC * 8:]
    expect_fail(lambda: verify_samples.check_values(sle, "spike"), "value above VALIDMAX in verify")
    sv = make_file(svals)
    vle, vmax, swv = verify_samples.independent_day(BytesSource(sv))
    assert vle == sle and vmax == 1e4 and swv == "Version 3.6"
    assert twins.sw_version(twins.open_day(BytesSource(sv), len(sv), ROW), "x") == "Version 3.6"
    assert twins.day_skip_reason(kept) is None
    zle = struct.pack(f"<{NREC * REC}d", *make_values(rng, zero=True))
    assert twins.day_skip_reason(twins.split_records(zle)[0]) is not None
    expect_fail(lambda: verify_samples.check_values(zle, "zero"), "all-zero sample in verify")
    nvals = make_values(rng, nan_at=5)
    expect_fail(lambda: twins.split_records(struct.pack(f"<{len(nvals)}d", *nvals)), "NaN value")
    expect_fail(lambda: verify_samples.filter_records(struct.pack(f"<{len(nvals)}d", *nvals)),
                "NaN value (verify)")
    neg = bytearray(le)
    neg[8 * 40:8 * 41] = struct.pack("<d", -3.0)
    expect_fail(lambda: twins.split_records(bytes(neg)), "negative non-fill value")
    expect_fail(lambda: verify_samples.filter_records(bytes(neg)), "negative value (verify)")

    # 4. Rejections: identity, layout, encoding, support grids, compression integrity.
    for what, kw in (("IBMPC encoding", {"encoding": 6}),
                     ("wrong file id", {"stem": "twins2_l1_imager_2009050800_v01"}),
                     ("wrong energy steps", {"energy": [1.0] * 9}),
                     ("wrong units", {"units": b"counts           "}),
                     ("wrong FILLVAL", {"fillval": -1e38}),
                     ("wrong VALIDMAX", {"validmax": 1e5}),
                     ("wrong sw_version length", {"sw": b"Version 3.6"})):
        bad = make_file(vals, **kw)
        expect_fail(lambda: twins.decode_day(BytesSource(bad), len(bad), ROW), what)
    small = make_values(rng)[:NREC * 9 * 90 * 21]
    bad = make_file(small, dims=(9, 90, 21))
    expect_fail(lambda: twins.decode_day(BytesSource(bad), len(bad), ROW), "9x90x21 grid")
    expect_fail(lambda: verify_samples.independent_image(BytesSource(bad)), "9x90x21 grid (verify)")
    c = twins.open_day(BytesSource(whole), len(whole), ROW)
    first_leaf = c.leaves("twins_image")[0]
    corrupt = bytearray(whole)
    corrupt[first_leaf[2] + 24 + 20] ^= 0xFF  # inside the gzip deflate stream
    expect_fail(lambda: twins.decode_day(BytesSource(bytes(corrupt)), len(corrupt), ROW),
                "corrupted gzip member")
    bad = make_file(vals, validmax=1e5)
    expect_fail(lambda: verify_samples.independent_day(BytesSource(bad)), "wrong VALIDMAX (verify)")
    bad = make_file(vals, sw=b"Version 4.0\0")
    expect_fail(lambda: twins.sw_version(twins.open_day(BytesSource(bad), len(bad), ROW), "x"),
                "unknown sw_version")
    expect_fail(lambda: verify_samples.independent_day(BytesSource(bad)), "unknown sw_version (verify)")
    print("selftest: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
