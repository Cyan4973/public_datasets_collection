#!/usr/bin/env python3
"""Selection, range planning and extraction for NSRDB GOES v3.2.2 nsrdb_2010.h5 /cloud_type.

Subcommands (used by download.sh)
  need    walk the cached HDF5 metadata; if bytes are missing, write a curl
          config (one exact byte range per missing piece, If-Match pinned to
          the object ETag) and exit 10; otherwise validate everything (header,
          B-tree leaf count, time_index, meta layout, chunk-list pin, fill
          tail, every used code in {-15, 0..12}), write plan.json and exit 0.
  commit  move complete ``<off>_<len>.bin.part`` files into place and delete
          truncated ones.

Fixed selection (documented in README/manifest):
  * site-chunk columns c = 40 + 80*i, i = 0..24 (25 of the 2018 full
    1000-site columns; the partial 2019th column, 267 sites, is never used);
  * within each column the sites at in-chunk offset 3, 9, ..., 999 (stride 6,
    167 sites), i.e. gid = 1000*c + 3 + 6*k;
  * all 9 time chunks of each selected column (origins 0, 2000, ..., 16000);
    the last one holds 1520 valid rows (17520 = 8*2000 + 1520).
Chunk byte offsets come only from the version-1 chunk B-tree leaves.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402

EXIT_NEED = 10

PSM_UNITS = ("'N/A': -15, 'Clear': 0, 'Probably Clear': 1, 'Fog': 2, 'Water': 3, "
             "'Super-Cooled Water': 4, 'Mixed': 5, 'Opaque Ice': 6, 'Cirrus': 7, "
             "'Overlapping': 8, 'Overshooting': 9, 'Unknown': 10, 'Dust': 11, 'Smoke': 12")

REAL = {
    "url": "https://nrel-pds-nsrdb.s3.amazonaws.com/GOES/aggregated/v3.2.2/nsrdb_2010.h5",
    "size": 1599024650686,
    "etag": '"2cd10cd923a20d7435752093a215a1e4-5957"',
    "dataset": "/cloud_type",
    "dims": [17520, 2018267],
    "chunk": [2000, 1000],
    "columns": [40 + 80 * i for i in range(25)],
    "site_offsets": list(range(3, 1000, 6)),
    "time_first": "2010-01-01 00:00:00+00:00",
    "time_last": "2010-12-31 23:30:00+00:00",
    "psm_units": PSM_UNITS,
    "data_source": "UW-GOES",
    "btree_root": 1562681797870,
    "leaf_count": 9 * 2019,
    "meta_address": 444144,
    "meta_size": 262374710,
}

NA_CODE = -15
VALID_CODES = [NA_CODE] + list(range(0, 13))
VALID_BYTES = bytes(v & 0xFF for v in VALID_CODES)
MAX_NA_FRACTION = 0.80  # a site with more N/A than this is excluded
NEAR_DUP_PERCENT = 95  # a site agreeing at >= this percent of time steps with an earlier kept site of its column is excluded
META_ROW = 130  # latitude f32 @0, longitude f32 @4, elevation i16 @8, timezone i16 @10, country S36 @12, state S31 @48, county S51 @79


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


def signed(b: int) -> int:
    return b - 256 if b > 127 else b


def site_status(vals: bytes):
    """Return (keep, na_fraction, n_distinct). Same rule in verify.py."""
    na = vals.count(NA_CODE & 0xFF) / len(vals)
    distinct = len(set(vals))
    return (na <= MAX_NA_FRACTION and distinct > 1), na, distinct


def same_steps(a: bytes, b: bytes) -> int:
    """Number of time steps at which two equal-length code series are identical."""
    x = int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
    return x.to_bytes(len(a), "little").count(0)


def near_duplicate(a: bytes, b: bytes) -> bool:
    return 100 * same_steps(a, b) >= NEAR_DUP_PERCENT * len(a)


def check_header(ds, cfg):
    dt = ds.dtype
    a = ds.attrs
    problems = []
    if ds.dims != cfg["dims"]:
        problems.append(f"dims {ds.dims}")
    if not (dt["class"] == 0 and dt["size"] == 1 and dt["signed"]
            and dt["precision"] == 8 and dt["bit_offset"] == 0):
        problems.append(f"dtype {dt}")
    if ds.layout_class != 2 or ds.chunk_dims != cfg["chunk"] + [1]:
        problems.append(f"layout {ds.layout_class} chunk {ds.chunk_dims}")
    if ds.filters:
        problems.append(f"filter pipeline {ds.filters}")
    for k in ("scale_factor", "psm_scale_factor"):
        if a.get(k) != 1:
            problems.append(f"{k} {a.get(k)!r}")
    for k in ("psm_units", "units"):
        if a.get(k) != cfg["psm_units"]:
            problems.append(f"{k} {a.get(k)!r}")
    if a.get("physical_min") != -15 or a.get("physical_max") != 12:
        problems.append(f"physical range {a.get('physical_min')!r}..{a.get('physical_max')!r}")
    if a.get("data_source") != cfg["data_source"]:
        problems.append(f"data_source {a.get('data_source')!r}")
    if "btree_root" in cfg and ds.btree != cfg["btree_root"]:
        problems.append(f"btree root {ds.btree}")
    if problems:
        raise H.H5Error(f"{ds.name}: unexpected header: " + "; ".join(problems))


def parse_compound(b):
    """Members [(name, offset, dtype)] of a version-1 or -3 compound datatype message."""
    cls, ver = b[0] & 0x0F, b[0] >> 4
    if cls != 6 or ver not in (1, 3):
        raise H.H5Error(f"not a v1/v3 compound datatype (class {cls} version {ver})")
    nmem = b[1] | (b[2] << 8)
    size = struct.unpack_from("<I", b, 4)[0]
    pos, out = 8, []
    for _ in range(nmem):
        end = b.index(b"\0", pos)
        name = b[pos:end].decode()
        if ver == 3:
            pos = end + 1
            nb = 1 if size < 256 else 2 if size < 65536 else 4
            off = int.from_bytes(b[pos:pos + nb], "little")
            pos += nb
        else:
            nl = end - pos + 1
            pos += nl + (-nl) % 8
            off = struct.unpack_from("<I", b, pos)[0]
            pos += 4 + 28
        sub = H.parse_datatype(b, pos)
        plen = {0: 4, 1: 12, 3: 0}.get(sub["class"])
        if plen is None:
            raise H.H5Error(f"compound member {name}: unsupported class {sub['class']}")
        out.append((name, off, sub))
        pos += 8 + plen
    return size, out


def check_meta(f, cfg):
    ds = f.dataset("/meta")
    raw = None
    for mtype, _fl, body in f.messages(f.resolve("/meta")):
        if mtype == 0x03:
            raw = body
    size, members = parse_compound(raw)
    got = [(n, o, d["class"], d["size"]) for n, o, d in members]
    want = [("latitude", 0, 1, 4), ("longitude", 4, 1, 4), ("elevation", 8, 0, 2),
            ("timezone", 10, 0, 2), ("country", 12, 3, 36), ("state", 48, 3, 31),
            ("county", 79, 3, 51)]
    if size != META_ROW or got != want or ds.dims != [cfg["dims"][1]] or ds.layout_class != 1:
        raise H.H5Error(f"unexpected /meta layout size={size} members={got} dims={ds.dims}")
    if ds.size != cfg["dims"][1] * META_ROW:
        raise H.H5Error(f"/meta storage size {ds.size}")
    if "meta_address" in cfg and (ds.address != cfg["meta_address"] or ds.size != cfg["meta_size"]):
        raise H.H5Error(f"/meta at {ds.address} size {ds.size}")
    return ds


def meta_ranges(cfg, meta_ds):
    cc = cfg["chunk"][1]
    return {c: (meta_ds.address + META_ROW * cc * c, META_ROW * cc) for c in cfg["columns"]}


def decode_meta_row(b, pos=0):
    lat, lon, elev, tz = struct.unpack_from("<ffhh", b, pos)
    country = b[pos + 12:pos + 48].split(b"\0", 1)[0].decode("utf-8", "replace")
    return lat, lon, elev, tz, country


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
    ct = f.dataset(cfg["dataset"])
    check_header(ct, cfg)
    meta_ds = check_meta(f, cfg)
    times_ds = f.dataset("/time_index")
    want = wanted_origins(cfg)
    index = f.chunk_index(ct, want)
    if "leaf_count" in cfg and f.last_leaf_count != cfg["leaf_count"]:
        raise H.H5Error(f"B-tree has {f.last_leaf_count} leaves, expected {cfg['leaf_count']}")
    if set(index) != want:
        raise H.H5Error(f"B-tree lacks chunks {sorted(want - set(index))[:5]}")
    chunk_bytes = cfg["chunk"][0] * cfg["chunk"][1]
    chunks = []
    for origin in sorted(index):
        addr, size, fmask = index[origin]
        if size != chunk_bytes or fmask != 0:
            raise H.H5Error(f"chunk {origin} stored size {size} mask {fmask}")
        if addr + size > cfg["size"]:
            raise H.H5Error(f"chunk {origin} beyond EOF")
        chunks.append((origin[0], origin[1], addr, size))
    spans = sorted((a, a + s) for _t, _c, a, s in chunks)
    for (_a0, a1), (b0, _b1) in zip(spans, spans[1:]):
        if b0 < a1:
            raise H.H5Error("selected chunks overlap")
    missing = []
    try:
        traw = read_contiguous(f, times_ds)
    except H.Need as need:
        missing.extend(need.ranges)
        traw = None
    mranges = meta_ranges(cfg, meta_ds)
    missing.extend(r for r in mranges.values() if not store.has(*r))
    if need_chunks:
        missing.extend((a, s) for _t, _c, a, s in chunks if not store.has(a, s))
    if missing:
        raise H.Need(missing)
    tw = times_ds.dtype["size"]
    if times_ds.dims != [cfg["dims"][0]] or times_ds.dtype["class"] != 3:
        raise H.H5Error(f"unexpected time_index {times_ds.describe()}")
    times = [traw[i * tw:(i + 1) * tw].split(b"\0", 1)[0].decode() for i in range(cfg["dims"][0])]
    if times[0] != cfg["time_first"] or times[-1] != cfg["time_last"]:
        raise H.H5Error(f"time_index spans {times[0]} .. {times[-1]}")
    if len(set(times)) != len(times) or times != sorted(times):
        raise H.H5Error("time_index not strictly increasing")
    sites = {}
    cc = cfg["chunk"][1]
    for c, (off, ln) in mranges.items():
        block = store.read(off, ln)
        for s in cfg["site_offsets"]:
            sites[c * cc + s] = decode_meta_row(block, META_ROW * s)
    text = "".join(f"{t}\t{c}\t{a}\t{s}\n" for t, c, a, s in chunks)
    return {
        "url": cfg["url"],
        "file_size": cfg["size"],
        "etag": cfg["etag"],
        "cloud_type": ct.describe(),
        "btree_leaf_count": f.last_leaf_count,
        "chunks": chunks,
        "chunk_count": len(chunks),
        "chunk_bytes": sum(c[3] for c in chunks),
        "chunk_list_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "meta_ranges": sorted(mranges.values()),
        "sites": sites,
        "time_first": times[0],
        "time_last": times[-1],
    }


def load_chunk(store, addr, size):
    return store.read(addr, size)


def check_chunks(store, cfg, plan):
    """Fatal unless every used byte is a valid code and every fill-tail byte is 0.

    Returns (code counts over the used rows of the selected chunks, fill-tail chunk list)."""
    cc = cfg["chunk"][1]
    counts = {v: 0 for v in VALID_CODES}
    tail = []
    for t0, c0, addr, size in plan["chunks"]:
        b = load_chunk(store, addr, size)
        n = rows_in(cfg, t0)
        used = b[:n * cc]
        bad = used.translate(None, VALID_BYTES)
        if bad:
            raise H.H5Error(f"chunk ({t0},{c0}) holds invalid codes {sorted(set(signed(x) for x in bad))[:8]}")
        for v in VALID_CODES:
            counts[v] += used.count(v & 0xFF)
        if n < cfg["chunk"][0]:
            if b[n * cc:].count(0) != len(b) - n * cc:
                raise H.H5Error(f"chunk ({t0},{c0}) rows >= {n} are not zero fill")
            tail.append((t0, c0))
    return counts, tail


def extract_sites(store, cfg, plan):
    """Yield (gid, column, offset, values bytes of length dims[0], raw int8 codes)."""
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
            vals = b"".join(raw[s:rows_in(cfg, t0) * cc:cc] for t0, raw in loaded)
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
    if a.chunk_list_sha256 and plan["chunk_list_sha256"] != a.chunk_list_sha256:
        raise SystemExit(f"pin mismatch chunk_list_sha256 {plan['chunk_list_sha256']}")
    counts, tail = check_chunks(store, cfg, plan)
    out = {k: v for k, v in plan.items() if k != "sites"}
    out["fill_tail_chunks"] = len(tail)
    out["code_counts"] = {str(k): v for k, v in counts.items()}
    Path(a.plan).write_text(json.dumps(out, indent=1) + "\n")
    print(f"complete chunks={plan['chunk_count']} chunk_bytes={plan['chunk_bytes']} "
          f"leaves={plan['btree_leaf_count']} chunk_list_sha256={plan['chunk_list_sha256']} "
          f"fill_tail_chunks={len(tail)} code_counts={json.dumps(out['code_counts'])}")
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
