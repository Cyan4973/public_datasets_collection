#!/usr/bin/env python3
"""Self-test of h5range.py + wtk_ws.py on synthetic HDF5 files.

Builds a small file with the WIND Toolkit structure (see synth_h5.py: uint16
data, chunked coordinates, a 3-level chunk B-tree stored out of order), serves
it through the same Need/range-cache loop download.sh uses, and checks that
  * the pruned B-tree walk returns exactly the addresses of a full walk for
    the wanted origins, while reading fewer metadata bytes;
  * chunk addresses hold the raster blocks they claim (ground truth);
  * the truncated last time chunk is cropped and its zero tail checked;
  * coordinate slices that straddle coordinate-chunk boundaries are right;
  * per-site extraction reproduces the ground truth exactly.
Negative cases: scale_factor != 100, wrong fill_value, wrong dims pin,
nonzero fill tail, a truncated cached range, and fill-valued sites (excluded).
Usage: selftest.py <scratch_dir>
"""
from __future__ import annotations

import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402
import synth_h5  # noqa: E402
import wtk_ws as W  # noqa: E402

ROWS, COLS, CR, CC = 50, 37, 12, 5  # 5 time chunks (last has 2 rows), 7 full + 1 partial column
COORD_CHUNK = 8  # selected column 1 (gids 5..9) straddles coordinate chunks 0 and 8


def ws_value(r, c):
    return (r * 131 + c * 17 + (r * c) % 23) % 3001 + 1


def make(scale=100.0, fill=65535, fill_gid=None):
    ws = [ws_value(r, c) for r in range(ROWS) for c in range(COLS)]
    if fill_gid is not None:
        ws[7 * COLS + fill_gid] = 65535
    wd = [(v * 7) % 3600 for v in ws]
    times = [f"2016-01-{1 + h // 24:02d} {h % 24:02d}:00:00+00:00" for h in range(ROWS)]
    coords = [(6.5 + 0.018 * (g % 11), 98.0 + 0.02 * (g // 11)) for g in range(COLS)]
    data = synth_h5.make_file(ROWS, COLS, ws, wd, CR, CC, times, coords, COORD_CHUNK,
                              scale=scale, fill=fill)
    cfg = {
        "url": "synthetic", "size": len(data), "etag": '"x"', "dataset": "/windspeed_100m",
        "dims": [ROWS, COLS], "chunk": [CR, CC], "columns": [1, 3, 6],
        "site_offsets": [0, 2, 4], "time_first": times[0], "time_last": times[-1],
        "units": "m s-1", "scale_factor": 100.0, "fill_value": 65535, "coord_leaf_count": 5,
    }
    return data, cfg, coords


def serve(data, fn, root: Path):
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    fetched = 0
    for _ in range(80):
        store = H.RangeStore(root, len(data))
        try:
            return store, fn(store), fetched
        except H.Need as need:
            for off, ln in need.ranges:
                if not store.has(off, ln):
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
    H.META_BLOCK = 64  # fine-grained metadata blocks so pruning savings are visible
    data, cfg, coords = make()
    # pruned vs full B-tree walk, on a sparse origin set (column 1 only) so
    # that whole leaf nodes are skipped
    want = W.wanted_origins(dict(cfg, columns=[1]))
    def full(store):
        f = H.H5File(store)
        return f.chunk_index(f.dataset(cfg["dataset"]), want), f.last_leaf_count

    def pruned(store):
        f = H.H5File(store)
        return f.chunk_index_pruned(f.dataset(cfg["dataset"]), want), f.visited_nodes

    _s, (idx_full, nleaf), fb_full = serve(data, full, scratch / "full")
    _s, (idx_pruned, nvis), fb_pruned = serve(data, pruned, scratch / "pruned")
    assert nleaf == 5 * 8, nleaf
    assert len(want) == 5
    assert idx_full == idx_pruned and set(idx_full) == want, "pruned walk differs from full walk"
    assert fb_pruned < fb_full, (fb_pruned, fb_full)
    # a single wanted origin anywhere must be found (edge and interior cases)
    for o in [(0, 0), (48, 35), (24, 15), (12, 30), (48, 0)]:
        _s, (one, _n), _fb = serve(data, lambda st: (lambda f: (f.chunk_index_pruned(
            f.dataset(cfg["dataset"]), {o}), 0))(H.H5File(st)), scratch / "one")
        assert set(one) == {o} and one[o] == idx_full.get(o, one[o]), o

    store, plan, fetched = serve(data, lambda st: W.resolve(st, cfg), scratch / "ok")
    assert plan["chunk_count"] == 5 * 3, plan["chunk_count"]
    arith = []
    for t0, c0, addr, size in plan["chunks"]:
        assert size == CR * CC * 2
        vals = struct.unpack(f"<{CR * CC}H", data[addr:addr + size])
        for i in range(CR):
            for j in range(CC):
                r, c = t0 + i, c0 + j
                want_v = ws_value(r, c) if r < ROWS else 0
                assert vals[i * CC + j] == want_v, (t0, c0, i, j)
        arith.append(addr)
    assert arith != sorted(arith), "synthetic allocation should not be raster ordered"
    pieces = plan["coord_pieces"]
    assert any(g == 5 and n == 3 for g, n, _a in pieces) and any(g == 8 and n == 2 for g, n, _a in pieces), pieces
    for gid in [5, 6, 7, 8, 9, 15, 19, 30, 34]:
        lat, lon = plan["coordinates"][gid]
        assert abs(lat - coords[gid][0]) < 1e-5 and abs(lon - coords[gid][1]) < 1e-5, gid
    assert W.check_fill_tail(store, cfg, plan) == [(48, 5), (48, 15), (48, 30)]
    got = {gid: list(v) for gid, _c, _s, v in W.extract_sites(store, cfg, plan)}
    want_gids = [c * CC + s for c in cfg["columns"] for s in cfg["site_offsets"]]
    assert sorted(got) == sorted(want_gids), sorted(got)
    for gid, vals in got.items():
        assert vals == [ws_value(r, gid) for r in range(ROWS)], gid
        assert not W.site_excluded(vals)
    assert fetched < len(data), (fetched, len(data))

    # fill-valued site is excluded by policy
    fd, fcfg, _ = make(fill_gid=17)
    st, fplan, _ = serve(fd, lambda s: W.resolve(s, fcfg), scratch / "fillsite")
    ex = [gid for gid, _c, _s, v in W.extract_sites(st, fcfg, fplan) if W.site_excluded(v)]
    assert ex == [17], ex
    # negative: scale_factor != 100
    bad, bcfg, _ = make(scale=10.0)
    expect_error(lambda: serve(bad, lambda s: W.resolve(s, bcfg), scratch / "scale"), "scale_factor=10")
    # negative: wrong fill_value attribute
    bad, bcfg, _ = make(fill=0)
    expect_error(lambda: serve(bad, lambda s: W.resolve(s, bcfg), scratch / "fill"), "fill_value=0")
    # negative: wrong dims pin
    wcfg = dict(cfg, dims=[ROWS, COLS + 1])
    expect_error(lambda: serve(data, lambda s: W.resolve(s, wcfg), scratch / "dims"), "dims mismatch")
    # negative: nonzero fill tail in last time chunk
    t0, c0, addr, size = [c for c in plan["chunks"] if c[0] == 48][0]
    corrupt = bytearray(data)
    corrupt[addr + size - 2:addr + size] = struct.pack("<H", 5)
    st2, plan2, _ = serve(bytes(corrupt), lambda s: W.resolve(s, cfg), scratch / "tail")
    expect_error(lambda: W.check_fill_tail(st2, cfg, plan2), "nonzero fill tail")
    # negative: truncated cached range
    victim = scratch / "ok" / f"{addr}_{size}.bin"
    victim.write_bytes(data[addr:addr + size - 2])
    expect_error(lambda: H.RangeStore(scratch / "ok", len(data)), "truncated range file")
    print(f"selftest ok: file={len(data)}B fetched={fetched}B chunks={plan['chunk_count']} "
          f"sites={len(got)} values/site={ROWS} meta_full={fb_full}B meta_pruned={fb_pruned}B "
          f"nodes_visited={nvis}")


if __name__ == "__main__":
    main()
