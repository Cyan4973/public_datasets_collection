#!/usr/bin/env python3
"""Synthetic self-test of the CDF range reader, the REPT checks, the
missing-value policy and the independent verifier. Pure stdlib; no network."""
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
import rept  # noqa: E402
import verify_samples  # noqa: E402
from cdfrange import BytesSource, CDFError, MissingRange, SparseSource, coalesce  # noqa: E402

DATE = "20150103"
NREC = 23


def le(fmt: str, *vals) -> bytes:
    return struct.pack("<" + fmt, *vals)


def make_records(rng: random.Random, nan_at: int | None = None) -> tuple[bytes, list[int]]:
    vals, fill_recs = [], []
    for r in range(NREC):
        rec = []
        for p in range(17):
            for e in range(12):
                x = 0.0 if e >= 8 and rng.random() < 0.7 else rng.lognormvariate(5 - e * 0.6, 1.5)
                rec.append(x)
        if r % 4 == 1:  # edge pitch bins unsampled -> whole 12-energy rows of fill
            for p in (0, 16):
                rec[p * 12:(p + 1) * 12] = [-1e31] * 12
            fill_recs.append(r)
        vals.extend(rec)
    if nan_at is not None:
        vals[nan_at] = math.nan
    return le(f"{len(vals)}d", *vals), fill_recs


def make_file(rng: random.Random, *, encoding=6, dims=(17, 12), energy=None, date=DATE,
              records=None, units=rept.FEDU_UNITS) -> tuple[bytes, bytes]:
    recs = records if records is not None else make_records(rng)[0]
    energy = energy or rept.EXPECTED_ENERGY
    variables = [
        {"name": "Epoch", "dtype": 31, "dims": [], "records": le(f"{NREC}d", *range(NREC)),
         "nrec": NREC, "split": [NREC], "gzip": False},
        {"name": "FEDU_Alpha", "dtype": 45, "dims": [17], "records": le("17d", *rept.EXPECTED_ALPHA),
         "nrec": 1, "split": [1], "gzip": False},
        {"name": "FEDU_Energy", "dtype": 45, "dims": [12], "records": le("12d", *energy),
         "nrec": 1, "split": [1], "gzip": False},
        {"name": "FEDU", "dtype": 45, "dims": list(dims), "records": recs, "nrec": NREC,
         "split": [5, 4, 6, 3, 5], "gzip": True},
    ]
    gattrs = [
        ("Project", "LWS>Living With a Star"),
        ("Source_name", "rbspa>Van Allen Probes, Radiation Belt Storm Probe A"),
        ("Logical_source", "rbspa_relXX_ect-rept-sci-L3"),
        ("Descriptor", "ect-rept-sci-L3>ECT REPT - Relativistic Electron Proton Telescope"),
        ("Data_version", "03"),
        ("Mission_group", "Van Allen Probes (RBSP)"),
        ("Command_line", f"/x/REPT_L2_to_L3_v4_NMC_CentOS7 -b rbspa -e 17 -p 17 -S {date} -E {date} in.cdf"),
        ("Acknowledgement", "... under NASA's Prime Contract No. NAS5-01072."),
        ("Software_version", "4.0.0"),
    ]
    vattrs = [
        ("FILLVAL", "FEDU", 45, le("d", -1e31), 1),
        ("VALIDMIN", "FEDU", 45, le("d", 1e-20), 1),
        ("UNITS", "FEDU", 51, units.encode(), len(units)),
        ("DEPEND_0", "FEDU", 51, b"Epoch", 5),
        ("DEPEND_1", "FEDU", 51, b"FEDU_Alpha", 10),
        ("DEPEND_2", "FEDU", 51, b"FEDU_Energy", 11),
        ("VAR_TYPE", "FEDU", 51, b"data", 4),
    ]
    return cdfrange.write_synthetic(variables, gattrs, vattrs, encoding=encoding), recs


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
    rng = random.Random(20261129)
    assert coalesce([5, 3, 4, 9, 4]) == [(3, 3), (9, 1)]
    whole, recs = make_file(rng)

    # 1. Whole-file decode equals the source records; support grids pass.
    c, raw = rept.decode_day(BytesSource(whole), len(whole), DATE)
    assert raw == recs, "whole-file decode mismatch"
    assert len(c.leaves("FEDU")) == 5

    # 2. Range planning over a tiny block size converges, then decodes the same.
    tmp = Path(tempfile.mkdtemp(prefix="rept_selftest_"))
    try:
        for block in (97, 4096):
            root = tmp / f"b{block}"
            root.mkdir()
            rounds = 0
            while True:
                src = SparseSource(root, len(whole), block)
                miss = rept.plan_day(src, len(whole), DATE)
                if not miss:
                    break
                fill_runs(root, whole, block, miss)
                rounds += 1
                assert rounds < 200, "planning does not converge"
            src = SparseSource(root, len(whole), block)
            _, sraw = rept.decode_day(src, len(whole), DATE)
            assert sraw == recs, "range decode mismatch"
            assert verify_samples.independent_fedu(src) == recs, "independent decoder mismatch"
            cached = sum(p.stat().st_size for p in root.glob("*.bin"))
            assert cached <= len(whole)
            if block == 97:
                # Removing one cached run must surface as MissingRange, never as data.
                victim = sorted(root.glob("*.bin"))[len(list(root.glob("*.bin"))) // 2]
                victim.unlink()
                try:
                    rept.decode_day(SparseSource(root, len(whole), block), len(whole), DATE)
                    raise AssertionError("missing run not detected")
                except MissingRange:
                    pass
            print(f"selftest: block={block} rounds={rounds} cached={cached}/{len(whole)}")
    finally:
        shutil.rmtree(tmp)

    # 3. Missing-value policy: whole spin records with FILLVAL are dropped.
    kept, st = rept.split_records(raw)
    vk, vdropped, vfill = verify_samples.filter_records(raw)
    assert kept == vk and st["dropped_fill_records"] == vdropped and st["fill_values_dropped"] == vfill
    n_fill_recs = len(range(1, NREC, 4))
    assert st["dropped_fill_records"] == n_fill_recs and st["kept_records"] == NREC - n_fill_recs
    assert st["fill_values_dropped"] == n_fill_recs * 24
    assert rept.FILL_BITS not in [kept[i:i + 8] for i in range(0, len(kept), 8)]
    expect_fail(lambda: rept.split_records(make_records(rng, nan_at=5)[0]), "NaN value")
    neg = bytearray(raw)
    neg[8:16] = le("d", -3.0)
    expect_fail(lambda: rept.split_records(bytes(neg)), "negative non-fill value")

    # 4. Rejections: identity, layout, encoding, compression integrity.
    bad, _ = make_file(rng, encoding=1)
    expect_fail(lambda: rept.decode_day(BytesSource(bad), len(bad), DATE), "network encoding")
    bad, _ = make_file(rng, dims=(17, 8), records=make_records(rng)[0][:NREC * 17 * 8 * 8])
    expect_fail(lambda: rept.decode_day(BytesSource(bad), len(bad), DATE), "17x8 grid")
    bad, _ = make_file(rng, energy=[1.0] * 12)
    expect_fail(lambda: rept.decode_day(BytesSource(bad), len(bad), DATE), "wrong energy grid")
    bad, _ = make_file(rng, date="20150104")
    expect_fail(lambda: rept.decode_day(BytesSource(bad), len(bad), DATE), "wrong day in Command_line")
    bad, _ = make_file(rng, units="counts")
    expect_fail(lambda: rept.decode_day(BytesSource(bad), len(bad), DATE), "wrong units")
    c = rept.open_day(BytesSource(whole), len(whole), DATE)
    first_leaf = c.leaves("FEDU")[0]
    corrupt = bytearray(whole)
    corrupt[first_leaf[2] + 24 + 20] ^= 0xFF  # inside the gzip deflate stream
    expect_fail(lambda: rept.decode_day(BytesSource(bytes(corrupt)), len(corrupt), DATE),
                "corrupted gzip member")
    print("selftest: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
