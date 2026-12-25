"""Overture transportation segment connectors[].at -> little-endian float64 samples.

Subcommands (pure stdlib; network I/O lives in download.sh, never here):

  footer       validate one fetched parquet footer and print the byte ranges of the
               connectors.list.element.at column chunks of its leading row groups
  check-chunk  validate one fetched column chunk (page tiling, value count, full
               decode, every value finite and in [0, 1])
  build        decode the local chunks into one sample per partition file + index
  verify       independently re-derive every sample from the local chunks and check
               bytes, index fields, value policy, degeneracy and manifest totals

Sample rule: the files listed in files.tsv (every 2nd part-NNNNN file of release
2026-12-16.0 transportation/type=segment, i.e. parts 0, 2, ..., 126), each bounded to
its first LEADING_ROW_GROUPS (12) of 128 row groups; the sample is the concatenation of
those row groups' connectors.list.element.at values in stored row-group / segment /
list order. Values exist only where the definition level is 4 (max); null lists,
empty lists, null elements and null `at` emit nothing and are counted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ovpq  # noqa: E402

DATASET_ID = "overture_transportation_segment_connector_lr_at_f64"
SERIES_ID = "connector_at_f64"
COLUMN = "connectors.list.element.at"
LEADING_ROW_GROUPS = 12
MAX_DEF, MAX_REP = 4, 1
FILL_LIMIT = 0.80
RELEASE = "2026-12-16.0"


# ----------------------------------------------------------------- shared --


def load_files(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "files.tsv"), encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            part, key, size, etag = line.split("\t")
            rows.append({"part": int(part), "key": key, "size": int(size), "etag": etag})
    if not rows:
        raise SystemExit("files.tsv is empty")
    return rows


def file_dir(downloads, part):
    return os.path.join(downloads, f"part-{part:05d}")


def parse_footer(path, size):
    tail = open(path, "rb").read()
    if len(tail) < 12:
        raise ovpq.ParquetError("footer file too short")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 != len(tail):
        raise ovpq.ParquetError(f"footer file holds {len(tail)} bytes, footer length field says {meta_len}+8")
    meta, meta_start = ovpq.read_footer(tail, size)
    leaves = ovpq.schema_leaves(meta)
    leaf = leaves.get(COLUMN)
    if leaf is None:
        raise ovpq.ParquetError(f"schema has no {COLUMN}")
    if leaf["type"] != 5 or leaf["max_def"] != MAX_DEF or leaf["max_rep"] != MAX_REP:
        raise ovpq.ParquetError(f"unexpected leaf {leaf}")
    rgs = ovpq.row_groups(meta)
    if len(rgs) < LEADING_ROW_GROUPS:
        raise ovpq.ParquetError(f"only {len(rgs)} row groups")
    kv = {k.get(1): k.get(2) for k in meta.get(5, [])}
    sv = kv.get(b"schema_versions", b"")
    if b'"overture-schema-theme-transportation"' not in sv:
        raise ovpq.ParquetError("footer lacks Overture transportation schema_versions metadata")
    chunks = []
    for i in range(LEADING_ROW_GROUPS):
        col = rgs[i]["columns"].get(COLUMN)
        if col is None:
            raise ovpq.ParquetError(f"row group {i} lacks {COLUMN}")
        if col["type"] != 5 or col["codec"] not in (0, 6):
            raise ovpq.ParquetError(f"row group {i}: type {col['type']} codec {col['codec']}")
        start, length = ovpq.chunk_range(col)
        if start < 4 or start + length > meta_start:
            raise ovpq.ParquetError(f"row group {i}: chunk range outside the data area")
        chunks.append({"rg": i, "start": start, "length": length, "col": col, "num_rows": rgs[i]["num_rows"]})
    return {"meta": meta, "leaf": leaf, "chunks": chunks, "total_rows": meta[3], "row_groups": len(rgs),
            "created_by": meta.get(6, b"").decode(errors="replace"), "schema_versions": sv.decode(errors="replace")}


def extract_values(reps, defs, values, max_def, max_rep):
    """Dremel levels -> the emitted values (def == max_def only), row count and def histogram."""
    if len(reps) != len(defs):
        raise ValueError("repetition/definition level counts differ")
    present = defs.count(max_def)
    if len(values) != present * 8:
        raise ValueError(f"{len(values)} value bytes for {present} defined slots")
    rows = reps.count(0) if max_rep else len(defs)
    return {"values": bytes(values), "rows": rows, "def_counts": {d: defs.count(d) for d in range(max_def + 1)}}


def decode_chunk(path, chunk, leaf, stats=None):
    data = open(path, "rb").read()
    if len(data) != chunk["length"]:
        raise ovpq.ParquetError(f"{path}: {len(data)} bytes, expected {chunk['length']}")
    fh = ovpq.RangeFile(data, chunk["start"])
    walk = ovpq.walk_pages(fh, chunk["col"])
    reps, defs, vals = ovpq.read_fixed_column(fh, chunk["col"], leaf, stats)
    ex = extract_values(reps, defs, vals, MAX_DEF, MAX_REP)
    if ex["rows"] != chunk["num_rows"]:
        raise ovpq.ParquetError(f"{path}: {ex['rows']} rows from levels, footer says {chunk['num_rows']}")
    check_values(ex["values"], path)
    ex["pages"] = walk["pages"]
    return ex


def check_values(buf, label):
    n = len(buf) // 8
    for x in struct.unpack(f"<{n}d", buf):
        if not (0.0 <= x <= 1.0):  # also rejects NaN; +-inf fail the range
            raise ovpq.ParquetError(f"{label}: value {x!r} outside [0, 1] or not finite")


def value_profile(buf):
    n = len(buf) // 8
    vals = struct.unpack(f"<{n}d", buf)
    bits = struct.unpack(f"<{n}Q", buf)
    c = Counter(bits)
    zero_bits, one_bits = struct.unpack("<Q", struct.pack("<d", 0.0))[0], struct.unpack("<Q", struct.pack("<d", 1.0))[0]
    negzero = c.get(1 << 63, 0)
    zeros = c.get(zero_bits, 0)
    ones = c.get(one_bits, 0)
    top_bits, top_count = c.most_common(1)[0]
    f32_exact_interior = sum(1 for x in vals if 0.0 < x < 1.0 and struct.unpack("<f", struct.pack("<f", x))[0] == x)
    interior = n - zeros - ones - negzero
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct": len(c),
        "zero_share": zeros / n,
        "one_share": ones / n,
        "interior_share": interior / n,
        "negative_zero_count": negzero,
        "top_value_share": top_count / n,
        "top_value": struct.unpack("<d", struct.pack("<Q", top_bits))[0],
        "interior_float32_exact": f32_exact_interior,
        "interior_count": interior,
    }


def read_manifest_series(path):
    """Minimal manifest reader: sample_count / total_size_bytes of [[series]] id=SERIES_ID."""
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        return None
    with open(path, "rb") as fh:
        m = tomllib.load(fh)
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise SystemExit(f"manifest has no series {SERIES_ID}")


# ----------------------------------------------------------- subcommands --


def cmd_footer(a):
    info = parse_footer(a.tail, a.size)
    for c in info["chunks"]:
        print(f"{c['rg']}\t{c['start']}\t{c['length']}\t{c['col']['num_values']}")
    print(f"footer ok rows={info['total_rows']} row_groups={info['row_groups']} created_by={info['created_by']}",
          file=sys.stderr)


def cmd_check_chunk(a):
    info = parse_footer(a.tail, a.size)
    chunk = info["chunks"][a.rg]
    ex = decode_chunk(a.chunk, chunk, info["leaf"])
    print(f"chunk ok rg={a.rg} rows={ex['rows']} values={len(ex['values']) // 8} pages={ex['pages']}")


def derive_sample(downloads, f):
    """Decode one file's leading row groups; returns (sample bytes, details)."""
    d = file_dir(downloads, f["part"])
    info = parse_footer(os.path.join(d, "footer.bin"), f["size"])
    parts = []
    rows = 0
    defs = Counter()
    page_stats = {}
    for c in info["chunks"]:
        ex = decode_chunk(os.path.join(d, f"rg{c['rg']:03d}.chunk"), c, info["leaf"], page_stats)
        parts.append(ex["values"])
        rows += ex["rows"]
        defs.update(ex["def_counts"])
    buf = b"".join(parts)
    return buf, {"rows": rows, "def_counts": {str(k): defs[k] for k in sorted(defs)}, "pages": page_stats,
                 "file_rows": info["total_rows"], "file_row_groups": info["row_groups"],
                 "created_by": info["created_by"]}


def sample_rel(f):
    return f"samples/{DATASET_ID}/{SERIES_ID}/part-{f['part']:05d}_rg000-{LEADING_ROW_GROUPS - 1:03d}.f64le.bin"


def cmd_build(a):
    files = load_files(a.recipe_dir)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    for name in os.listdir(out_dir):  # rebuilds start clean
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    total_bytes = total_values = 0
    agg = Counter()
    for f in files:
        buf, det = derive_sample(a.downloads, f)
        prof = value_profile(buf)
        rel = sample_rel(f)
        tmp = os.path.join(a.data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(buf)
        os.replace(tmp, os.path.join(a.data_root, rel))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(buf),
            "value_count": prof["value_count"],
            "sha256": hashlib.sha256(buf).hexdigest(),
            "min": prof["min"],
            "max": prof["max"],
            "distinct_values": prof["distinct"],
            "zero_share": round(prof["zero_share"], 6),
            "one_share": round(prof["one_share"], 6),
            "interior_share": round(prof["interior_share"], 6),
            "negative_zero_count": prof["negative_zero_count"],
            "interior_float32_exact": prof["interior_float32_exact"],
            "release": RELEASE,
            "source_key": f["key"],
            "source_part": f["part"],
            "row_groups": f"0-{LEADING_ROW_GROUPS - 1}",
            "segments": det["rows"],
            "def_level_counts": det["def_counts"],
        }
        if prof["top_value_share"] >= FILL_LIMIT:
            raise SystemExit(f"{rel}: one value holds {prof['top_value_share']:.3f} of the sample")
        if prof["distinct"] < 100:
            raise SystemExit(f"{rel}: only {prof['distinct']} distinct values")
        index_rows.append(row)
        total_bytes += len(buf)
        total_values += prof["value_count"]
        agg.update({"zeros": round(prof["zero_share"] * prof["value_count"]),
                    "ones": round(prof["one_share"] * prof["value_count"]),
                    "interior": prof["interior_count"], "segments": det["rows"],
                    "interior_f32_exact": prof["interior_float32_exact"]})
        for k, v in det["def_counts"].items():
            agg[f"def{k}"] += v
        for k, v in det["pages"].items():
            agg[f"pages_{k}"] += v
        print(f"{rel} values={prof['value_count']} segments={det['rows']} zero={prof['zero_share']:.3f} "
              f"one={prof['one_share']:.3f} interior={prof['interior_share']:.3f} distinct={prof['distinct']} "
              f"pages={det['pages']}")
    tmp = a.index + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, a.index)
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
             "total_size_bytes": total_bytes, "total_values": total_values,
             "median_values": sizes[len(sizes) // 2], "min_values": sizes[0], "max_values": sizes[-1],
             "aggregate": dict(agg)}
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))
    s = read_manifest_series(a.manifest)
    if s is not None and (s.get("sample_count") != len(index_rows) or s.get("total_size_bytes") != total_bytes):
        print(f"WARNING: manifest says sample_count={s.get('sample_count')} total_size_bytes="
              f"{s.get('total_size_bytes')}; realized {len(index_rows)} / {total_bytes}", file=sys.stderr)


def cmd_verify(a):
    files = load_files(a.recipe_dir)
    rows = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    if len(rows) != len(files):
        raise SystemExit(f"index has {len(rows)} rows, files.tsv {len(files)}")
    seen_hashes = set()
    total_bytes = total_values = 0
    expected_keys = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                     "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir) if n.endswith(".bin"))
    if on_disk != sorted(os.path.basename(sample_rel(f)) for f in files):
        raise SystemExit("sample directory does not hold exactly the expected files")
    for f, r in zip(files, rows):
        missing = expected_keys - set(r)
        if missing:
            raise SystemExit(f"index row lacks {sorted(missing)}")
        rel = sample_rel(f)
        if r["sample_path"] != rel or r["dataset_id"] != DATASET_ID or r["series_id"] != SERIES_ID:
            raise SystemExit(f"index row mismatch for part {f['part']}: {r['sample_path']}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r["float_format"]) != \
                ("float", 64, "little", 8, "ieee754"):
            raise SystemExit(f"{rel}: wrong type fields")
        stored = open(os.path.join(a.data_root, rel), "rb").read()
        want, det = derive_sample(a.downloads, f)  # independent re-decode from the local chunks
        if stored != want:
            raise SystemExit(f"{rel}: stored bytes differ from a fresh decode")
        if len(stored) != r["sample_size_bytes"] or len(stored) % 8 or len(stored) // 8 != r["value_count"]:
            raise SystemExit(f"{rel}: size fields inconsistent")
        if hashlib.sha256(stored).hexdigest() != r["sha256"]:
            raise SystemExit(f"{rel}: sha256 mismatch")
        n = len(stored) // 8
        vals = struct.unpack(f"<{n}d", stored)
        if any(not math.isfinite(x) or x < 0.0 or x > 1.0 for x in vals):
            raise SystemExit(f"{rel}: non-finite or out-of-range value")
        if min(vals) != r["min"] or max(vals) != r["max"]:
            raise SystemExit(f"{rel}: min/max differ from the stored float64 values")
        if det["rows"] != r["segments"] or det["def_counts"] != r["def_level_counts"]:
            raise SystemExit(f"{rel}: segment or definition-level counts differ")
        if n < 1000:
            raise SystemExit(f"{rel}: only {n} values")
        c = Counter(vals)
        top = c.most_common(1)[0][1] / n
        if len(c) < 100 or top >= FILL_LIMIT:
            raise SystemExit(f"{rel}: degenerate (distinct={len(c)}, top share={top:.3f})")
        zero = c.get(0.0, 0) / n  # Counter merges -0.0 with 0.0; negative zeros are reported separately
        one = c.get(1.0, 0) / n
        if zero >= FILL_LIMIT or one >= FILL_LIMIT or 1.0 - zero - one <= 0.0:
            raise SystemExit(f"{rel}: endpoint shares {zero:.3f}/{one:.3f}")
        h = r["sha256"]
        if h in seen_hashes:
            raise SystemExit(f"{rel}: duplicate sample content")
        seen_hashes.add(h)
        total_bytes += len(stored)
        total_values += n
        print(f"verified {rel} values={n} zero={zero:.3f} one={one:.3f} interior={1 - zero - one:.3f} "
              f"distinct={len(c)}")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if total_values < 10000 or median < 1000:
        raise SystemExit(f"below floor: total {total_values}, median {median}")
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary output {total_bytes} exceeds 1 GB")
    s = read_manifest_series(a.manifest)
    if s is not None and (s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes):
        raise SystemExit(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')}"
                         f" != realized {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("footer")
    f.add_argument("--tail", required=True)
    f.add_argument("--size", type=int, required=True)
    c = sub.add_parser("check-chunk")
    c.add_argument("--tail", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--rg", type=int, required=True)
    c.add_argument("--chunk", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--recipe-dir", required=True)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--stats", required=True)
        b.add_argument("--manifest", required=True)
    a = p.parse_args()
    {"footer": cmd_footer, "check-chunk": cmd_check_chunk, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
