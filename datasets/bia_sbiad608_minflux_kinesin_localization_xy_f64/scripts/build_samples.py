#!/usr/bin/env python3
"""Build S-BIAD608 MINFLUX 2-D live-cell localisation samples (x,y float64 LE).

For every pinned .npy member of the four set zips (06, 07, 08, 09), stream the
member through zipfile (never extracted to disk), parse the npy header and its
structured descr, and for each record take the final MINFLUX iteration
itr[n_itr-1].loc[0:2] where the top-level vld flag is True. One sample per npy
file: interleaved [x0, y0, x1, y1, ...] little-endian IEEE-754 float64 in
record (acquisition) order.

usage: build_samples.py MEMBERS_TSV DOWNLOAD_DIR SAMPLES_DIR INDEX_PATH STATS_PATH DATASET_ID SERIES_ID DATA_ROOT
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import sys
import zipfile
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from npy_struct import read_header  # noqa: E402

MIN_VALUES = 1000          # drop npy files yielding fewer than 1000 values (500 valid localisations)
ABS_LIMIT = 1e-3           # metres; MINFLUX field of view is a few micrometres
CHUNK_RECORDS = 16384


def load_members(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = None
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            rows.append(dict(zip(header, parts)))
    return rows


def record_struct(info):
    """Composite struct over one record picking last-iteration fields + vld + tid."""
    f = info["fields"]
    itr_off, itr_kind, itr_shape, itr_size = f["itr"]
    if itr_kind != "struct" or len(itr_shape) != 1:
        raise ValueError(f"itr is not a 1-D struct sub-array: {f['itr']}")
    last = itr_shape[0] - 1
    loc_off, loc_code, loc_shape, _ = f["itr.loc"]
    idx_off, idx_code, idx_shape, _ = f["itr.itr"]
    vld_off, vld_code, vld_shape, _ = f["vld"]
    tid_off, tid_code, tid_shape, _ = f["tid"]
    if (loc_code, loc_shape) != ("<f8", (3,)):
        raise ValueError(f"itr.loc must be <f8 (3,), got {loc_code} {loc_shape}")
    if (idx_code, idx_shape) != ("<i4", ()):
        raise ValueError(f"itr.itr must be <i4, got {idx_code}")
    if (vld_code, vld_shape) != ("|b1", ()):
        raise ValueError(f"vld must be |b1, got {vld_code}")
    if (tid_code, tid_shape) != ("<i4", ()):
        raise ValueError(f"tid must be <i4, got {tid_code}")
    picks = sorted([
        (idx_off + last * itr_size, "i", 4, "itr_index"),
        (loc_off + last * itr_size, "ddd", 24, "xyz"),
        (tid_off, "i", 4, "tid"),
        (vld_off, "?", 1, "vld"),
    ])
    fmt = "<"
    pos = 0
    order = []
    for off, code, size, name in picks:
        if off < pos:
            raise ValueError("overlapping picked fields")
        if off > pos:
            fmt += f"{off - pos}x"
        fmt += code
        pos = off + size
        order.append(name)
    if pos > info["itemsize"]:
        raise ValueError("picked field beyond itemsize")
    if pos < info["itemsize"]:
        fmt += f"{info['itemsize'] - pos}x"
    st = struct.Struct(fmt)
    assert st.size == info["itemsize"], (st.size, info["itemsize"])
    return st, order, last


def extract_member(zf, name, expect):
    with zf.open(name) as fh:
        info = read_header(fh)
        if info["n_records"] != int(expect["n_records"]) or info["itemsize"] != int(expect["itemsize"]):
            raise ValueError(f"{name}: header {info['n_records']}x{info['itemsize']} != pinned "
                             f"{expect['n_records']}x{expect['itemsize']}")
        if info["header_bytes"] + info["n_records"] * info["itemsize"] != int(expect["uncompressed_size"]):
            raise ValueError(f"{name}: header + records != member size")
        st, order, last = record_struct(info)
        want_idx = int(expect["last_itr_index"])
        i_idx, i_tid, i_vld = order.index("itr_index"), order.index("tid"), order.index("vld")
        i_xyz = order.index("xyz")  # xyz expands to 3 items
        # positions in the unpacked tuple
        pos = []
        k = 0
        for nm in order:
            pos.append(k)
            k += 3 if nm == "xyz" else 1
        p_idx, p_tid, p_vld, p_x = pos[i_idx], pos[i_tid], pos[i_vld], pos[i_xyz]
        out = array("d")
        tids = set()
        n_rec = n_valid = 0
        bad_idx = 0
        nonzero_z = 0
        remaining = info["n_records"]
        while remaining:
            take = min(CHUNK_RECORDS, remaining)
            buf = fh.read(take * info["itemsize"])
            if len(buf) != take * info["itemsize"]:
                raise ValueError(f"{name}: truncated record data")
            for rec in st.iter_unpack(buf):
                n_rec += 1
                if rec[p_idx] != want_idx:
                    bad_idx += 1
                if not rec[p_vld]:
                    continue
                x, y, z = rec[p_x], rec[p_x + 1], rec[p_x + 2]
                if z != 0.0:
                    nonzero_z += 1
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise ValueError(f"{name}: non-finite valid localisation at record {n_rec - 1}")
                if abs(x) >= ABS_LIMIT or abs(y) >= ABS_LIMIT:
                    raise ValueError(f"{name}: |x|,|y| >= {ABS_LIMIT} m at record {n_rec - 1}")
                out.append(x)
                out.append(y)
                tids.add(rec[p_tid])
                n_valid += 1
            remaining -= take
        if fh.read(1):
            raise ValueError(f"{name}: trailing bytes after records")
        # reaching EOF makes zipfile verify the member CRC-32
    if bad_idx:
        raise ValueError(f"{name}: {bad_idx} records whose itr[{last}].itr != {want_idx}")
    if nonzero_z:
        raise ValueError(f"{name}: {nonzero_z} valid records with z != 0 (not 2-D mode)")
    return info, last, out, n_rec, n_valid, len(tids)


def main():
    members_tsv, dl_dir, samples_dir, index_path, stats_path, dataset_id, series_id, data_root = sys.argv[1:9]
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('d').tobytes()")
    rows = load_members(members_tsv)
    series_dir = os.path.join(samples_dir, series_id)
    os.makedirs(series_dir, exist_ok=True)
    index_rows = []
    stats = {"files": [], "dropped": []}
    by_zip = {}
    for r in rows:
        by_zip.setdefault(r["zip"], []).append(r)
    for zname in sorted(by_zip):
        zpath = os.path.join(dl_dir, zname)
        with zipfile.ZipFile(zpath) as zf:
            for r in sorted(by_zip[zname], key=lambda r: r["member"]):
                info, last, vals, n_rec, n_valid, n_tid = extract_member(zf, r["member"], r)
                set_id = zname.split("_", 1)[0]
                stem = r["member"][:-4].replace("/", "__")
                entry = {
                    "zip": zname, "member": r["member"], "set": set_id, "schema": r["schema"],
                    "npy_version": info["version"], "itemsize": info["itemsize"],
                    "n_records": n_rec, "n_valid": n_valid, "n_tracks": n_tid,
                    "valid_fraction": round(n_valid / n_rec, 6) if n_rec else 0.0,
                    "last_itr_index": last,
                }
                if len(vals) < MIN_VALUES:
                    entry["reason"] = f"fewer than {MIN_VALUES} values"
                    stats["dropped"].append(entry)
                    print(f"drop {zname}:{r['member']} values={len(vals)}", flush=True)
                    continue
                if min(vals[0::2]) == max(vals[0::2]) or min(vals[1::2]) == max(vals[1::2]):
                    raise ValueError(f"{r['member']}: constant x or y")
                raw = vals.tobytes()
                fname = f"{set_id}__{stem}.f64"
                out = os.path.join(series_dir, fname)
                with open(out + ".tmp", "wb") as fo:
                    fo.write(raw)
                os.replace(out + ".tmp", out)
                xs = vals[0::2]
                ys = vals[1::2]
                row = {
                    "dataset_id": dataset_id,
                    "series_id": series_id,
                    "sample_path": os.path.relpath(out, data_root),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(raw),
                    "value_count": len(vals),
                    "localization_count": n_valid,
                    "value_layout": "interleaved [x, y] metres",
                    "source_zip": zname,
                    "source_member": r["member"],
                    "set": set_id,
                    "npy_schema": r["schema"],
                    "npy_records": n_rec,
                    "valid_records": n_valid,
                    "track_ids": n_tid,
                    "min_x": min(xs), "max_x": max(xs),
                    "min_y": min(ys), "max_y": max(ys),
                    "min": min(vals), "max": max(vals),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
                index_rows.append(row)
                entry["values"] = len(vals)
                stats["files"].append(entry)
                print(f"ok {set_id} {r['member']} records={n_rec} valid={n_valid} tracks={n_tid} "
                      f"values={len(vals)}", flush=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path + ".tmp", "w", encoding="utf-8") as fo:
        for row in index_rows:
            fo.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    stats["sample_count"] = len(index_rows)
    stats["total_values"] = sum(r["value_count"] for r in index_rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    with open(stats_path, "w", encoding="utf-8") as fo:
        json.dump(stats, fo, indent=1)
    print(f"samples={stats['sample_count']} values={stats['total_values']} bytes={stats['total_bytes']} "
          f"dropped={len(stats['dropped'])}")


if __name__ == "__main__":
    main()
