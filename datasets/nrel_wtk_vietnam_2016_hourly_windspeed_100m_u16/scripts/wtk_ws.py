#!/usr/bin/env python3
"""Selection, range planning and extraction for WIND Toolkit
wtk_vietnam_2016.h5 /windspeed_100m.

Subcommands (used by download.sh)
  need    walk the cached HDF5 metadata; if bytes are missing, write a curl
          config (one exact byte range per missing piece, If-Match pinned to
          the object ETag) and exit 10; otherwise validate everything, write
          plan.json and exit 0.
  commit  move complete ``<off>_<len>.bin.part`` files into place and delete
          truncated ones.

Fixed selection (documented in README/manifest), by delivered column order
only, never by value:
  * site-chunk columns c_i = floor((2i+1) * 1394 / 64), i = 0..31 (32 of
    the 1394 full 744-site columns, evenly spaced: 21, 65, ..., 1372; the
    partial 1395th column of 474 sites is never used);
  * every 4th site of each selected column (in-chunk offsets s = 2 + 4j,
    j = 0..185, i.e. 186 sites), gid = 744*c + s;
  * all 7 time chunks of each selected column (origins 0, 1344, ..., 8064).
Chunk byte offsets come only from version-1 chunk B-tree leaves, reached by a
walk pruned to the wanted origins (the 664 GB file's full index is never
read). Latitude/longitude come from byte slices of the chunked /coordinates
dataset (its own 5-leaf B-tree) and are auxiliary metadata only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402

EXIT_NEED = 10
# Metadata is fetched in 4 KiB-aligned blocks: the B-tree nodes on the pruned
# path are ~2.4 KB each, so 64 KiB blocks would waste several MB.
H.META_BLOCK = 1 << 12
N_FULL = 1037610 // 744  # 1394

REAL = {
    "url": "https://nrel-pds-wtk.s3.amazonaws.com/vietnam/wtk_vietnam_2016.h5",
    "size": 664086414728,
    "etag": '"2478e337871215af2e7ad57fc433144a-9896"',
    "dataset": "/windspeed_100m",
    "dims": [8784, 1037610],
    "chunk": [1344, 744],
    "columns": [(2 * i + 1) * N_FULL // 64 for i in range(32)],
    "site_offsets": list(range(2, 744, 4)),
    "time_first": "2016-01-01 00:00:00+00:00",
    "time_last": "2016-12-31 23:00:00+00:00",
    "units": "m s-1",
    "scale_factor": 100.0,
    "fill_value": 65535,
    "btree_root": 488323515520,
    "coord_btree_root": 83237400,
    "coord_leaf_count": 5,
}

FILL = 65535  # a site with any fill value, or a constant series, is excluded
PLAUSIBLE_MAX = 10000  # 100 m/s; reported, verify.sh fails above it


def n_full_columns(cfg):
    return cfg["dims"][1] // cfg["chunk"][1]


def time_origins(cfg):
    return list(range(0, cfg["dims"][0], cfg["chunk"][0]))


def rows_in(cfg, t0):
    return min(cfg["chunk"][0], cfg["dims"][0] - t0)


def selection(cfg):
    cc = cfg["chunk"][1]
    out = []
    if len(set(cfg["columns"])) != len(cfg["columns"]):
        raise H.H5Error("duplicate columns")
    for c in cfg["columns"]:
        if not 0 <= c < n_full_columns(cfg):
            raise H.H5Error(f"column {c} is not a full site-chunk column")
        for s in cfg["site_offsets"]:
            if not 0 <= s < cc:
                raise H.H5Error(f"site offset {s} outside chunk")
            out.append((c, s, c * cc + s))
    return out


def wanted_origins(cfg):
    cc = cfg["chunk"][1]
    return {(t0, c * cc) for t0 in time_origins(cfg) for c in cfg["columns"]}


def check_header(ds, cfg):
    dt = ds.dtype
    problems = []
    if ds.dims != cfg["dims"]:
        problems.append(f"dims {ds.dims}")
    if not (dt["class"] == 0 and dt["size"] == 2 and not dt["signed"] and not dt["big_endian"]
            and dt["precision"] == 16 and dt["bit_offset"] == 0):
        problems.append(f"dtype {dt}")
    if ds.layout_class != 2 or ds.chunk_dims != cfg["chunk"] + [2]:
        problems.append(f"layout {ds.layout_class} chunk {ds.chunk_dims}")
    if ds.filters:
        problems.append(f"filter pipeline {ds.filters}")
    if ds.attrs.get("scale_factor") != cfg["scale_factor"]:
        problems.append(f"scale_factor {ds.attrs.get('scale_factor')!r}")
    if ds.attrs.get("fill_value") != cfg["fill_value"]:
        problems.append(f"fill_value {ds.attrs.get('fill_value')!r}")
    if ds.attrs.get("units") != cfg["units"]:
        problems.append(f"units {ds.attrs.get('units')!r}")
    if "btree_root" in cfg and ds.btree != cfg["btree_root"]:
        problems.append(f"btree root {ds.btree}")
    if problems:
        raise H.H5Error(f"{ds.name}: unexpected header: " + "; ".join(problems))


def read_contiguous(f, ds):
    if ds.layout_class != 1 or ds.address in (None, H.UNDEF):
        raise H.H5Error(f"{ds.name}: expected contiguous storage")
    if not f.s.has(ds.address, ds.size):
        raise H.Need([(ds.address, ds.size)])
    return f.s.read(ds.address, ds.size)


def coord_pieces(cfg, cindex, crows):
    """Byte pieces (gid_start, n, file_addr) of /coordinates for every selected
    column's full 744-gid span, split at coordinate-chunk boundaries."""
    origins = sorted(o[0] for o in cindex)
    cc = cfg["chunk"][1]
    pieces = []
    for c in cfg["columns"]:
        g, g_end = c * cc, (c + 1) * cc
        while g < g_end:
            o = max(x for x in origins if x <= g)
            addr, size, fmask = cindex[(o, 0)]
            if fmask != 0 or size != crows * 8:
                raise H.H5Error(f"coordinate chunk {o} size {size} mask {fmask}")
            n = min(g_end, o + crows) - g
            pieces.append((g, n, addr + 8 * (g - o)))
            g += n
    return pieces


def resolve(store, cfg, need_chunks=True):
    """Return the plan dict; raise H.Need with every missing range."""
    f = H.H5File(store)
    if f.eof != cfg["size"]:
        raise H.H5Error(f"superblock EOF {f.eof} != pinned size {cfg['size']}")
    ws = f.dataset(cfg["dataset"])
    check_header(ws, cfg)
    coords_ds = f.dataset("/coordinates")
    times_ds = f.dataset("/time_index")
    if (coords_ds.dims != [cfg["dims"][1], 2] or coords_ds.dtype["class"] != 1
            or coords_ds.dtype["size"] != 4 or coords_ds.dtype["big_endian"]
            or coords_ds.layout_class != 2 or coords_ds.filters
            or coords_ds.chunk_dims is None or coords_ds.chunk_dims[1:] != [2, 4]):
        raise H.H5Error(f"unexpected coordinates {coords_ds.describe()}")
    if "coord_btree_root" in cfg and coords_ds.btree != cfg["coord_btree_root"]:
        raise H.H5Error(f"coordinates B-tree root {coords_ds.btree}")
    want = wanted_origins(cfg)
    missing = []
    try:
        index = f.chunk_index_pruned(ws, want)
        visited = f.visited_nodes
    except H.Need as need:
        missing.extend(need.ranges)
        index = None
    try:
        cindex = f.chunk_index(coords_ds)
        if "coord_leaf_count" in cfg and f.last_leaf_count != cfg["coord_leaf_count"]:
            raise H.H5Error(f"coordinates B-tree has {f.last_leaf_count} leaves")
    except H.Need as need:
        missing.extend(need.ranges)
        cindex = None
    try:
        traw = read_contiguous(f, times_ds)
    except H.Need as need:
        missing.extend(need.ranges)
        traw = None
    if missing:
        raise H.Need(missing)
    if set(index) != want:
        raise H.H5Error(f"B-tree lacks chunks {sorted(want - set(index))[:5]}")
    chunk_bytes = cfg["chunk"][0] * cfg["chunk"][1] * 2
    chunks = []
    for origin in sorted(index):
        addr, size, fmask = index[origin]
        if size != chunk_bytes or fmask != 0:
            raise H.H5Error(f"chunk {origin} stored size {size} mask {fmask}")
        if addr + size > cfg["size"]:
            raise H.H5Error(f"chunk {origin} beyond EOF")
        chunks.append((origin[0], origin[1], addr, size))
    spans = sorted((a, a + s) for _t, _c, a, s in chunks)
    for (a0, a1), (b0, _b1) in zip(spans, spans[1:]):
        if b0 < a1:
            raise H.H5Error("selected chunks overlap")
    pieces = coord_pieces(cfg, cindex, coords_ds.chunk_dims[0])
    coords = {}
    for g, n, addr in pieces:
        try:
            raw = store.read(addr, 8 * n)
        except H.Need as need:
            missing.extend(need.ranges)
            continue
        a = array("f")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        for k in range(n):
            coords[g + k] = (a[2 * k], a[2 * k + 1])
    if need_chunks:
        missing.extend((a, s) for _t, _c, a, s in chunks if not store.has(a, s))
    if missing:
        raise H.Need(missing)
    # time_index: fixed-length strings, hourly, exactly the pinned year
    tw = times_ds.dtype["size"]
    if times_ds.dims != [cfg["dims"][0]] or times_ds.dtype["class"] != 3:
        raise H.H5Error(f"unexpected time_index {times_ds.describe()}")
    times = [traw[i * tw:(i + 1) * tw].split(b"\0", 1)[0].decode() for i in range(cfg["dims"][0])]
    if times[0] != cfg["time_first"] or times[-1] != cfg["time_last"]:
        raise H.H5Error(f"time_index spans {times[0]} .. {times[-1]}")
    if len(set(times)) != len(times) or times != sorted(times):
        raise H.H5Error("time_index not strictly increasing")
    text = "".join(f"{t}\t{c}\t{a}\t{s}\n" for t, c, a, s in chunks)
    return {
        "url": cfg["url"],
        "file_size": cfg["size"],
        "etag": cfg["etag"],
        "windspeed_100m": ws.describe(),
        "btree_nodes_visited": visited,
        "chunks": chunks,
        "chunk_count": len(chunks),
        "chunk_bytes": sum(c[3] for c in chunks),
        "chunk_list_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "coord_pieces": pieces,
        "coordinates": coords,
        "time_first": times[0],
        "time_last": times[-1],
    }


def load_chunk(store, addr, size):
    a = array("H")
    a.frombytes(store.read(addr, size))
    if sys.byteorder != "little":
        a.byteswap()
    return a


def check_fill_tail(store, cfg, plan):
    """The last time chunk holds rows beyond the extent; they must be zero."""
    cc = cfg["chunk"][1]
    tail = []
    for t0, c0, addr, size in plan["chunks"]:
        n = rows_in(cfg, t0)
        if n < cfg["chunk"][0]:
            a = load_chunk(store, addr, size)
            if any(a[n * cc:]):
                raise H.H5Error(f"chunk ({t0},{c0}) rows >= {n} are not zero fill")
            tail.append((t0, c0))
    return tail


def extract_sites(store, cfg, plan):
    """Yield (gid, column, offset, values array('H') of length dims[0])."""
    cc = cfg["chunk"][1]
    by_col = {}
    for t0, c0, addr, size in plan["chunks"]:
        by_col.setdefault(c0 // cc, []).append((t0, addr, size))
    sel = selection(cfg)
    for c in cfg["columns"]:
        parts = sorted(by_col[c])
        if [p[0] for p in parts] != time_origins(cfg):
            raise H.H5Error(f"column {c}: time chunks {[p[0] for p in parts]}")
        loaded = [(t0, load_chunk(store, addr, size)) for t0, addr, size in parts]
        for cc_, s, gid in sel:
            if cc_ != c:
                continue
            vals = array("H")
            for t0, a in loaded:
                n = rows_in(cfg, t0)
                vals.extend(a[s:n * cc:cc])
            if len(vals) != cfg["dims"][0]:
                raise H.H5Error(f"gid {gid}: {len(vals)} values")
            yield gid, c, s, vals


def site_excluded(vals):
    return FILL in vals or min(vals) == max(vals)


# ---------------------------------------------------------------- CLI ----

def write_config(path: Path, url: str, etag: str, store_dir: Path, ranges):
    lines = []
    for i, (off, ln) in enumerate(ranges):
        if i:
            lines.append("next")
        lines += [
            f'url = "{url}"',
            f'range = "{off}-{off + ln - 1}"',
            f'output = "{store_dir / f"{off}_{ln}.bin.part"}"',
            f"header = \"If-Match: {etag.replace(chr(34), chr(92) + chr(34))}\"",
            "fail",
            "silent",
            "show-error",
            "location",
            "retry = 10",
            "retry-delay = 5",
            "retry-all-errors",
            "connect-timeout = 60",
            "speed-limit = 1024",
            "speed-time = 120",
        ]
    path.write_text("\n".join(lines) + "\n")


def cmd_need(a):
    cfg = REAL
    store_dir = Path(a.store)
    store_dir.mkdir(parents=True, exist_ok=True)
    store = H.RangeStore(store_dir, cfg["size"])
    try:
        plan = resolve(store, cfg)
    except H.Need as need:
        ranges = [r for r in need.ranges if not store.has(*r)]
        write_config(Path(a.config), cfg["url"], cfg["etag"], store_dir, ranges)
        print(f"need ranges={len(ranges)} bytes={sum(r[1] for r in ranges)}")
        return EXIT_NEED
    if a.chunk_list_sha256 and plan["chunk_list_sha256"] != a.chunk_list_sha256:
        raise SystemExit(f"pin mismatch chunk_list_sha256 {plan['chunk_list_sha256']}")
    tail = check_fill_tail(store, cfg, plan)
    fill_sites = const_sites = big = 0
    for _gid, _c, _s, vals in extract_sites(store, cfg, plan):
        if FILL in vals:
            fill_sites += 1
        elif min(vals) == max(vals):
            const_sites += 1
        big += sum(1 for v in vals if PLAUSIBLE_MAX < v < FILL)
    out = {k: v for k, v in plan.items() if k != "coordinates"}
    out["fill_tail_chunks"] = len(tail)
    out["sites_with_fill"] = fill_sites
    out["constant_sites"] = const_sites
    out["values_above_plausible_max"] = big
    Path(a.plan).write_text(json.dumps(out, indent=1) + "\n")
    print(f"complete chunks={plan['chunk_count']} chunk_bytes={plan['chunk_bytes']} "
          f"btree_nodes_visited={plan['btree_nodes_visited']} "
          f"chunk_list_sha256={plan['chunk_list_sha256']} fill_tail_chunks={len(tail)} "
          f"sites_with_fill={fill_sites} constant_sites={const_sites} above_plausible={big}")
    return 0


def cmd_commit(a):
    store_dir = Path(a.store)
    ok = bad = 0
    for name in sorted(os.listdir(store_dir)):
        if not name.endswith(".bin.part"):
            continue
        p = store_dir / name
        m = H.RANGE_RE.match(name[:-5])
        if m and p.stat().st_size == int(m.group(2)):
            p.rename(store_dir / name[:-5])
            ok += 1
        else:
            p.unlink()
            bad += 1
    print(f"commit ok={ok} discarded={bad}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("need")
    n.add_argument("--store", required=True)
    n.add_argument("--config", required=True)
    n.add_argument("--plan", required=True)
    n.add_argument("--chunk-list-sha256", dest="chunk_list_sha256")
    c = sub.add_parser("commit")
    c.add_argument("--store", required=True)
    a = ap.parse_args()
    return cmd_need(a) if a.cmd == "need" else cmd_commit(a)


if __name__ == "__main__":
    sys.exit(main())
