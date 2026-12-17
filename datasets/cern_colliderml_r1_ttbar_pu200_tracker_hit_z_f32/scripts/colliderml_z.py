"""ColliderML Release 1 ttbar pu200 tracker-hit z: footer checks, build and verify.

Subcommands
  footer       parse a fetched parquet tail, check it against shards.tsv, print the
               byte ranges of the event_id and z.list.element column chunks
  check-chunk  structurally validate one fetched column chunk (page walk)
  build        decode the local chunks and write one float32 sample per event
  verify       independently re-decode and check samples, index and manifest

Pure standard library. Values are copied bit-exactly from the parquet FLOAT
bytes (little-endian IEEE-754 binary32); nothing is re-encoded.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32"
SERIES_ID = "tracker_hit_z_f32"
Z_PATH = "z.list.element"
EVENT_PATH = "event_id"
Z_LIMIT_MM = 3030.0  # ODD tracker envelope: hits observed within +-3025.5 mm
MIN_HITS_PER_EVENT = 1000
ALLOWED_PAGES = {"dictionary", "v1_dict", "v1_plain"}


class RecipeError(RuntimeError):
    pass


def load_shards(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "shards.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            rows.append({
                "config": f[0], "file": f[1], "size": int(f[2]), "lfs_sha256": f[3], "xet_hash": f[4],
                "footer_sha256": f[5], "footer_len": int(f[6]), "num_rows": int(f[7]),
                "z_num_values": int(f[8]), "z_chunk_sha256": f[9] if len(f) > 9 else "",
            })
    if not rows:
        raise RecipeError("shards.tsv lists no shards")
    return rows


def shard_dir(downloads, shard):
    return os.path.join(downloads, shard["config"], shard["file"].rsplit(".", 1)[0])


def shard_tag(shard):
    return f"{shard['config']}/{shard['file']}"


def parse_tail(tail_path, shard):
    """Footer of one shard, checked against the pinned shards.tsv row."""
    tail = open(tail_path, "rb").read()
    if len(tail) < 8:
        raise RecipeError(f"{tail_path}: tail too short")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len != shard["footer_len"]:
        raise RecipeError(f"{shard_tag(shard)}: footer length {meta_len} != pinned {shard['footer_len']}")
    footer = tail[len(tail) - 8 - meta_len :]
    digest = hashlib.sha256(footer).hexdigest()
    if digest != shard["footer_sha256"]:
        raise RecipeError(f"{shard_tag(shard)}: footer sha256 {digest} != pinned {shard['footer_sha256']}")
    meta, _ = minipq.read_footer(tail, shard["size"])
    if meta[3] != shard["num_rows"]:
        raise RecipeError(f"{shard_tag(shard)}: num_rows {meta[3]} != {shard['num_rows']}")
    leaves = minipq.schema_leaves(meta)
    zl, el = leaves.get(Z_PATH), leaves.get(EVENT_PATH)
    if not zl or (zl["type"], zl["max_def"], zl["max_rep"]) != (4, 3, 1):
        raise RecipeError(f"{shard_tag(shard)}: unexpected z leaf {zl}")
    if not el or (el["type"], el["max_rep"]) != (1, 0) or el["max_def"] > 1:
        raise RecipeError(f"{shard_tag(shard)}: unexpected event_id leaf {el}")
    rgs = minipq.row_groups(meta)
    if len(rgs) != 1 or rgs[0]["num_rows"] != shard["num_rows"]:
        raise RecipeError(f"{shard_tag(shard)}: expected one row group of {shard['num_rows']} rows")
    cols = rgs[0]["columns"]
    zc, ec = cols[Z_PATH], cols[EVENT_PATH]
    if zc["type"] != 4 or zc["codec"] not in (0, 1) or zc["num_values"] != shard["z_num_values"]:
        raise RecipeError(f"{shard_tag(shard)}: z chunk {zc['type']} codec {zc['codec']} values {zc['num_values']}")
    if ec["num_values"] != shard["num_rows"]:
        raise RecipeError(f"{shard_tag(shard)}: event_id values {ec['num_values']} != rows")
    for c in (zc, ec):
        start, length = minipq.chunk_range(c)
        if start < 4 or start + length > shard["size"] - 8 - meta_len:
            raise RecipeError(f"{shard_tag(shard)}: column {c['path']} range outside the data region")
    return {"meta": meta, "leaves": leaves, "z": zc, "event_id": ec}


def load_range(path, col):
    start, length = minipq.chunk_range(col)
    data = open(path, "rb").read()
    if len(data) != length:
        raise RecipeError(f"{path}: {len(data)} bytes, column chunk needs {length}")
    return minipq.RangeFile(data, start)


def decode_shard(sdir, shard):
    """Decode one shard's event ids and per-event z values (bytes, LE float32)."""
    info = parse_tail(os.path.join(sdir, "tail.bin"), shard)
    zc, ec = info["z"], info["event_id"]
    zpath = os.path.join(sdir, "z.chunk")
    if shard["z_chunk_sha256"]:
        h = hashlib.sha256()
        with open(zpath, "rb") as fh:
            while block := fh.read(1 << 24):
                h.update(block)
        if h.hexdigest() != shard["z_chunk_sha256"]:
            raise RecipeError(f"{shard_tag(shard)}: z chunk sha256 {h.hexdigest()} != pinned")
    stats = {}
    er, ed, ev = minipq.read_fixed_column(load_range(os.path.join(sdir, "event_id.chunk"), ec),
                                          ec, info["leaves"][EVENT_PATH], stats)
    emax = info["leaves"][EVENT_PATH]["max_def"]
    if emax and set(ed) != {emax}:
        raise RecipeError(f"{shard_tag(shard)}: null event_id present")
    event_ids = list(struct.unpack(f"<{len(ev) // 4}i", ev))
    if len(event_ids) != shard["num_rows"] or len(set(event_ids)) != len(event_ids):
        raise RecipeError(f"{shard_tag(shard)}: event ids missing or duplicated")
    zstats = {}
    reps, defs, vals = minipq.read_fixed_column(load_range(zpath, zc), zc, info["leaves"][Z_PATH], zstats)
    if not set(zstats) <= ALLOWED_PAGES:
        raise RecipeError(f"{shard_tag(shard)}: unexpected page kinds {zstats} (DATA_PAGE_V2 is not expected)")
    # missing-value policy: null lists (def 0), empty lists (def 1) and null
    # elements (def 2) are fatal; every slot must be a present value (def 3)
    if defs.count(3) != len(defs):
        bad = {d: defs.count(d) for d in set(defs) if d != 3}
        raise RecipeError(f"{shard_tag(shard)}: non-present z slots {bad}; policy is fatal")
    if len(vals) != 4 * len(defs) or len(defs) != shard["z_num_values"]:
        raise RecipeError(f"{shard_tag(shard)}: z value count mismatch")
    starts = [i for i, r in enumerate(reps) if r == 0]
    if len(starts) != shard["num_rows"] or (starts and starts[0] != 0):
        raise RecipeError(f"{shard_tag(shard)}: {len(starts)} row starts for {shard['num_rows']} rows")
    starts.append(len(reps))
    events = []
    for k, eid in enumerate(event_ids):
        a, b = starts[k], starts[k + 1]
        events.append({"row_index": k, "event_id": eid, "payload": vals[4 * a : 4 * b]})
    zst = zc.get("statistics") or {}
    return {"events": events, "pages": zstats, "footer_stats": zst}


def check_values(payload, label):
    """Value-level policy shared by build and verify; returns stats of the stored f32."""
    a = array.array("f")
    a.frombytes(payload)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    if n < MIN_HITS_PER_EVENT:
        raise RecipeError(f"{label}: only {n} hits")
    lo, hi = min(a), max(a)
    if not (math.isfinite(lo) and math.isfinite(hi)) or any(v != v for v in a):
        raise RecipeError(f"{label}: non-finite z value")
    if lo < -Z_LIMIT_MM or hi > Z_LIMIT_MM:
        raise RecipeError(f"{label}: z outside +-{Z_LIMIT_MM} mm ({lo}, {hi})")
    distinct = len(set(payload[i : i + 4] for i in range(0, len(payload), 4)))
    repeats = sum(1 for i in range(1, n) if a[i] == a[i - 1])
    if lo == hi or distinct < 100:
        raise RecipeError(f"{label}: degenerate event ({distinct} distinct values)")
    if repeats > 0.9 * n:
        raise RecipeError(f"{label}: degenerate event ({repeats}/{n} adjacent repeats)")
    return {"value_count": n, "min": lo, "max": hi, "distinct": distinct, "adjacent_repeat_fraction": repeats / n}


def sample_rel(shard, eid):
    stem = shard["file"].split("-of-")[0]  # train-00000
    return f"samples/{DATASET_ID}/{SERIES_ID}/{shard['config']}_{stem}_event{eid:06d}.bin"


def f32_of(stats_bytes):
    return struct.unpack("<f", stats_bytes)[0] if isinstance(stats_bytes, bytes) and len(stats_bytes) == 4 else None


def check_footer_stats(dec, lo, hi, tag):
    st = dec["footer_stats"]
    if st.get(3, 0) != 0:
        raise RecipeError(f"{tag}: footer reports {st.get(3)} nulls")
    fmin, fmax = f32_of(st.get(6)), f32_of(st.get(5))
    if fmin is not None and (fmin != lo or fmax != hi):
        raise RecipeError(f"{tag}: decoded range ({lo}, {hi}) != footer statistics ({fmin}, {fmax})")


# ------------------------------------------------------------------ CLI ----


def cmd_footer(args):
    shard = next(s for s in load_shards(args.recipe_dir) if s["file"] == args.file and s["config"] == args.config)
    info = parse_tail(args.tail, shard)
    for name in (EVENT_PATH, Z_PATH):
        start, length = minipq.chunk_range(info["z" if name == Z_PATH else "event_id"])
        print(f"{name}\t{start}\t{length}")


def cmd_check_chunk(args):
    shard = next(s for s in load_shards(args.recipe_dir) if s["file"] == args.file and s["config"] == args.config)
    info = parse_tail(args.tail, shard)
    col = info["z"] if args.column == Z_PATH else info["event_id"]
    walk = minipq.walk_pages(load_range(args.chunk, col), col)
    if set(walk["pages"]) - {0, 2}:
        raise RecipeError(f"{shard_tag(shard)} {args.column}: page types {walk['pages']} (only dictionary + v1 expected)")
    print(f"chunk_validation=ok {shard_tag(shard)} {args.column} pages={walk['pages']} values={walk['values']}")


def cmd_build(args):
    shards = load_shards(args.recipe_dir)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    rows, report = [], {"shards": []}
    for shard in shards:
        tag = shard_tag(shard)
        dec = decode_shard(shard_dir(args.downloads, shard), shard)
        glo, ghi, total = math.inf, -math.inf, 0
        for ev in dec["events"]:
            st = check_values(ev["payload"], f"{tag} event {ev['event_id']}")
            rel = sample_rel(shard, ev["event_id"])
            with open(os.path.join(args.data_root, rel), "wb") as fh:
                fh.write(ev["payload"])
            glo, ghi, total = min(glo, st["min"]), max(ghi, st["max"]), total + st["value_count"]
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(ev["payload"]), "value_count": st["value_count"],
                "source_shard": tag, "row_index": ev["row_index"], "event_id": ev["event_id"],
                "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                "adjacent_repeat_fraction": round(st["adjacent_repeat_fraction"], 6),
                "sha256": hashlib.sha256(ev["payload"]).hexdigest(),
            })
        check_footer_stats(dec, glo, ghi, tag)
        report["shards"].append({"shard": tag, "events": len(dec["events"]), "values": total,
                                 "min": glo, "max": ghi, "pages": dec["pages"]})
        print(f"shard {tag}: events={len(dec['events'])} values={total} range=[{glo}, {ghi}] pages={dec['pages']}")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    counts = sorted(r["value_count"] for r in rows)
    report.update({"samples": len(rows), "values": sum(counts), "bytes": 4 * sum(counts),
                   "median_values": counts[len(counts) // 2], "min_values": counts[0], "max_values": counts[-1]})
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    print(f"build summary: samples={report['samples']} values={report['values']} bytes={report['bytes']} "
          f"median_values={report['median_values']} min_values={report['min_values']} max_values={report['max_values']}")


def cmd_verify(args):
    shards = load_shards(args.recipe_dir)
    index = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise RecipeError("duplicate sample_path in index")
    expected_paths, total_values, total_bytes = set(), 0, 0
    for shard in shards:
        tag = shard_tag(shard)
        dec = decode_shard(shard_dir(args.downloads, shard), shard)
        glo, ghi = math.inf, -math.inf
        for ev in dec["events"]:
            rel = sample_rel(shard, ev["event_id"])
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise RecipeError(f"{rel}: missing from index")
            data = open(os.path.join(args.data_root, rel), "rb").read()
            if data != ev["payload"]:
                raise RecipeError(f"{rel}: sample bytes differ from the re-decoded parquet values")
            st = check_values(data, rel)
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                    "sample_size_bytes": len(data), "value_count": st["value_count"], "source_shard": tag,
                    "row_index": ev["row_index"], "event_id": ev["event_id"], "min": st["min"], "max": st["max"],
                    "distinct_values": st["distinct"], "sha256": hashlib.sha256(data).hexdigest()}
            for k, v in want.items():
                if row.get(k) != v:
                    raise RecipeError(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
            glo, ghi = min(glo, st["min"]), max(ghi, st["max"])
            total_values += st["value_count"]
            total_bytes += len(data)
        check_footer_stats(dec, glo, ghi, tag)
        print(f"verified shard {tag}: events={len(dec['events'])} range=[{glo}, {ghi}]")
    if set(by_path) != expected_paths:
        raise RecipeError(f"index rows without a source event: {sorted(set(by_path) - expected_paths)[:5]}")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(out_dir)}
    if on_disk != expected_paths:
        raise RecipeError(f"unexpected files in {out_dir}: {sorted(on_disk ^ expected_paths)[:5]}")
    if total_values != sum(s["z_num_values"] for s in shards):
        raise RecipeError("total value count differs from the pinned footer num_values")
    counts = sorted(r["value_count"] for r in index)
    if counts[len(counts) // 2] < MIN_HITS_PER_EVENT or total_values < 10000:
        raise RecipeError("acceptance floor not met")
    man = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise RecipeError("manifest must declare exactly one primary tracker_hit_z_f32 series")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_bytes:
        raise RecipeError(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                          f"{series[0]['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    print(f"verify summary: samples={len(index)} values={total_values} bytes={total_bytes} "
          f"median_values={counts[len(counts) // 2]} min_values={counts[0]} max_values={counts[-1]}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--tail", required=True)
    p = sub.add_parser("check-chunk")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--tail", required=True)
    p.add_argument("--column", required=True, choices=[Z_PATH, EVENT_PATH])
    p.add_argument("--chunk", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--recipe-dir", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"footer": cmd_footer, "check-chunk": cmd_check_chunk, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, minipq.ParquetError, minipq.SnappyError, minipq.ThriftError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
