#!/usr/bin/env python3
"""Self-test of h5range.py + nsrdb_ct.py on synthetic HDF5 files.

Builds a small file with the NSRDB GOES structure (see synth_h5.py), serves it
through the same Need/range-cache loop download.sh uses, and checks that the
B-tree-resolved chunk addresses, the truncated last time chunk, the column
selection, the compound /meta rows and the per-site int8 extraction reproduce
the ground truth exactly, and that the decoy int8 dataset is not read.
Negative cases that must be rejected: scale_factor != 1, a wrong data_source,
wrong dims, an out-of-table code (13), a nonzero fill tail and a truncated
cached range. The site policy (N/A > 80 % or constant -> excluded) is checked
on crafted series.
Usage: selftest.py <scratch_dir>
"""
from __future__ import annotations

import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import nsrdb_ct as N  # noqa: E402
import synth_h5  # noqa: E402

ROWS, COLS, CR, CC = 50, 37, 12, 5  # 5 time chunks (last has 2 rows), 7 full + 1 partial column
CODES = [-15, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]


def ct_value(r, c):
    return CODES[(r * 7 + c * 3 + (r * c) % 5) % len(CODES)]


def make(scale=1.0, source="UW-GOES", poke=None):
    ct = [ct_value(r, c) for r in range(ROWS) for c in range(COLS)]
    if poke is not None:
        ct[poke] = 13
    other = [(v + 20) % 3 for v in ct]
    times = [f"2010-01-{1 + h // 48:02d} {(h % 48) // 2:02d}:{30 * (h % 2):02d}:00+00:00" for h in range(ROWS)]
    meta = [(60.0 - 0.04 * (g % 11), -150.0 + 0.04 * (g // 11), g, -8, f"C{g % 4}") for g in range(COLS)]
    data = synth_h5.make_file(ROWS, COLS, ct, other, CR, CC, times, meta, N.PSM_UNITS,
                              scale=scale, data_source=source)
    cfg = {
        "url": "synthetic", "size": len(data), "etag": '"x"', "dataset": "/cloud_type",
        "dims": [ROWS, COLS], "chunk": [CR, CC], "columns": [1, 3, 6],
        "site_offsets": [0, 2, 4], "time_first": times[0], "time_last": times[-1],
        "psm_units": N.PSM_UNITS, "data_source": "UW-GOES", "leaf_count": 5 * 8,
    }
    return data, cfg, meta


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
    data, cfg, meta = make()
    store, plan, fetched = serve(data, cfg, scratch / "ok")
    assert plan["btree_leaf_count"] == 40, plan["btree_leaf_count"]
    assert plan["chunk_count"] == 5 * 3, plan["chunk_count"]
    arith = []
    for t0, c0, addr, size in plan["chunks"]:
        assert size == CR * CC
        vals = struct.unpack(f"<{CR * CC}b", data[addr:addr + size])
        for i in range(CR):
            for j in range(CC):
                r, c = t0 + i, c0 + j
                want = ct_value(r, c) if r < ROWS else 0
                assert vals[i * CC + j] == want, (t0, c0, i, j)
        arith.append(addr)
    assert arith != sorted(arith), "synthetic allocation should not be raster ordered"
    for gid, (lat, lon, elev, tz, country) in plan["sites"].items():
        m = meta[gid]
        assert abs(lat - m[0]) < 1e-5 and abs(lon - m[1]) < 1e-5 and elev == m[2] and tz == m[3] \
            and country == m[4], (gid, plan["sites"][gid], m)
    counts, tail = N.check_chunks(store, cfg, plan)
    assert tail == [(48, 5), (48, 15), (48, 30)], tail
    assert sum(counts.values()) == ROWS * CC * 3, counts
    got = {gid: v for gid, _c, _s, v in N.extract_sites(store, cfg, plan)}
    want_gids = [c * CC + s for c in cfg["columns"] for s in cfg["site_offsets"]]
    assert sorted(got) == sorted(want_gids) == sorted(plan["sites"]), sorted(got)
    for gid, vals in got.items():
        assert list(struct.unpack(f"<{ROWS}b", vals)) == [ct_value(r, gid) for r in range(ROWS)], gid
    assert fetched < len(data), (fetched, len(data))

    # site policy
    na = bytes([0xF1]) * 81 + bytes(range(19))
    assert N.site_status(na)[0] is False
    assert N.site_status(bytes([0xF1]) * 80 + bytes([3]) * 20)[0] is True
    assert N.site_status(bytes([7]) * 100)[0] is False
    assert N.site_status(bytes([0xF1]) * 100)[0] is False
    base = bytes((i * 7) % 13 for i in range(200))
    five = bytearray(base)
    for i in range(10):  # differ at exactly 5 % of steps -> still a near duplicate
        five[i] = (five[i] + 1) % 13
    six = bytearray(five)
    six[10] = (six[10] + 1) % 13  # 5.5 % -> distinct
    assert N.same_steps(base, bytes(five)) == 190
    assert N.near_duplicate(base, bytes(five)) and not N.near_duplicate(base, bytes(six))

    # negative: scale_factor != 1
    bad, bcfg, _ = make(scale=2.0)
    expect_error(lambda: serve(bad, bcfg, scratch / "scale"), "scale_factor=2")
    # negative: wrong data_source
    bad, bcfg, _ = make(source="other")
    expect_error(lambda: serve(bad, bcfg, scratch / "src"), "data_source")
    # negative: wrong dims pin
    wcfg = dict(cfg, dims=[ROWS, COLS + 1])
    expect_error(lambda: serve(data, wcfg, scratch / "dims"), "dims mismatch")
    # negative: an out-of-table code inside a selected column
    bad, bcfg, _ = make(poke=20 * COLS + 3 * CC + 2)
    st3, plan3, _ = serve(bad, bcfg, scratch / "code")
    expect_error(lambda: N.check_chunks(st3, bcfg, plan3), "code 13")
    # negative: nonzero fill tail in last time chunk
    t0, c0, addr, size = [c for c in plan["chunks"] if c[0] == 48][0]
    corrupt = bytearray(data)
    corrupt[addr + size - 1] = 3
    st2, plan2, _ = serve(bytes(corrupt), cfg, scratch / "tail")
    expect_error(lambda: N.check_chunks(st2, cfg, plan2), "nonzero fill tail")
    # negative: truncated cached range
    victim = scratch / "ok" / f"{addr}_{size}.bin"
    victim.write_bytes(data[addr:addr + size - 1])
    expect_error(lambda: H.RangeStore(scratch / "ok", len(data)), "truncated range file")
    print(f"selftest ok: file={len(data)}B fetched={fetched}B chunks={plan['chunk_count']} "
          f"sites={len(got)} values/site={ROWS}")


if __name__ == "__main__":
    main()
