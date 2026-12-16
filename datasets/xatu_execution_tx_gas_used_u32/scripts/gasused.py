#!/usr/bin/env python3
"""Plan, validate, build and verify per-partition Ethereum transaction gas_used samples (uint32).

Source: ethPandaOps Xatu public parquet exports (CC BY 4.0), mainnet, 1000-block chunks of
  default.canonical_execution_transaction  (one row per transaction; we read only the
                                            block_number, transaction_index and gas_used chunks)
  default.canonical_execution_block        (one row per block; fetched whole, ~60 KB, used to
                                            check completeness: block.gas_used == sum of the
                                            receipts' gas_used of its transactions)

Subcommands (pure stdlib, no network; curl in download.sh does every transfer)
  footer-len TAIL8              print the FileMetaData length from the last 8 bytes
  plan FOOTER SIZE CHUNK        validate a transaction-file footer and print
                                `row_group<TAB>column<TAB>start<TAB>length` for the 3 column chunks
                                of every row group
  check PART_DIR CHUNK          download-time semantic validation of one fetched partition
  build / verify                see README.md

Python >= 3.14 (compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import datetime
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

DATASET_ID = "xatu_execution_tx_gas_used_u32"
SERIES_ID = "tx_gas_used_u32"
CHUNK = 1000
MERGE_BLOCK = 15_537_394  # first proof-of-stake block (The Merge, 2022-09-15)
FIRST_CHUNK = 15_538_000  # first 1000-block chunk lying entirely after the Merge
INTRINSIC_GAS = 21_000  # minimum gas any transaction is charged (G_transaction)
U32 = 1 << 32
TX_COLUMNS = ("block_number", "transaction_index", "gas_used")  # all UInt64 -> INT64 REQUIRED
BLOCK_COLUMNS = {"block_number": 0, "block_date_time": 0, "gas_used": 1}  # name -> allowed repetition (0 REQ, 1 OPT)
TS_LO = int(datetime.datetime(2022, 9, 15, tzinfo=datetime.UTC).timestamp() * 1000)
TS_HI = int(datetime.datetime(2027, 1, 1, tzinfo=datetime.UTC).timestamp() * 1000)


def die(msg: str):
    raise SystemExit(f"ERROR: {msg}")


def read_partitions(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "partitions.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 6:
            die(f"partitions.tsv: bad line {line!r}")
        c = int(f[0])
        if c % CHUNK or c < FIRST_CHUNK:
            die(f"partitions.tsv: chunk {c} not a post-Merge 1000-block boundary")
        out.append({"chunk": c, "tx_size": int(f[1]), "tx_etag": f[2], "blk_size": int(f[3]),
                    "blk_etag": f[4], "last_modified": f[5]})
    chunks = [p["chunk"] for p in out]
    if chunks != sorted(set(chunks)):
        die("partitions.tsv: chunks must be strictly increasing")
    return out


# ------------------------------------------------------------------ footer --


def tx_plan(footer: bytes, size: int, chunk: int):
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    for name in TX_COLUMNS:
        el = sch.get(name)
        if el is None:
            die(f"chunk {chunk}: transaction schema lacks {name}")
        if el.get(1) != pq.INT64 or el.get(3, 0) != 0:
            die(f"chunk {chunk}: {name} is not a REQUIRED INT64 column")
        logical = el.get(10, {}).get(10)
        if logical is not None and (logical.get(1) != 64 or logical.get(2) is not False):
            die(f"chunk {chunk}: {name} is not an unsigned 64-bit integer")
    rgs = pq.row_groups(meta)
    if not rgs:
        die(f"chunk {chunk}: no row groups")
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        die(f"chunk {chunk}: row-group row counts do not add up")
    plan = []
    meta_start = size - len(footer)
    for k, rg in enumerate(rgs):
        for name in TX_COLUMNS:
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
        lo = rg["columns"]["block_number"]["stat_min"]
        hi = rg["columns"]["block_number"]["stat_max"]
        if lo is not None and hi is not None:
            lo, hi = struct.unpack("<q", lo)[0], struct.unpack("<q", hi)[0]
            if lo < chunk or hi > chunk + CHUNK - 1:
                die(f"chunk {chunk}: row group {k} block_number stats {lo}..{hi} outside the chunk")
    return meta, sch, rgs, plan


def cmd_footer_len(a) -> int:
    print(pq.footer_length(Path(a.tail8).read_bytes()))
    return 0


def cmd_footer_info(a) -> int:
    """discover.sh helper: print `num_rows<TAB>block_min<TAB>block_max` (footer statistics)."""
    meta, _, rgs, _ = tx_plan(Path(a.footer).read_bytes(), a.size, a.chunk)
    lo = min(_stat_int(rg["columns"]["block_number"]["stat_min"]) for rg in rgs)
    hi = max(_stat_int(rg["columns"]["block_number"]["stat_max"]) for rg in rgs)
    print(f"{meta[3]}\t{lo}\t{hi}")
    return 0


def cmd_plan(a) -> int:
    _, _, _, plan = tx_plan(Path(a.footer).read_bytes(), a.size, a.chunk)
    for k, name, start, length in plan:
        print(f"{k}\t{name}\t{start}\t{length}")
    return 0


# ------------------------------------------------------------ partition load --


def _stat_int(b):
    return None if b is None else struct.unpack("<q", b)[0]


def load_tx(part_dir: Path, chunk: int):
    """Decode the fetched transaction column chunks: returns dict col -> list (file row order)."""
    footer = (part_dir / "tx_footer.bin").read_bytes()
    size = int((part_dir / "tx_size.txt").read_text().strip())
    _, sch, rgs, _ = tx_plan(footer, size, chunk)
    cols = {n: [] for n in TX_COLUMNS}
    pages = {}
    for k, rg in enumerate(rgs):
        for name in TX_COLUMNS:
            col = rg["columns"][name]
            vals = pq.read_chunk((part_dir / f"rg{k}.{name}.bin").read_bytes(), col, sch[name], pages)
            smin, smax = _stat_int(col["stat_min"]), _stat_int(col["stat_max"])
            if vals and smin is not None and (min(vals) != smin or max(vals) != smax):
                die(f"chunk {chunk}: rg {k} {name} decoded min/max {min(vals)}/{max(vals)} != footer {smin}/{smax}")
            cols[name].extend(vals)
    return cols, pages, len(rgs)


def load_blocks(part_dir: Path, chunk: int):
    """Decode the whole canonical_execution_block chunk file: returns {block_number: (gas_used, ts_ms)}."""
    buf = (part_dir / "block.parquet").read_bytes()
    if buf[:4] != pq.MAGIC:
        die(f"chunk {chunk}: block file lacks leading PAR1")
    n = pq.footer_length(buf[-8:])
    meta = pq.parse_footer(buf[len(buf) - n - 8:])
    sch = pq.top_level_schema(meta)
    for name, rep in BLOCK_COLUMNS.items():
        el = sch.get(name)
        if el is None or el.get(1) != pq.INT64 or el.get(3, 0) > rep:
            die(f"chunk {chunk}: block schema column {name} missing or not INT64 (repetition <= {rep})")
    cols = {n_: [] for n_ in BLOCK_COLUMNS}
    for rg in pq.row_groups(meta):
        for name in BLOCK_COLUMNS:
            col = rg["columns"][name]
            cols[name].extend(pq.read_chunk(buf[col["start"]:col["start"] + col["compressed"]], col, sch[name]))
    bn = cols["block_number"]
    if bn != list(range(chunk, chunk + CHUNK)):
        die(f"chunk {chunk}: block file does not hold exactly blocks {chunk}..{chunk + CHUNK - 1} in order")
    ts = cols["block_date_time"]
    for t0, t1 in zip(ts, ts[1:]):
        if not t1 > t0:
            die(f"chunk {chunk}: block timestamps not strictly increasing")
    if not (TS_LO <= ts[0] and ts[-1] <= TS_HI):
        die(f"chunk {chunk}: block timestamps {ts[0]}..{ts[-1]} outside the post-Merge window")
    return {b: (g, t) for b, g, t in zip(bn, cols["gas_used"], ts)}


def ordered_values(cols, chunk: int):
    """Build path: sort rows by (block_number, transaction_index); returns (keys, values)."""
    rows = sorted(zip(cols["block_number"], cols["transaction_index"], cols["gas_used"]))
    return [(b, i) for b, i, _ in rows], [g for _, _, g in rows]


def validate_partition(cols, blocks, chunk: int):
    """Semantic checks shared by download/build/verify. Returns per-partition stats."""
    keys, vals = ordered_values(cols, chunk)
    if not vals:
        die(f"chunk {chunk}: no transactions")
    per_block = collections.Counter()
    gas_sum = collections.Counter()
    prev = None
    for (b, i), g in zip(keys, vals):
        if not (chunk <= b < chunk + CHUNK):
            die(f"chunk {chunk}: transaction of block {b} outside the chunk")
        if prev is not None and prev[0] == b:
            if i != prev[1] + 1:
                die(f"chunk {chunk}: block {b} transaction_index gap/duplicate at {prev[1]} -> {i}")
        elif i != 0:
            die(f"chunk {chunk}: block {b} transaction_index does not start at 0 ({i})")
        if not (INTRINSIC_GAS <= g < U32):
            die(f"chunk {chunk}: block {b} tx {i} gas_used {g} outside [21000, 2^32)")
        per_block[b] += 1
        gas_sum[b] += g
        prev = (b, i)
    empty = 0
    for b in range(chunk, chunk + CHUNK):
        bg, _ = blocks[b]
        if bg is None:
            die(f"chunk {chunk}: block {b} gas_used is null")
        if gas_sum[b] != bg:
            die(f"chunk {chunk}: block {b} gas_used {bg} != sum of its {per_block[b]} receipts {gas_sum[b]} "
                "(incomplete partition or post-EIP-8037 accounting)")
        if per_block[b] == 0:
            empty += 1
    c = collections.Counter(vals)
    return keys, vals, {
        "chunk": chunk, "transactions": len(vals), "empty_blocks": empty,
        "first_block_time": datetime.datetime.fromtimestamp(blocks[chunk][1] / 1000, datetime.UTC).isoformat(),
        "last_block_time": datetime.datetime.fromtimestamp(blocks[chunk + CHUNK - 1][1] / 1000, datetime.UTC).isoformat(),
        "min": min(vals), "max": max(vals), "distinct": len(c), "count_21000": c[INTRINSIC_GAS],
        "count_ge_2_16": sum(1 for v in vals if v >= 1 << 16), "count_ge_2_24": sum(1 for v in vals if v >= 1 << 24),
    }


def cmd_check(a) -> int:
    part_dir = Path(a.part_dir)
    cols, pages, nrg = load_tx(part_dir, a.chunk)
    blocks = load_blocks(part_dir, a.chunk)
    _, _, st = validate_partition(cols, blocks, a.chunk)
    print(f"check ok chunk={a.chunk} row_groups={nrg} tx={st['transactions']} empty_blocks={st['empty_blocks']} "
          f"min={st['min']} max={st['max']} share_21000={st['count_21000'] / st['transactions']:.4f} "
          f"time={st['first_block_time']}..{st['last_block_time']} pages={pages}")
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
    rows_out, part_stats = [], []
    tot = collections.Counter()
    for p in read_partitions(recipe):
        c = p["chunk"]
        part_dir = dl / str(c)
        cols, pages, nrg = load_tx(part_dir, c)
        blocks = load_blocks(part_dir, c)
        _, vals, st = validate_partition(cols, blocks, c)
        blob = struct.pack(f"<{len(vals)}I", *vals)
        rel = sample_rel(c)
        (data_root / rel).write_bytes(blob)
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(vals),
            "first_block": c, "last_block": c + CHUNK - 1, "empty_blocks": st["empty_blocks"],
            "first_block_time": st["first_block_time"], "last_block_time": st["last_block_time"],
            "min": st["min"], "max": st["max"], "count_21000": st["count_21000"],
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
        st["row_groups"] = nrg
        st["pages"] = pages
        part_stats.append(st)
        for k in ("transactions", "empty_blocks", "count_21000", "count_ge_2_16", "count_ge_2_24"):
            tot[k] += st[k]
        print(f"chunk={c} tx={st['transactions']} empty={st['empty_blocks']} max={st['max']} "
              f"share_21000={st['count_21000'] / st['transactions']:.4f} {st['first_block_time']}", flush=True)
    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "partitions": part_stats, "totals": dict(tot),
               "sample_count": len(rows_out), "total_size_bytes": total_bytes}
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    n = tot["transactions"]
    print(f"build_summary samples={len(rows_out)} values={n} bytes={total_bytes} "
          f"share_21000={tot['count_21000'] / n:.4f} share_ge_2^16={tot['count_ge_2_16'] / n:.4f} "
          f"count_ge_2^24={tot['count_ge_2_24']} empty_blocks={tot['empty_blocks']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def derive_verify(cols, blocks, chunk: int):
    """Independent path: place each gas_used at slot [block][transaction_index] (no sort),
    require every slot filled exactly once, and re-check the block gas identity per block."""
    nb = collections.Counter(cols["block_number"])
    slots = {b: [None] * nb[b] for b in nb}
    for b, i, g in zip(cols["block_number"], cols["transaction_index"], cols["gas_used"]):
        if b not in slots or not (0 <= i < len(slots[b])) or slots[b][i] is not None:
            die(f"verify chunk {chunk}: block {b} tx index {i} out of range or duplicated")
        slots[b][i] = g
    out = []
    for b in range(chunk, chunk + CHUNK):
        lst = slots.get(b, [])
        if sum(lst) != blocks[b][0]:
            die(f"verify chunk {chunk}: block {b} gas identity fails")
        out.extend(lst)
    if any(not (INTRINSIC_GAS <= v <= 0xFFFFFFFF) for v in out):
        die(f"verify chunk {chunk}: value outside [21000, 2^32-1]")
    return out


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
    if {sample_rel(p["chunk"]) for p in parts} != set(by_path):
        die("index does not hold exactly one sample per pinned partition")
    counter = collections.Counter()
    sizes = []
    n21 = 0
    for p in parts:
        c = p["chunk"]
        rel = sample_rel(c)
        part_dir = dl / str(c)
        cols, _, _ = load_tx(part_dir, c)
        blocks = load_blocks(part_dir, c)
        vals = derive_verify(cols, blocks, c)
        blob = (data_root / rel).read_bytes()
        if blob != struct.pack(f"<{len(vals)}I", *vals):
            die(f"{rel}: bytes differ from the independent re-derivation")
        if struct.unpack(f"<{len(vals)}I", blob) != tuple(vals):
            die(f"{rel}: round trip failed")
        present = set(cols["block_number"])
        empty = sum(1 for b in range(c, c + CHUNK) if b not in present)
        r = by_path[rel]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(blob),
                "value_count": len(vals), "first_block": c, "last_block": c + CHUNK - 1, "empty_blocks": empty,
                "min": min(vals), "max": max(vals), "count_21000": vals.count(INTRINSIC_GAS),
                "sha256": hashlib.sha256(blob).hexdigest()}
        for key, v in want.items():
            if r.get(key) != v:
                die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
        if len(set(vals)) < 1000:
            die(f"{rel}: degenerate sample ({len(set(vals))} distinct values)")
        counter.update(vals)
        sizes.append(len(vals))
        n21 += vals.count(INTRINSIC_GAS)
    total_vals = sum(sizes)
    total_bytes = 4 * total_vals
    top_val, top_n = counter.most_common(1)[0]
    if top_n >= 0.8 * total_vals:
        die(f"degenerate series: value {top_val} fills {top_n}/{total_vals}")
    if len(counter) < 1000:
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
    if st["sample_count"] != len(rows) or st["totals"]["transactions"] != total_vals or st["totals"]["count_21000"] != n21:
        die("ingest_stats.json differs from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} values={total_vals} bytes={total_bytes} median_values={med} "
          f"distinct_values={len(counter)} top_value={top_val} top_value_share={top_n / total_vals:.4f} "
          f"max={max(counter)} share_ge_2^16={sum(v for k, v in counter.items() if k >= 65536) / total_vals:.4f}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    p = sub.add_parser("plan")
    p.add_argument("footer")
    p.add_argument("size", type=int)
    p.add_argument("chunk", type=int)
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("footer-info")
    p.add_argument("footer")
    p.add_argument("size", type=int)
    p.add_argument("chunk", type=int)
    p.set_defaults(fn=cmd_footer_info)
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
