#!/usr/bin/env python3
"""Plan, validate, build and verify per-partition USDC ERC-20 transfer amounts (uint64).

Source: ethPandaOps Xatu public parquet exports (CC BY 4.0), mainnet, 1000-block chunks of
  default.canonical_execution_erc20_transfers   (one row per ERC-20 Transfer log; only the
                                                 updated_date_time, block_number, log_index, erc20
                                                 and value column chunks are fetched)

Kept rows: erc20 == the Circle USDC proxy 0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48 (exact
lowercase 0x-prefixed string, as stored by Xatu). value is a ClickHouse UInt256 stored as
FIXED_LEN_BYTE_ARRAY(32), little-endian; it is narrowed to uint64 and any non-zero byte in the
high 24 bytes is fatal. The table is a ReplacingMergeTree (the schema says to query it with
FINAL), so rows are de-duplicated on (block_number, log_index), keeping the row with the
largest updated_date_time; duplicates are counted and logged.

Subcommands (pure stdlib, no network; curl in download.sh does every transfer)
  footer-len TAIL8              print the FileMetaData length from the last 8 bytes
  plan FOOTER SIZE CHUNK        validate a footer and print `column<TAB>start<TAB>length`
  footer-info FOOTER SIZE CHUNK discover.sh helper: `num_rows<TAB>block_min<TAB>block_max<TAB>chunk_bytes`
  check PART_DIR CHUNK          download-time semantic validation of one fetched partition
  build / verify                see README.md

Python >= 3.14 (compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import statistics
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_execution_erc20_usdc_transfer_value_u64"
SERIES_ID = "usdc_transfer_value_u64"
CHUNK = 1000
USDC = b"0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"  # Circle USDC FiatTokenProxy (deployed block 6,082,465)
FIRST_CHUNK = 11_000_000
LAST_CHUNK = 26_400_000  # pre-Glamsterdam (no EIP-7708 rows on mainnet in this range)
MIN_USDC_VALUES = 1000  # partitions with fewer USDC transfers are dropped (recorded, never padded)
MIN_BLOCKS_PRESENT = 900  # of 1000 blocks, at least this many must carry >= 1 ERC-20 transfer row
U64 = 1 << 64
COLUMNS = ("updated_date_time", "block_number", "log_index", "erc20", "value")
# Two export generations exist upstream (both REQUIRED columns):
#   ClickHouse v24.2 (chunks before ~22,200,000): updated_date_time INT32 + INTEGER(32, unsigned)
#     = DateTime seconds; erc20 BYTE_ARRAY without logical type.
#   ClickHouse v25.3 (re-exports from ~22,200,000): updated_date_time INT64 + TIMESTAMP(MILLIS, UTC);
#     erc20 BYTE_ARRAY + STRING logical type.
# block_number / log_index are INT64 + INTEGER(64, unsigned) and value is FLBA(32) in both.


def die(msg: str):
    raise SystemExit(f"ERROR: {msg}")


def read_partitions(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "partitions.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 4:
            die(f"partitions.tsv: bad line {line!r}")
        c = int(f[0])
        if c % CHUNK or not (FIRST_CHUNK <= c <= LAST_CHUNK):
            die(f"partitions.tsv: chunk {c} not a 1000-block boundary in [{FIRST_CHUNK}, {LAST_CHUNK}]")
        out.append({"chunk": c, "size": int(f[1]), "etag": f[2], "last_modified": f[3]})
    chunks = [p["chunk"] for p in out]
    if chunks != sorted(set(chunks)):
        die("partitions.tsv: chunks must be strictly increasing")
    return out


# ------------------------------------------------------------------ footer --


def _stat_int(b):
    return None if b is None else struct.unpack("<q", b)[0]


def check_schema(sch, chunk: int) -> int:
    """Validate the 5 needed columns; return the updated_date_time scale to milliseconds."""
    for name in COLUMNS:
        el = sch.get(name)
        if el is None:
            die(f"chunk {chunk}: schema lacks {name}")
        if el.get(3, 0) != 0:
            die(f"chunk {chunk}: {name} is not a REQUIRED column")

    def logical(name):
        return sch[name].get(10, {})

    for name in ("block_number", "log_index"):
        it = logical(name).get(10)
        if sch[name].get(1) != pq.INT64 or it is None or it.get(1) != 64 or it.get(2) is not False:
            die(f"chunk {chunk}: {name} is not an unsigned 64-bit INT64 column")
    if sch["value"].get(1) != pq.FLBA or sch["value"].get(2) != 32:
        die(f"chunk {chunk}: value is not FIXED_LEN_BYTE_ARRAY(32) (UInt256)")
    if sch["erc20"].get(1) != pq.BYTE_ARRAY or set(logical("erc20")) - {1}:
        die(f"chunk {chunk}: erc20 is not a BYTE_ARRAY / STRING column")
    upd = sch["updated_date_time"]
    lt = logical("updated_date_time")
    if upd.get(1) == pq.INT32 and lt.get(10, {}).get(1) == 32 and lt[10].get(2) is False:
        return 1000  # DateTime seconds
    if upd.get(1) == pq.INT64 and 8 in lt and 1 in lt[8].get(2, {}):
        return 1  # TIMESTAMP(MILLIS)
    die(f"chunk {chunk}: updated_date_time has an unexpected type {upd.get(1)} / {lt}")


def footer_plan(footer: bytes, size: int, chunk: int):
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    upd_scale = check_schema(sch, chunk)
    rgs = pq.row_groups(meta)
    if not rgs:
        die(f"chunk {chunk}: no row groups")
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        die(f"chunk {chunk}: row-group row counts do not add up")
    plan = []
    meta_start = size - len(footer)
    lo_all, hi_all = None, None
    for k, rg in enumerate(rgs):
        for name in COLUMNS:
            col = rg["columns"].get(name)
            if col is None:
                die(f"chunk {chunk}: row group {k} lacks {name}")
            if col["codec"] not in (0, 6):
                die(f"chunk {chunk}: {name} codec {col['codec']} not ZSTD/UNCOMPRESSED")
            if col["num_values"] != rg["num_rows"]:
                die(f"chunk {chunk}: {name} num_values != num_rows")
            if not (4 <= col["start"] and col["start"] + col["compressed"] <= meta_start):
                die(f"chunk {chunk}: {name} column chunk outside the data area")
            plan.append((k, name, col["start"], col["compressed"]))
        lo = _stat_int(rg["columns"]["block_number"]["stat_min"])
        hi = _stat_int(rg["columns"]["block_number"]["stat_max"])
        if lo is None or hi is None:
            die(f"chunk {chunk}: row group {k} lacks block_number statistics")
        if lo < chunk or hi > chunk + CHUNK - 1:
            die(f"chunk {chunk}: row group {k} block_number {lo}..{hi} outside the chunk")
        lo_all = lo if lo_all is None else min(lo_all, lo)
        hi_all = hi if hi_all is None else max(hi_all, hi)
    return meta, sch, rgs, plan, lo_all, hi_all, upd_scale


def cmd_footer_len(a) -> int:
    print(pq.footer_length(Path(a.tail8).read_bytes()))
    return 0


def cmd_footer_info(a) -> int:
    meta, _, _, plan, lo, hi, _ = footer_plan(Path(a.footer).read_bytes(), a.size, a.chunk)
    print(f"{meta[3]}\t{lo}\t{hi}\t{sum(x[3] for x in plan)}")
    return 0


def cmd_plan(a) -> int:
    _, _, _, plan, lo, hi, _ = footer_plan(Path(a.footer).read_bytes(), a.size, a.chunk)
    if lo != a.chunk or hi != a.chunk + CHUNK - 1:
        die(f"chunk {a.chunk}: footer block_number statistics {lo}..{hi} do not span the whole chunk")
    for k, name, start, length in plan:
        print(f"{k}\t{name}\t{start}\t{length}")
    return 0


# ------------------------------------------------------------ partition load --


def load_partition(part_dir: Path, chunk: int):
    """Decode the fetched column chunks: returns (dict col -> list in file row order, pages, n_rg)."""
    footer = (part_dir / "footer.bin").read_bytes()
    size = int((part_dir / "size.txt").read_text().strip())
    _, sch, rgs, _, lo, hi, upd_scale = footer_plan(footer, size, chunk)
    if lo != chunk or hi != chunk + CHUNK - 1:
        die(f"chunk {chunk}: footer block_number statistics {lo}..{hi} do not span the whole chunk")
    cols = {n: [] for n in COLUMNS}
    pages: dict = {}
    for k, rg in enumerate(rgs):
        for name in COLUMNS:
            col = rg["columns"][name]
            vals = pq.read_chunk((part_dir / f"rg{k}.{name}.bin").read_bytes(), col, sch[name], pages)
            if name in ("block_number", "log_index"):
                smin, smax = _stat_int(col["stat_min"]), _stat_int(col["stat_max"])
                if vals and smin is not None and (min(vals) != smin or max(vals) != smax):
                    die(f"chunk {chunk}: rg {k} {name} decoded min/max {min(vals)}/{max(vals)} != footer {smin}/{smax}")
            if name == "updated_date_time":  # -> unsigned milliseconds since the epoch
                vals = [(v & 0xFFFFFFFF) * 1000 for v in vals] if upd_scale == 1000 else vals
            cols[name].extend(vals)
    return cols, pages, len(rgs)


def u256_to_u64(b: bytes) -> int:
    """ClickHouse UInt256 as FIXED_LEN_BYTE_ARRAY(32) little-endian -> int < 2^64 (else ValueError)."""
    if len(b) != 32:
        raise ValueError(f"UInt256 value of {len(b)} bytes")
    if any(b[8:]):
        raise ValueError(f"UInt256 {b.hex()} has non-zero high 24 bytes (>= 2^64)")
    return int.from_bytes(b[:8], "little")


def select_usdc(cols, chunk: int):
    """Build path. De-duplicate all rows on (block_number, log_index) keeping the largest
    updated_date_time, keep erc20 == USDC, narrow values, sort by (block_number, log_index).

    Returns (rows [(block, log_index, value)], stats)."""
    bn, li, upd, erc, val = (cols[k] for k in ("block_number", "log_index", "updated_date_time", "erc20", "value"))
    n = len(bn)
    for e in set(erc):
        if e != USDC and e.lower() == USDC:
            die(f"chunk {chunk}: erc20 {e!r} matches USDC only case-insensitively")
    groups = collections.defaultdict(list)
    for i in range(n):
        if not (chunk <= bn[i] < chunk + CHUNK):
            die(f"chunk {chunk}: row of block {bn[i]} outside the chunk")
        groups[(bn[i], li[i])].append(i)
    dup_keys = dup_rows = dup_usdc_rows = dup_conflicts = 0
    keep = []
    for key, idx in groups.items():
        if len(idx) == 1:
            keep.append(idx[0])
            continue
        dup_keys += 1
        dup_rows += len(idx) - 1
        top = max(upd[i] for i in idx)
        latest = [i for i in idx if upd[i] == top]
        if len({(erc[i], val[i]) for i in latest}) != 1:
            die(f"chunk {chunk}: duplicate key {key} has conflicting rows at the same updated_date_time")
        if len({(erc[i], val[i]) for i in idx}) != 1:
            dup_conflicts += 1
        winner = latest[0]
        dup_usdc_rows += sum(1 for i in idx if i != winner and erc[i] == USDC)
        keep.append(winner)
    rows = []
    for i in keep:
        if erc[i] == USDC:
            try:
                rows.append((bn[i], li[i], u256_to_u64(val[i])))
            except ValueError as exc:
                die(f"chunk {chunk}: block {bn[i]} log {li[i]}: {exc}")
    rows.sort()
    blocks_present = len({b for b, _ in groups})
    if blocks_present < MIN_BLOCKS_PRESENT:
        die(f"chunk {chunk}: only {blocks_present} of 1000 blocks carry ERC-20 rows (incomplete export?)")
    vals = [v for _, _, v in rows]
    stats = {
        "chunk": chunk, "rows_all_tokens": n, "blocks_with_erc20_rows": blocks_present,
        "blocks_with_usdc_rows": len({b for b, _, _ in rows}),
        "duplicate_keys": dup_keys, "duplicate_rows_dropped": dup_rows,
        "duplicate_usdc_rows_dropped": dup_usdc_rows, "duplicate_keys_with_differing_content": dup_conflicts,
        "usdc_values": len(vals),
    }
    if vals:
        c = collections.Counter(vals)
        stats.update({
            "min": min(vals), "max": max(vals), "distinct": len(c), "zero_count": c[0],
            "top_value": c.most_common(1)[0][0], "top_value_count": c.most_common(1)[0][1],
            "count_ge_2_32": sum(1 for v in vals if v >= 1 << 32),
            "whole_dollar_count": sum(1 for v in vals if v % 1_000_000 == 0),
        })
    return rows, stats


def cmd_check(a) -> int:
    part_dir = Path(a.part_dir)
    cols, pages, nrg = load_partition(part_dir, a.chunk)
    _, st = select_usdc(cols, a.chunk)
    flag = "" if st["usdc_values"] >= MIN_USDC_VALUES else f" WARNING_below_{MIN_USDC_VALUES}_will_be_dropped"
    print(f"check ok chunk={a.chunk} row_groups={nrg} rows={st['rows_all_tokens']} "
          f"blocks={st['blocks_with_erc20_rows']} usdc={st['usdc_values']} dup_keys={st['duplicate_keys']} "
          f"dup_rows_dropped={st['duplicate_rows_dropped']} dup_usdc_dropped={st['duplicate_usdc_rows_dropped']} "
          f"max={st.get('max')} max_bits={st.get('max', 0).bit_length()} pages={pages}{flag}")
    return 0


# ------------------------------------------------------------------- build --


def sample_rel(chunk: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/blocks_{chunk}.bin"


def cmd_build(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path = Path(a.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(a.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out, part_stats, dropped = [], [], []
    tot = collections.Counter()
    for p in read_partitions(recipe):
        c = p["chunk"]
        cols, pages, nrg = load_partition(dl / str(c), c)
        rows, st = select_usdc(cols, c)
        st["row_groups"] = nrg
        st["pages"] = pages
        for k in ("rows_all_tokens", "duplicate_keys", "duplicate_rows_dropped", "duplicate_usdc_rows_dropped",
                  "duplicate_keys_with_differing_content"):
            tot[k] += st[k]
        if st["duplicate_rows_dropped"]:
            print(f"chunk={c} dedup: {st['duplicate_keys']} duplicate (block_number, log_index) keys, "
                  f"{st['duplicate_rows_dropped']} rows dropped ({st['duplicate_usdc_rows_dropped']} USDC)", flush=True)
        if st["usdc_values"] < MIN_USDC_VALUES:
            dropped.append({"chunk": c, "usdc_values": st["usdc_values"]})
            print(f"chunk={c} DROPPED: {st['usdc_values']} USDC transfers < {MIN_USDC_VALUES}", flush=True)
            part_stats.append(st)
            continue
        vals = [v for _, _, v in rows]
        blob = struct.pack(f"<{len(vals)}Q", *vals)
        rel = sample_rel(c)
        (data_root / rel).write_bytes(blob)
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(vals),
            "first_block": c, "last_block": c + CHUNK - 1, "min": st["min"], "max": st["max"],
            "zero_count": st["zero_count"], "duplicate_usdc_rows_dropped": st["duplicate_usdc_rows_dropped"],
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
        part_stats.append(st)
        for k in ("usdc_values", "zero_count", "count_ge_2_32", "whole_dollar_count"):
            tot[k] += st[k]
        print(f"chunk={c} usdc={st['usdc_values']} distinct={st['distinct']} max={st['max']} "
              f"bits={st['max'].bit_length()} ge2^32={st['count_ge_2_32'] / st['usdc_values']:.3f}", flush=True)
    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "partitions": part_stats, "dropped_partitions": dropped,
               "totals": dict(tot), "sample_count": len(rows_out), "total_size_bytes": total_bytes}
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    n = tot["usdc_values"]
    print(f"build_summary samples={len(rows_out)} dropped={len(dropped)} values={n} bytes={total_bytes} "
          f"share_ge_2^32={tot['count_ge_2_32'] / max(n, 1):.4f} whole_dollar_share={tot['whole_dollar_count'] / max(n, 1):.4f} "
          f"zeros={tot['zero_count']} duplicate_keys={tot['duplicate_keys']} "
          f"duplicate_rows_dropped={tot['duplicate_rows_dropped']} duplicate_usdc_rows_dropped={tot['duplicate_usdc_rows_dropped']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def derive_verify(cols, chunk: int):
    """Independent path: one pass into a dict keyed by (block, log_index) that replaces an entry
    only when a strictly newer updated_date_time arrives; then walk blocks chunk..chunk+999 and, in
    each, the log indices in ascending order. Values decoded with a full 256-bit int conversion."""
    best = {}
    dup_rows = 0
    for b, li, u, e, v in zip(cols["block_number"], cols["log_index"], cols["updated_date_time"],
                              cols["erc20"], cols["value"]):
        k = (b, li)
        cur = best.get(k)
        if cur is None:
            best[k] = (u, e, v)
            continue
        dup_rows += 1
        if u > cur[0]:
            best[k] = (u, e, v)
        elif u == cur[0] and (e, v) != cur[1:]:
            die(f"verify chunk {chunk}: conflicting duplicates for {k}")
    per_block = collections.defaultdict(dict)
    for (b, li), (_, e, v) in best.items():
        if e == USDC:
            n = int.from_bytes(v, "little")
            if len(v) != 32 or n >= U64:
                die(f"verify chunk {chunk}: block {b} log {li} value does not fit uint64")
            per_block[b][li] = n
    if not set(per_block) <= set(range(chunk, chunk + CHUNK)):
        die(f"verify chunk {chunk}: USDC rows outside the chunk")
    out = []
    for b in range(chunk, chunk + CHUNK):
        logs = per_block.get(b, {})
        out.extend(logs[i] for i in sorted(logs))
    return out, dup_rows


def cmd_verify(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    rows = [json.loads(line) for line in Path(a.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        die(f"sample files and index differ: {len(on_disk ^ set(by_path))} paths")
    parts = read_partitions(recipe)
    counter = collections.Counter()
    sizes = []
    expected_paths = set()
    dropped = []
    dup_total = 0
    for p in parts:
        c = p["chunk"]
        rel = sample_rel(c)
        cols, _, _ = load_partition(dl / str(c), c)
        vals, dup_rows = derive_verify(cols, c)
        dup_total += dup_rows
        if len(vals) < MIN_USDC_VALUES:
            dropped.append(c)
            if rel in by_path:
                die(f"{rel}: partition has {len(vals)} USDC values (< {MIN_USDC_VALUES}) but was emitted")
            continue
        expected_paths.add(rel)
        if rel not in by_path:
            die(f"{rel}: missing from the index")
        blob = (data_root / rel).read_bytes()
        if blob != struct.pack(f"<{len(vals)}Q", *vals):
            die(f"{rel}: bytes differ from the independent re-derivation")
        if struct.unpack(f"<{len(vals)}Q", blob) != tuple(vals):
            die(f"{rel}: round trip failed")
        r = by_path[rel]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(blob),
                "value_count": len(vals), "first_block": c, "last_block": c + CHUNK - 1,
                "min": min(vals), "max": max(vals), "zero_count": vals.count(0),
                "sha256": hashlib.sha256(blob).hexdigest()}
        for key, v in want.items():
            if r.get(key) != v:
                die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
        c_local = collections.Counter(vals)
        if len(c_local) < 200:
            die(f"{rel}: degenerate sample ({len(c_local)} distinct values)")
        if c_local.most_common(1)[0][1] >= 0.8 * len(vals):
            die(f"{rel}: one value fills >= 80% of the sample")
        counter.update(vals)
        sizes.append(len(vals))
    if expected_paths != set(by_path):
        die("index does not hold exactly one sample per kept partition")
    total_vals = sum(sizes)
    total_bytes = 8 * total_vals
    top_val, top_n = counter.most_common(1)[0]
    if top_n >= 0.8 * total_vals:
        die(f"degenerate series: value {top_val} fills {top_n}/{total_vals}")
    if len(counter) < 10_000:
        die(f"degenerate series: only {len(counter)} distinct values")
    med = statistics.median(sizes)
    if total_vals < 10_000 or med < 1000:
        die(f"below floor: {total_vals} values, median {med}")
    if total_bytes > 1_000_000_000:
        die(f"primary output {total_bytes} B exceeds the 1 GB cap")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
            f"realized {len(rows)} / {total_bytes}")
    st = json.loads(Path(a.stats).read_text())
    if (st["sample_count"] != len(rows) or st["totals"]["usdc_values"] != total_vals
            or sorted(d["chunk"] for d in st["dropped_partitions"]) != dropped
            or st["totals"]["duplicate_rows_dropped"] != dup_total):
        die("ingest_stats.json differs from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} dropped_partitions={dropped} values={total_vals} "
          f"bytes={total_bytes} median_values={med} min_values={min(sizes)} distinct_values={len(counter)} "
          f"top_value={top_val} top_value_share={top_n / total_vals:.4f} max={max(counter)} "
          f"max_bits={max(counter).bit_length()} share_ge_2^32={sum(v for k, v in counter.items() if k >= 1 << 32) / total_vals:.4f} "
          f"duplicate_rows_dropped={dup_total}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    for name, fn in (("plan", cmd_plan), ("footer-info", cmd_footer_info)):
        p = sub.add_parser(name)
        p.add_argument("footer")
        p.add_argument("size", type=int)
        p.add_argument("chunk", type=int)
        p.set_defaults(fn=fn)
    p = sub.add_parser("check")
    p.add_argument("part_dir")
    p.add_argument("chunk", type=int)
    p.set_defaults(fn=cmd_check)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        for opt in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
        p.set_defaults(fn=fn)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
