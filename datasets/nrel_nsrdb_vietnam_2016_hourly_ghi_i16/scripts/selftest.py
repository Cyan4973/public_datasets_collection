#!/usr/bin/env python3
"""Self-test of h5range.py + nsrdb_ghi.py on synthetic HDF5 files.

Builds a small file with the NSRDB structure (see synth_h5.py), serves it
through the same Need/range-cache loop download.sh uses, and checks that the
B-tree-resolved chunk addresses, the truncated last time chunk, the column
selection and the per-site extraction reproduce the ground truth exactly.
Negative cases: scale_factor != 1, wrong unit-less dtype checks, nonzero fill
tail, and a truncated cached range must all be rejected.
Usage: selftest.py <scratch_dir>
"""
from __future__ import annotations

import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import nsrdb_ghi as N  # noqa: E402
import synth_h5  # noqa: E402

ROWS, COLS, CR, CC = 50, 37, 12, 5  # 5 time chunks (last has 2 rows), 7 full + 1 partial column


def ghi_value(r, c):
    return (r * 131 + c * 17 + (r * c) % 23) % 1201


def make(scale=1):
    ghi = [ghi_value(r, c) for r in range(ROWS) for c in range(COLS)]
    dni = [-(v % 300) - 1 for v in ghi]
    times = [f"2016-01-{1 + h // 24:02d} {h % 24:02d}:00:00+00:00" for h in range(ROWS)]
    coords = [(24.0 - 0.05 * (g % 11), 100.0 + 0.05 * (g // 11)) for g in range(COLS)]
    data = synth_h5.make_file(ROWS, COLS, ghi, dni, CR, CC, times, coords, scale=scale)
    cfg = {
        "url": "synthetic", "size": len(data), "etag": '"x"', "dataset": "/ghi",
        "dims": [ROWS, COLS], "chunk": [CR, CC], "columns": [1, 3, 6],
        "site_offsets": [0, 2, 4], "time_first": times[0], "time_last": times[-1],
        "unit": "W/m2", "leaf_count": 5 * 8,
    }
    return data, cfg, coords


def serve(data, cfg, root: Path, need_chunks=True):
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    fetched = 0
    for _ in range(50):
        store = H.RangeStore(root, len(data))
        try:
            return store, N.resolve(store, cfg, need_chunks), fetched
        except H.Need as need:
            for off, ln in need.ranges:
                (root / f"{off}_{ln}.bin").write_bytes(data[off:off + ln])
                fetched += ln
    raise AssertionError("Need loop did not converge")


def expect_error(fn, what):
    try:
        fn()
    except H.H5Error:
        return
    raise AssertionError(f"{what} was not rejected")


def main():
    scratch = Path(sys.argv[1])
    H.META_BLOCK = 256  # fine-grained metadata blocks so the loop runs many rounds on a small file
    data, cfg, coords = make()
    store, plan, fetched = serve(data, cfg, scratch / "ok")
    assert plan["btree_leaf_count"] == 40, plan["btree_leaf_count"]
    assert plan["chunk_count"] == 5 * 3, plan["chunk_count"]
    # chunk addresses must hold exactly the raster block they claim
    arith = []
    for t0, c0, addr, size in plan["chunks"]:
        assert size == CR * CC * 2
        vals = struct.unpack(f"<{CR * CC}h", data[addr:addr + size])
        for i in range(CR):
            for j in range(CC):
                r, c = t0 + i, c0 + j
                want = ghi_value(r, c) if r < ROWS else 0
                assert vals[i * CC + j] == want, (t0, c0, i, j)
        arith.append(addr)
    assert arith != sorted(arith), "synthetic allocation should not be raster ordered"
    assert len(plan["coordinates"]) == 2 * COLS
    assert abs(plan["coordinates"][2 * 7] - coords[7][0]) < 1e-5
    assert N.check_fill_tail(store, cfg, plan) == [(48, 5), (48, 15), (48, 30)]
    got = {gid: list(v) for gid, _c, _s, v in N.extract_sites(store, cfg, plan)}
    want_gids = [c * CC + s for c in cfg["columns"] for s in cfg["site_offsets"]]
    assert sorted(got) == sorted(want_gids), sorted(got)
    for gid, vals in got.items():
        assert vals == [ghi_value(r, gid) for r in range(ROWS)], gid
    assert fetched < len(data), (fetched, len(data))

    # negative: scale_factor != 1
    bad, bcfg, _ = make(scale=10)
    expect_error(lambda: serve(bad, bcfg, scratch / "scale"), "scale_factor=10")
    # negative: wrong dims pin
    wcfg = dict(cfg, dims=[ROWS, COLS + 1])
    expect_error(lambda: serve(data, wcfg, scratch / "dims"), "dims mismatch")
    # negative: nonzero fill tail in last time chunk
    t0, c0, addr, size = [c for c in plan["chunks"] if c[0] == 48][0]
    corrupt = bytearray(data)
    corrupt[addr + size - 2:addr + size] = struct.pack("<h", 5)
    st2, plan2, _ = serve(bytes(corrupt), cfg, scratch / "tail")
    expect_error(lambda: N.check_fill_tail(st2, cfg, plan2), "nonzero fill tail")
    # negative: truncated cached range
    victim = scratch / "ok" / f"{addr}_{size}.bin"
    victim.write_bytes(data[addr:addr + size - 2])
    expect_error(lambda: H.RangeStore(scratch / "ok", len(data)), "truncated range file")
    print(f"selftest ok: file={len(data)}B fetched={fetched}B chunks={plan['chunk_count']} "
          f"sites={len(got)} values/site={ROWS}")


if __name__ == "__main__":
    main()
