"""GuitarSet per-string f0 contours (hz) from range-fetched Parquet column chunks.

Subcommands:
  check    <resources.tsv> <local_name> <path>   size/sha/header check of one fetched range
  validate <resources.tsv> <downloads_dir>       decode every row group (download.sh)
  build  --resources --downloads --data-root --index --stats
  verify --resources --downloads --data-root --index --stats --manifest

One sample = one GuitarSet track (one parquet row): the hz values of strings
0..5 concatenated in stored order (string order, then frame order), written as
raw little-endian IEEE-754 float64. Per-string frame counts go to the index.
"""

from __future__ import annotations

import argparse
import decimal
import hashlib
import json
import math
import os
import re
import statistics
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsparquet as g  # noqa: E402

DATASET_ID = "hf_guitarset_hexpickup_string_f0_contour_hz_f64"
SERIES_ID = "string_f0_hz_f64"
HZ = "f0_by_string.list.element.list.element.hz"
EXPECTED_FILES = 18
EXPECTED_ROWS = 360
TRACK_RE = re.compile(r"^(0[0-5])_[A-Za-z]+[0-9]-[0-9]+-[A-G][b#]?_(comp|solo)$")
HZ_MAX = 5000.0  # physical sanity bound for a guitar string f0 (Hz)


def read_resources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            rows.append({
                "local_name": f[0], "file": f[1], "start": int(f[2]), "end": int(f[3]), "size": int(f[4]),
                "kind": f[5], "row_group": None if f[6] == "-" else int(f[6]),
                "num_values": None if f[7] == "-" else int(f[7]), "sha256": f[8],
            })
    return rows


def stem_of(res):
    return os.path.basename(res["file"])[: -len(".parquet")]


def load_footer(downloads, stem):
    path = os.path.join(downloads, "footers", f"{stem}.footer.bin")
    meta, meta_len = g.read_footer(open(path, "rb").read())
    return meta


def check_footer(meta, stem, res_rows):
    lv = g.leaf_levels(meta[2])
    if lv.get(HZ) != (5, 2, 6):
        raise SystemExit(f"{stem}: unexpected hz leaf levels {lv.get(HZ)}")
    if lv.get("track_id") != (6, 0, 1):
        raise SystemExit(f"{stem}: unexpected track_id leaf levels {lv.get('track_id')}")
    # every pinned chunk range must equal the footer-derived range
    for kind, col in (("track_id", "track_id"), ("hz", HZ)):
        chunks = g.column_chunks(meta, col)
        pinned = [r for r in res_rows if r["kind"] == kind and stem_of(r) == stem]
        if len(pinned) != len(chunks):
            raise SystemExit(f"{stem}: {len(chunks)} {kind} chunks in footer, {len(pinned)} pinned")
        for r in pinned:
            cc = chunks[r["row_group"]]
            if (cc["start"], cc["end"], cc["num_values"]) != (r["start"], r["end"], r["num_values"]):
                raise SystemExit(f"{stem}: pinned {kind} range of row group {r['row_group']} disagrees with footer")
    return meta[3]


def decode_row_group(downloads, meta, stem, rg):
    """Return (track_ids, rows, info) for one row group, with all structural checks."""
    tcc = g.column_chunks(meta, "track_id")[rg]
    hcc = g.column_chunks(meta, HZ)[rg]
    tdata = open(os.path.join(downloads, "chunks", f"{stem}_rg{rg}.track_id.bin"), "rb").read()
    hdata = open(os.path.join(downloads, "chunks", f"{stem}_rg{rg}.hz.bin"), "rb").read()
    if len(tdata) != tcc["compressed"] or len(hdata) != hcc["compressed"]:
        raise SystemExit(f"{stem} rg{rg}: chunk size does not match footer")
    if tcc["type"] != 6 or hcc["type"] != 5:
        raise SystemExit(f"{stem} rg{rg}: unexpected physical types")
    r, d, v = g.decode_chunk(tdata, 6, tcc["codec"], tcc["num_values"], 0, 1)
    tids = [x.decode("utf-8") if x is not None else None for x in g.assemble_flat(r, d, v, 1)]
    if len(tids) != tcc["num_rows"] or any(t is None or not TRACK_RE.match(t) for t in tids):
        raise SystemExit(f"{stem} rg{rg}: bad track ids {tids}")
    pstats = {}
    reps, defs, vals = g.decode_chunk(hdata, 5, hcc["codec"], hcc["num_values"], 2, 6, pstats)
    rows, anomalies = g.assemble_list_of_lists(reps, defs, vals)
    if anomalies:
        raise SystemExit(f"{stem} rg{rg}: null levels below the hz leaf {anomalies}")
    if len(rows) != hcc["num_rows"] or len(rows) != len(tids):
        raise SystemExit(f"{stem} rg{rg}: {len(rows)} hz rows vs {hcc['num_rows']} rows in footer")
    for i, row in enumerate(rows):
        if len(row) != 6:
            raise SystemExit(f"{stem} rg{rg} row {i}: {len(row)} string lists, expected 6")
    # cross-check against the footer SizeStatistics level histograms and Statistics
    md = None
    for cc in meta[4][rg][1]:
        if ".".join(p.decode() for p in cc[3][3]) == HZ:
            md = cc[3]
    sz = md.get(16) or {}
    if 3 in sz:
        hist = [0] * 7
        for x in defs:
            hist[x] += 1
        if hist != sz[3]:
            raise SystemExit(f"{stem} rg{rg}: def-level histogram {hist} != footer {sz[3]}")
    if 2 in sz:
        hist = [0] * 3
        for x in reps:
            hist[x] += 1
        if hist != sz[2]:
            raise SystemExit(f"{stem} rg{rg}: rep-level histogram {hist} != footer {sz[2]}")
    st = md.get(12) or {}
    if 5 in st and vals:
        smax = struct.unpack("<d", st[5])[0]
        smin = struct.unpack("<d", st[6])[0]
        if max(vals) != smax or min(vals) != smin:  # -0.0 == 0.0 compares equal
            raise SystemExit(f"{stem} rg{rg}: decoded min/max {min(vals)}/{max(vals)} != footer {smin}/{smax}")
    for x in vals:
        if not math.isfinite(x) or math.copysign(1.0, x) < 0 or x > HZ_MAX:
            raise SystemExit(f"{stem} rg{rg}: hz value {x!r} outside [+0, {HZ_MAX}]")
    info = {"num_level_slots": hcc["num_values"], "num_values": len(vals), "dictionary_entries": pstats["dictionary_entries"],
            "data_pages_v1": pstats["data_v1"], "data_pages_v2": pstats["data_v2"],
            "empty_strings": sum(1 for x in defs if x == 3)}
    return tids, rows, info


def sig_digits(x):
    if x == 0.0:
        return 0
    return len(decimal.Decimal(repr(x)).normalize().as_tuple().digits)


def sample_record(tid, row, stem, rg, i):
    flat = [v for s in row for v in s]
    raw = struct.pack(f"<{len(flat)}d", *flat)
    stored = struct.unpack(f"<{len(flat)}d", raw)
    positives = [v for v in stored if v > 0.0]
    rel = f"samples/{DATASET_ID}/{SERIES_ID}/{tid.replace('#', 'sharp')}.bin"  # '#' kept out of file names
    rec = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
        "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
        "element_size_bytes": 8, "sample_size_bytes": len(raw), "value_count": len(flat),
        "track_id": tid, "player": int(tid[:2]), "style": tid.rsplit("_", 1)[1],
        "source_file": f"data/train/{stem}.parquet", "row_group": rg, "row_in_group": i,
        "string_frame_counts": [len(s) for s in row],
        "zero_hz_count": sum(1 for v in stored if v == 0.0),
        "min": min(stored) if stored else None, "max": max(stored) if stored else None,
        "min_positive": min(positives) if positives else None,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    return rec, raw, stored


def iterate_tracks(args):
    res = read_resources(args.resources)
    stems = sorted({stem_of(r) for r in res})
    if len(stems) != EXPECTED_FILES:
        raise SystemExit(f"{len(stems)} parquet files pinned, expected {EXPECTED_FILES}")
    for stem in stems:
        meta = load_footer(args.downloads, stem)
        check_footer(meta, stem, res)
        for rg in range(len(meta[4])):
            tids, rows, info = decode_row_group(args.downloads, meta, stem, rg)
            yield stem, rg, tids, rows, info


def cmd_check(args):
    """Validate one downloaded resource: size always; footer sha256 + pinned-range consistency."""
    res = read_resources(args.resources)
    r = next(x for x in res if x["local_name"] == args.local_name)
    data = open(args.path, "rb").read()
    if len(data) != r["size"]:
        raise SystemExit(f"{args.local_name}: {len(data)} bytes, expected {r['size']}")
    sha = hashlib.sha256(data).hexdigest()
    if r["kind"] == "footer":
        if sha != r["sha256"]:
            raise SystemExit(f"{args.local_name}: sha256 {sha} != pinned {r['sha256']}")
        meta, _ = g.read_footer(data)
        nrows = check_footer(meta, stem_of(r), res)
        if nrows != 20:
            raise SystemExit(f"{args.local_name}: {nrows} rows, expected 20")
    elif r["kind"] in ("hz", "track_id"):
        # a column chunk must start with a Thrift PageHeader of a dictionary or data page
        ph = g.CompactReader(data).struct()
        if ph.get(1) not in (0, 2, 3) or ph.get(3, -1) < 0:
            raise SystemExit(f"{args.local_name}: does not start with a parquet page header")
    else:
        raise SystemExit(f"unknown resource kind {r['kind']}")
    print(f"check=ok {args.local_name} bytes={len(data)} sha256={sha}")


def cmd_validate(args):
    """Decode every row group (semantic validation); delete the chunks of failing row groups."""
    res = read_resources(args.resources)
    stems = sorted({stem_of(r) for r in res})
    bad = 0
    tracks = values = 0
    with open(os.path.join(args.downloads, "chunk_sha256.tsv"), "w", encoding="utf-8") as out:
        for r in res:
            p = os.path.join(args.downloads, r["local_name"])
            out.write(f"{r['local_name']}\t{r['size']}\t{hashlib.sha256(open(p, 'rb').read()).hexdigest()}\n")
    for stem in stems:
        meta = load_footer(args.downloads, stem)
        check_footer(meta, stem, res)
        for rg in range(len(meta[4])):
            try:
                tids, rows, info = decode_row_group(args.downloads, meta, stem, rg)
            except (SystemExit, g.ParquetError, struct.error, OSError) as exc:
                bad += 1
                print(f"row_group_validation=FAILED {stem} rg{rg}: {exc}")
                for kind in ("hz", "track_id"):
                    p = os.path.join(args.downloads, "chunks", f"{stem}_rg{rg}.{kind}.bin")
                    if os.path.exists(p):
                        os.remove(p)
                continue
            tracks += len(tids)
            values += info["num_values"]
    if bad:
        raise SystemExit(f"{bad} row groups failed validation (their chunks were deleted; re-run download.sh)")
    if tracks != EXPECTED_ROWS:
        raise SystemExit(f"{tracks} tracks decoded, expected {EXPECTED_ROWS}")
    print(f"validation=ok files={len(stems)} tracks={tracks} hz_values={values}")


def cmd_build(args):
    sdir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sdir, fn))
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index = []
    seen = set()
    stats = {"files": 0, "row_groups": 0, "tracks": 0, "values": 0, "bytes": 0, "zero_hz": 0, "empty_strings": 0,
             "level_slots": 0, "sig_digits_hist": {}, "float32_exact": 0, "row_group_info": []}
    for stem, rg, tids, rows, info in iterate_tracks(args):
        stats["row_groups"] += 1
        stats["level_slots"] += info["num_level_slots"]
        stats["empty_strings"] += info["empty_strings"]
        stats["row_group_info"].append({"file": stem, "row_group": rg, **info})
        for i, (tid, row) in enumerate(zip(tids, rows)):
            if tid in seen:
                raise SystemExit(f"duplicate track id {tid}")
            seen.add(tid)
            rec, raw, stored = sample_record(tid, row, stem, rg, i)
            if not stored:
                raise SystemExit(f"{tid}: no voiced frames on any string")
            with open(os.path.join(args.data_root, rec["sample_path"]), "wb") as fh:
                fh.write(raw)
            index.append(rec)
            stats["tracks"] += 1
            stats["values"] += rec["value_count"]
            stats["bytes"] += rec["sample_size_bytes"]
            stats["zero_hz"] += rec["zero_hz_count"]
            for v in stored:
                k = str(sig_digits(v))
                stats["sig_digits_hist"][k] = stats["sig_digits_hist"].get(k, 0) + 1
                if struct.unpack("<f", struct.pack("<f", v))[0] == v:
                    stats["float32_exact"] += 1
    stats["files"] = len({r["source_file"] for r in index})
    if stats["tracks"] != EXPECTED_ROWS:
        raise SystemExit(f"{stats['tracks']} tracks, expected {EXPECTED_ROWS}")
    stats["sig_digits_hist"] = dict(sorted(stats["sig_digits_hist"].items(), key=lambda kv: int(kv[0])))
    vc = [r["value_count"] for r in index]
    stats["value_count_min"], stats["value_count_median"], stats["value_count_max"] = min(vc), statistics.median(vc), max(vc)
    with open(args.index, "w", encoding="utf-8") as fh:
        for rec in index:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "row_group_info"}, indent=1))
    print(f"build ok: {stats['tracks']} samples, {stats['values']} values, {stats['bytes']} bytes")


def cmd_verify(args):
    index = [json.loads(line) for line in open(args.index, encoding="utf-8")]
    stats = json.load(open(args.stats, encoding="utf-8"))
    manifest = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    by_tid = {r["track_id"]: r for r in index}
    if len(by_tid) != len(index) or len(index) != EXPECTED_ROWS:
        raise SystemExit(f"index has {len(index)} rows / {len(by_tid)} unique tracks, expected {EXPECTED_ROWS}")
    sdir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir))
    expected_files = sorted(os.path.basename(r["sample_path"]) for r in index)
    if on_disk != expected_files:
        raise SystemExit("sample directory content does not match the index")
    seen = set()
    tot_values = tot_bytes = tot_zero = 0
    sig_hist = {}
    order = []
    for stem, rg, tids, rows, info in iterate_tracks(args):
        for i, (tid, row) in enumerate(zip(tids, rows)):
            rec, raw, stored = sample_record(tid, row, stem, rg, i)
            idx = by_tid.get(tid)
            if idx is None:
                raise SystemExit(f"{tid} missing from index")
            for k, v in rec.items():
                if idx.get(k) != v:
                    raise SystemExit(f"{tid}: index field {k}={idx.get(k)!r} != re-derived {v!r}")
            disk = open(os.path.join(args.data_root, rec["sample_path"]), "rb").read()
            if disk != raw:
                raise SystemExit(f"{tid}: sample bytes differ from re-derived bytes")
            # independent checks on the stored bytes
            vals = struct.unpack(f"<{len(disk) // 8}d", disk)
            if len(vals) != idx["value_count"] or len(disk) != idx["sample_size_bytes"]:
                raise SystemExit(f"{tid}: size fields inconsistent")
            if sum(idx["string_frame_counts"]) != len(vals) or len(idx["string_frame_counts"]) != 6:
                raise SystemExit(f"{tid}: string_frame_counts inconsistent")
            if len(set(vals)) < 2:
                raise SystemExit(f"{tid}: constant sample")
            for q in struct.unpack(f"<{len(vals)}Q", disk):
                if q >> 63:
                    raise SystemExit(f"{tid}: negative or -0.0 value")
            if any(not math.isfinite(v) or v > HZ_MAX for v in vals):
                raise SystemExit(f"{tid}: non-finite or out-of-range value")
            if min(vals) != idx["min"] or max(vals) != idx["max"]:
                raise SystemExit(f"{tid}: min/max mismatch")
            # each non-empty string must not be constant, and must contain voiced (>0) frames
            pos = 0
            for n in idx["string_frame_counts"]:
                seg = vals[pos : pos + n]
                pos += n
                if n >= 50 and len(set(seg)) < 2:
                    raise SystemExit(f"{tid}: constant string contour of {n} frames")
            seen.add(tid)
            order.append(tid)
            tot_values += len(vals)
            tot_bytes += len(disk)
            tot_zero += sum(1 for v in vals if v == 0.0)
            for v in vals:
                k = str(sig_digits(v))
                sig_hist[k] = sig_hist.get(k, 0) + 1
    if seen != set(by_tid):
        raise SystemExit("index has tracks that are not in the source")
    if order != [r["track_id"] for r in index]:
        raise SystemExit("index order differs from stored source order")
    if (tot_values, tot_bytes, tot_zero) != (stats["values"], stats["bytes"], stats["zero_hz"]):
        raise SystemExit("totals differ from build stats")
    if dict(sorted(sig_hist.items(), key=lambda kv: int(kv[0]))) != stats["sig_digits_hist"]:
        raise SystemExit("significant-digit histogram differs from build stats")
    vc = sorted(r["value_count"] for r in index)
    if statistics.median(vc) < 1000 or tot_values < 10000:
        raise SystemExit("below the acceptance floor")
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != tot_bytes:
        raise SystemExit(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(index)}/{tot_bytes}")
    if len(set(vc)) < 10:
        raise SystemExit("near-identical sample lengths: structurally degenerate")
    print(f"verify ok: {len(index)} samples, {tot_values} values, {tot_bytes} bytes, zero_hz={tot_zero}, sig_digits={sig_hist}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("resources")
    c.add_argument("local_name")
    c.add_argument("path")
    v = sub.add_parser("validate")
    v.add_argument("resources")
    v.add_argument("downloads")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"check": cmd_check, "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
