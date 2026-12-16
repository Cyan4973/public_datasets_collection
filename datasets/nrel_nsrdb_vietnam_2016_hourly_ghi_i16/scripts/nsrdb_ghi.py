#!/usr/bin/env python3
"""Selection, range planning and extraction for NSRDB vietnam_2016.h5 /ghi.

Subcommands (used by download.sh)
  need    walk the cached HDF5 metadata; if bytes are missing, write a curl
          config (one exact byte range per missing piece, If-Match pinned to
          the object ETag) and exit 10; otherwise validate everything, write
          plan.json and exit 0.
  commit  move complete ``<off>_<len>.bin.part`` files into place and delete
          truncated ones.

Fixed selection (documented in README/manifest):
  * site-chunk columns c = 1 + 3*i, i = 0..33 (34 of the 101 full 744-site
    columns; the partial 102nd column, 217 sites, is never used);
  * within each column the sites at in-chunk offset 3, 9, ..., 741 (stride 6,
    124 sites), i.e. gid = 744*c + 3 + 6*k;
  * all 7 time chunks of each selected column (origins 0, 1344, ..., 8064).
Chunk byte offsets come only from the version-1 chunk B-tree leaves.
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

REAL = {
    "url": "https://nrel-pds-nsrdb.s3.amazonaws.com/vietnam/vietnam_2016.h5",
    "size": 6428546554,
    "etag": '"77daa6ece26a5cfa7160c259ba130014-767"',
    "dataset": "/ghi",
    "dims": [8784, 75361],
    "chunk": [1344, 744],
    "columns": [1 + 3 * i for i in range(34)],
    "site_offsets": list(range(3, 744, 6)),
    "time_first": "2016-01-01 00:00:00+00:00",
    "time_last": "2016-12-31 23:00:00+00:00",
    "unit": "W/m2",
    "btree_root": 3572655762,
    "leaf_count": 714,
}

VALID_MIN, VALID_MAX = 0, 1500  # W/m2; a site with any value outside is excluded


def n_full_columns(cfg):
    return cfg["dims"][1] // cfg["chunk"][1]


def time_origins(cfg):
    return list(range(0, cfg["dims"][0], cfg["chunk"][0]))


def rows_in(cfg, t0):
    return min(cfg["chunk"][0], cfg["dims"][0] - t0)


def selection(cfg):
    cc = cfg["chunk"][1]
    out = []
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
    if not (dt["class"] == 0 and dt["size"] == 2 and dt["signed"] and not dt["big_endian"]
            and dt["precision"] == 16 and dt["bit_offset"] == 0):
        problems.append(f"dtype {dt}")
    if ds.layout_class != 2 or ds.chunk_dims != cfg["chunk"] + [2]:
        problems.append(f"layout {ds.layout_class} chunk {ds.chunk_dims}")
    if ds.filters:
        problems.append(f"filter pipeline {ds.filters}")
    if ds.attrs.get("scale_factor") != 1:
        problems.append(f"scale_factor {ds.attrs.get('scale_factor')!r}")
    if ds.attrs.get("unit") != cfg["unit"]:
        problems.append(f"unit {ds.attrs.get('unit')!r}")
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


def resolve(store, cfg, need_chunks=True):
    """Return the plan dict; raise H.Need with every missing range."""
    f = H.H5File(store)
    if f.eof != cfg["size"]:
        raise H.H5Error(f"superblock EOF {f.eof} != pinned size {cfg['size']}")
    ghi = f.dataset(cfg["dataset"])
    check_header(ghi, cfg)
    coords_ds = f.dataset("/coordinates")
    times_ds = f.dataset("/time_index")
    want = wanted_origins(cfg)
    index = f.chunk_index(ghi, want)
    if "leaf_count" in cfg and f.last_leaf_count != cfg["leaf_count"]:
        raise H.H5Error(f"B-tree has {f.last_leaf_count} leaves, expected {cfg['leaf_count']}")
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
    missing = []
    try:
        craw = read_contiguous(f, coords_ds)
    except H.Need as need:
        missing.extend(need.ranges)
        craw = None
    try:
        traw = read_contiguous(f, times_ds)
    except H.Need as need:
        missing.extend(need.ranges)
        traw = None
    if need_chunks:
        missing.extend((a, s) for _t, _c, a, s in chunks if not store.has(a, s))
    if missing:
        raise H.Need(missing)
    # coordinates: float32 [n_sites, 2] (latitude, longitude)
    if coords_ds.dims != [cfg["dims"][1], 2] or coords_ds.dtype["class"] != 1 or coords_ds.dtype["size"] != 4:
        raise H.H5Error(f"unexpected coordinates {coords_ds.describe()}")
    coords = array("f")
    coords.frombytes(craw)
    if sys.byteorder != "little":
        coords.byteswap()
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
        "ghi": ghi.describe(),
        "btree_leaf_count": f.last_leaf_count,
        "chunks": chunks,
        "chunk_count": len(chunks),
        "chunk_bytes": sum(c[3] for c in chunks),
        "chunk_list_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "coordinates": coords,
        "time_first": times[0],
        "time_last": times[-1],
    }


def load_chunk(store, addr, size):
    a = array("h")
    a.frombytes(store.read(addr, size))
    if sys.byteorder != "little":
        a.byteswap()
    return a


def check_fill_tail(store, cfg, plan):
    """The last time chunk holds rows beyond the extent; they must be zero fill."""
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
    """Yield (gid, column, offset, values array('h') of length dims[0])."""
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
            vals = array("h")
            for t0, a in loaded:
                n = rows_in(cfg, t0)
                vals.extend(a[s:n * cc:cc])
            if len(vals) != cfg["dims"][0]:
                raise H.H5Error(f"gid {gid}: {len(vals)} values")
            yield gid, c, s, vals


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
    tail = check_fill_tail(store, cfg, plan)
    neg = big = 0
    for _gid, _c, _s, vals in extract_sites(store, cfg, plan):
        neg += sum(1 for v in vals if v < VALID_MIN)
        big += sum(1 for v in vals if v > VALID_MAX)
    if a.chunk_list_sha256 and plan["chunk_list_sha256"] != a.chunk_list_sha256:
        raise SystemExit(f"pin mismatch chunk_list_sha256 {plan['chunk_list_sha256']}")
    out = {k: v for k, v in plan.items() if k != "coordinates"}
    out["fill_tail_chunks"] = len(tail)
    out["values_below_min"] = neg
    out["values_above_max"] = big
    Path(a.plan).write_text(json.dumps(out, indent=1) + "\n")
    print(f"complete chunks={plan['chunk_count']} chunk_bytes={plan['chunk_bytes']} "
          f"leaves={plan['btree_leaf_count']} chunk_list_sha256={plan['chunk_list_sha256']} "
          f"fill_tail_chunks={len(tail)} below_min={neg} above_max={big}")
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
