#!/usr/bin/env python3
"""Plan, validate, build and verify per-block EVM program-counter traces (uint16).

Source: ethPandaOps Xatu public parquet exports (CC BY 4.0), Ethereum mainnet:
  default.canonical_execution_transaction_structlog  (100-block chunks; one row per executed
      opcode step of every traced transaction; we range-fetch only the column chunks
      block_number, transaction_index, index, program_counter (the emitted field) and the
      validation columns operation, depth, transaction_gas of the row groups that hold the
      selected blocks)
  default.canonical_execution_transaction            (1000-block chunks; one row per transaction;
      we range-fetch block_number, transaction_index, gas_used, transaction_type,
      n_input_zero_bytes, n_input_nonzero_bytes to check that each selected block is complete)

Subcommands (pure stdlib, no network; curl in download.sh does every transfer)
  footer-len TAIL8                     print the FileMetaData length from the last 8 bytes
  footer-info FOOTER SIZE CHUNK        discover.sh helper: rows, block min/max, row groups
  tx-footer-info FOOTER SIZE TXCHUNK   discover.sh helper: transaction export rows, block min/max
  plan-sl FOOTER SIZE CHUNK            `rg<TAB>column<TAB>start<TAB>length` for the structlog
                                       row groups covering the selected blocks
  plan-tx FOOTER SIZE TXCHUNK          same for every row group of the transaction file
  check-ref FILE                       decode the pinned decoder-reference column chunk
  check CHUNK_DIR CHUNK TXCHUNK        download-time semantic validation of one chunk
  build / verify                       see README.md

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

DATASET_ID = "xatu_evm_structlog_program_counter_u16"
SERIES_ID = "program_counter_u16"
SL_CHUNK = 100  # structlog partition width (blocks)
TX_CHUNK = 1000  # transaction partition width (blocks)
FIRST_SL_CHUNK = 22_731_300  # first structlog export (schema availability)
LAST_SL_CHUNK = 24_294_200  # last structlog export listed on 2026-12-16
BLOCK_OFFSET = 50  # selected blocks: C+50, C+51, C+52 of each pinned 100-block chunk
BLOCKS_PER_CHUNK = 3
U16_MAX = 0xFFFF
MIN_BLOCK_VALUES = 1000  # a block trace shorter than this is dropped (logged), never padded
# Transaction types the structlog export does not trace (observed 2026-12-16, see README): EIP-4844 blob
# transactions (type 3) and EIP-7702 set-code transactions (type 4). Its transaction_index numbers only the
# traced (type 0/1/2) transactions of the block.
UNTRACED_TYPES = (3, 4)
# Candidate mappings structlog transaction_index -> canonical transaction, tried in order.
MAPPINGS = (("skip_type3_type4", (3, 4)), ("skip_type3", (3,)), ("identity", ()))

# structlog columns: name -> (physical type, logical bit width)
SL_COLUMNS = {
    "block_number": (pq.INT64, 64),
    "transaction_index": (pq.INT32, 32),
    "index": (pq.INT32, 32),
    "program_counter": (pq.INT32, 32),
    "operation": (pq.BYTE_ARRAY, None),
    "depth": (pq.INT64, 64),
    "transaction_gas": (pq.INT64, 64),
}
TX_COLUMNS = {
    "block_number": (pq.INT64, 64),
    "transaction_index": (pq.INT64, 64),
    "gas_used": (pq.INT64, 64),
    "transaction_type": (pq.INT32, 32),
    "n_input_zero_bytes": (pq.INT32, 32),
    "n_input_nonzero_bytes": (pq.INT32, 32),
}

# Decoder reference (screener item 7): row group 60 of structlog chunk 23,500,000 (block 23,500,059),
# program_counter column chunk, probed 2026-12-16. Fetched by download.sh, decoded by check-ref.
REF = {
    "chunk": 23_500_000, "size": 803_489_148, "etag": "258fea8f2073fde74bc1f62ae86ef634-96",
    "start": 332_030_991, "compressed": 624_599, "num_values": 305_150,
    "sha256": "b8a61cfb4aad55957f8c83031a58348dab573c2fad0d815e6c159eabd1f32102",
    "u16_sha256": "464a50777bba11900fe356dbb85a41e37cc4e752a7989772638ee079c5bee46e",
    "first": [7743, 7748, 7756, 7763], "min": 0, "max": 24436,
}

# Opcodes after which the next step in the same frame is not simply pc+1 (control flow or frame exit).
TERMINAL_OPS = {b"STOP", b"RETURN", b"REVERT", b"INVALID", b"SELFDESTRUCT"}


def die(msg: str):
    raise SystemExit(f"ERROR: {msg}")


def selected_blocks(chunk: int):
    return list(range(chunk + BLOCK_OFFSET, chunk + BLOCK_OFFSET + BLOCKS_PER_CHUNK))


def read_chunks(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "chunks.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 7:
            die(f"chunks.tsv: bad line {line!r}")
        c, txc = int(f[0]), int(f[4])
        if c % SL_CHUNK or not (FIRST_SL_CHUNK <= c <= LAST_SL_CHUNK):
            die(f"chunks.tsv: {c} is not a structlog chunk in {FIRST_SL_CHUNK}..{LAST_SL_CHUNK}")
        if txc != c - c % TX_CHUNK:
            die(f"chunks.tsv: transaction chunk {txc} does not contain structlog chunk {c}")
        out.append({"chunk": c, "sl_size": int(f[1]), "sl_etag": f[2], "sl_last_modified": f[3],
                    "tx_chunk": txc, "tx_size": int(f[5]), "tx_etag": f[6]})
    cs = [p["chunk"] for p in out]
    if cs != sorted(set(cs)):
        die("chunks.tsv: chunks must be strictly increasing")
    return out


# ------------------------------------------------------------------ footers --


def _stat_u(b):
    return None if b is None else int.from_bytes(b, "little", signed=False)


def _check_schema(sch, columns, what):
    for name, (ptype, bits) in columns.items():
        el = sch.get(name)
        if el is None:
            die(f"{what}: schema lacks {name}")
        if el.get(1) != ptype or el.get(3, 0) != 0:
            die(f"{what}: {name} is not a REQUIRED column of physical type {ptype}")
        if bits is not None:
            logical = el.get(10, {}).get(10)
            if logical is None or logical.get(1) != bits or logical.get(2) is not False:
                die(f"{what}: {name} is not an unsigned {bits}-bit integer")


def _rg_columns(rg, columns, what, k, meta_start):
    plan = []
    for name in columns:
        col = rg["columns"].get(name)
        if col is None:
            die(f"{what}: row group {k} lacks {name}")
        if col["codec"] not in (0, 6):
            die(f"{what}: {name} codec {col['codec']} not ZSTD/UNCOMPRESSED")
        if col["num_values"] != rg["num_rows"]:
            die(f"{what}: {name} num_values != num_rows in row group {k}")
        if not (4 <= col["start"] and col["start"] + col["compressed"] <= meta_start):
            die(f"{what}: {name} column chunk outside the data area")
        plan.append((k, name, col["start"], col["compressed"]))
    return plan


def sl_footer(footer: bytes, size: int, chunk: int):
    """Parse a structlog footer; return (meta, schema, row groups, [(k, lo, hi)] block ranges)."""
    what = f"structlog chunk {chunk}"
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    _check_schema(sch, SL_COLUMNS, what)
    rgs = pq.row_groups(meta)
    if not rgs:
        die(f"{what}: no row groups (empty export)")
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        die(f"{what}: row-group row counts do not add up")
    ranges = []
    for k, rg in enumerate(rgs):
        bc = rg["columns"]["block_number"]
        lo, hi = _stat_u(bc["stat_min"]), _stat_u(bc["stat_max"])
        if lo is None or hi is None:
            die(f"{what}: row group {k} lacks block_number statistics")
        if lo < chunk or hi > chunk + SL_CHUNK - 1 or lo > hi:
            die(f"{what}: row group {k} block_number stats {lo}..{hi} outside the chunk")
        ranges.append((k, lo, hi))
    return meta, sch, rgs, ranges


def sl_selected_rgs(ranges, chunk: int):
    """Every row group whose block_number [min, max] statistics intersect the selected blocks.
    A row of block b can only live in a row group with min <= b <= max, so this set is complete."""
    blocks = selected_blocks(chunk)
    lo_b, hi_b = blocks[0], blocks[-1]
    return [k for k, lo, hi in ranges if lo <= hi_b and hi >= lo_b]


def sl_plan(footer: bytes, size: int, chunk: int):
    meta, sch, rgs, ranges = sl_footer(footer, size, chunk)
    sel = sl_selected_rgs(ranges, chunk)
    if not sel:
        die(f"structlog chunk {chunk}: no row group covers blocks {selected_blocks(chunk)}")
    meta_start = size - len(footer)
    plan = []
    for k in sel:
        plan += _rg_columns(rgs[k], SL_COLUMNS, f"structlog chunk {chunk}", k, meta_start)
    return meta, sch, rgs, sel, plan


def tx_plan(footer: bytes, size: int, txchunk: int):
    what = f"transaction chunk {txchunk}"
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    _check_schema(sch, TX_COLUMNS, what)
    rgs = pq.row_groups(meta)
    if not rgs:
        die(f"{what}: no row groups")
    meta_start = size - len(footer)
    plan = []
    for k, rg in enumerate(rgs):
        plan += _rg_columns(rg, TX_COLUMNS, what, k, meta_start)
    return meta, sch, rgs, plan


def cmd_footer_len(a) -> int:
    print(pq.footer_length(Path(a.tail8).read_bytes()))
    return 0


def cmd_footer_info(a) -> int:
    meta, _, rgs, ranges = sl_footer(Path(a.footer).read_bytes(), a.size, a.chunk)
    sel = sl_selected_rgs(ranges, a.chunk)
    sel_bytes = sum(rgs[k]["columns"][n]["compressed"] for k in sel for n in SL_COLUMNS)
    print(f"{meta[3]}\t{min(r[1] for r in ranges)}\t{max(r[2] for r in ranges)}\t{len(rgs)}\t{len(sel)}\t{sel_bytes}")
    return 0


def cmd_tx_footer_info(a) -> int:
    """discover.sh helper: print `num_rows<TAB>block_min<TAB>block_max` of a transaction export."""
    meta, _, rgs, _ = tx_plan(Path(a.footer).read_bytes(), a.size, a.txchunk)
    st = [rg["columns"]["block_number"] for rg in rgs]
    print(f"{meta[3]}\t{min(_stat_u(c['stat_min']) for c in st)}\t{max(_stat_u(c['stat_max']) for c in st)}")
    return 0


def cmd_plan_sl(a) -> int:
    for k, name, start, length in sl_plan(Path(a.footer).read_bytes(), a.size, a.chunk)[4]:
        print(f"{k}\t{name}\t{start}\t{length}")
    return 0


def cmd_plan_tx(a) -> int:
    for k, name, start, length in tx_plan(Path(a.footer).read_bytes(), a.size, a.txchunk)[3]:
        print(f"{k}\t{name}\t{start}\t{length}")
    return 0


# ------------------------------------------------------- decoder reference --


def check_ref(path: Path):
    buf = path.read_bytes()
    if len(buf) != REF["compressed"] or hashlib.sha256(buf).hexdigest() != REF["sha256"]:
        die(f"decoder reference {path}: size/sha256 differ from the pin")
    col = {"path": "program_counter", "type": pq.INT32, "codec": 6, "num_values": REF["num_values"],
           "compressed": REF["compressed"], "null_count": None}
    vals = pq.read_chunk(buf, col, {1: pq.INT32, 3: 0})
    if vals[:4] != REF["first"] or min(vals) != REF["min"] or max(vals) != REF["max"]:
        die(f"decoder reference: first/min/max {vals[:4]}/{min(vals)}/{max(vals)} differ from the probe")
    blob = struct.pack(f"<{len(vals)}H", *vals)
    if hashlib.sha256(blob).hexdigest() != REF["u16_sha256"]:
        die("decoder reference: decoded uint16 sha256 differs from the probe")
    return len(vals)


def cmd_check_ref(a) -> int:
    n = check_ref(Path(a.file))
    print(f"decoder_reference=ok chunk={REF['chunk']} rg=60 values={n} first={REF['first']}")
    return 0


# ---------------------------------------------------------------- loading --


def load_sl(cdir: Path, chunk: int):
    """Decode the fetched structlog column chunks of the selected row groups.
    Returns (columns dict name -> list in file order, row-group ids, page stats)."""
    footer = (cdir / "sl_footer.bin").read_bytes()
    size = int((cdir / "sl_size.txt").read_text().strip())
    _, sch, rgs, sel, _ = sl_plan(footer, size, chunk)
    cols = {n: [] for n in SL_COLUMNS}
    pages: dict = {}
    for k in sel:
        for name in SL_COLUMNS:
            col = rgs[k]["columns"][name]
            vals = pq.read_chunk((cdir / f"rg{k}.{name}.bin").read_bytes(), col, sch[name], pages)
            if name != "operation":
                smin, smax = _stat_u(col["stat_min"]), _stat_u(col["stat_max"])
                if vals and smin is not None and (min(vals) != smin or max(vals) != smax):
                    die(f"structlog chunk {chunk}: rg {k} {name} decoded min/max {min(vals)}/{max(vals)} "
                        f"!= footer {smin}/{smax}")
            cols[name].extend(vals)
    return cols, sel, pages


def load_tx(cdir: Path, txchunk: int):
    """Decode the transaction projection: returns {block: [(index, gas_used, type, z, nz), ...] sorted}."""
    footer = (cdir / "tx_footer.bin").read_bytes()
    size = int((cdir / "tx_size.txt").read_text().strip())
    _, sch, rgs, _ = tx_plan(footer, size, txchunk)
    cols = {n: [] for n in TX_COLUMNS}
    for k, rg in enumerate(rgs):
        for name in TX_COLUMNS:
            cols[name].extend(pq.read_chunk((cdir / f"tx{k}.{name}.bin").read_bytes(), rg["columns"][name], sch[name]))
    per = collections.defaultdict(list)
    for b, i, g, t, z, nz in zip(*(cols[n] for n in TX_COLUMNS)):
        if not (txchunk <= b < txchunk + TX_CHUNK):
            die(f"transaction chunk {txchunk}: row of block {b} outside the chunk")
        per[b].append((i, g, t, z, nz))
    for b in per:
        per[b].sort()
        if [r[0] for r in per[b]] != list(range(len(per[b]))):
            die(f"transaction chunk {txchunk}: block {b} transaction_index is not 0..n-1")
    return per


def no_code_gas(z: int, nz: int) -> int:
    """Receipt gas of a transaction that executes no EVM code and carries no access list or
    authorization list, after Pectra (EIP-7623): 21000 + max(4z + 16nz, 10z + 40nz) = 21000 + 10z + 40nz."""
    return 21000 + 10 * z + 40 * nz


# ------------------------------------------------------- block validation --


class BlockReject(Exception):
    pass


def match_canonical(sl_tx_gas: dict, canon: list):
    """Map structlog transaction_index -> canonical transaction.

    Mapping 'skip_type3_type4' (observed upstream): the structlog numbers only the type 0/1/2
    transactions, so structlog index k is the k-th canonical transaction whose type is not 3 (blob) or
    4 (set-code). 'skip_type3' and 'identity' are fallbacks. A mapping is accepted when every traced
    transaction's transaction_gas equals the mapped receipt gas_used and every untraced transaction of
    the mapped list has exactly the no-code gas (so no code-executing type 0/1/2 transaction is missing).
    Returns (mapping name, stats) or raises BlockReject."""
    errors = []
    for name, skip in MAPPINGS:
        lst = [r for r in canon if r[2] not in skip]
        bad = None
        for k, g in sl_tx_gas.items():
            if k >= len(lst):
                bad = f"structlog tx {k} beyond {len(lst)} mapped transactions"
                break
            if lst[k][1] != g:
                bad = f"structlog tx {k} transaction_gas {g} != receipt gas_used {lst[k][1]} of canonical tx {lst[k][0]}"
                break
        if bad is None:
            for k, (ci, g, t, z, nz) in enumerate(lst):
                if k not in sl_tx_gas and g != no_code_gas(z, nz):
                    bad = (f"canonical tx {ci} (type {t}) has no structlog rows but gas_used {g} != no-code gas "
                           f"{no_code_gas(z, nz)}")
                    break
        if bad is None:
            excl = [r for r in canon if r[2] in skip]
            return name, {
                "canonical_tx": len(canon), "traced_tx": len(sl_tx_gas),
                "untraced_no_code_tx": len(lst) - len(sl_tx_gas),
                "excluded_type3_tx": sum(1 for r in excl if r[2] == 3),
                "excluded_type4_tx": sum(1 for r in excl if r[2] == 4),
                "excluded_tx_with_execution": sum(1 for r in excl if r[1] != no_code_gas(r[3], r[4])),
            }
        errors.append(f"{name}: {bad}")
    raise BlockReject("; ".join(errors))


def pc_step_check(rows):
    """rows: [(tx, index, pc, op, depth)] in execution order. Consecutive steps of one transaction at the
    same call depth are in the same frame; their program counters must follow the opcode semantics:
    PUSHn (n >= 1) -> pc + 1 + n; JUMP -> a JUMPDEST; JUMPI -> a JUMPDEST or pc + 1; frame-exit opcodes
    are skipped; every other opcode -> pc + 1. Returns (checked pairs, violations, first violation)."""
    checked = bad = 0
    first = None
    for a, b in zip(rows, rows[1:]):
        if a[0] != b[0] or a[4] != b[4]:
            continue
        op = a[3]
        if op in TERMINAL_OPS:
            continue
        if op.startswith(b"PUSH") and op != b"PUSH0":
            ok = b[2] == a[2] + 1 + int(op[4:])
        elif op == b"JUMP":
            ok = b[3] == b"JUMPDEST"
        elif op == b"JUMPI":
            ok = b[3] == b"JUMPDEST" or b[2] == a[2] + 1
        else:
            ok = b[2] == a[2] + 1
        checked += 1
        if not ok:
            bad += 1
            if first is None:
                first = (a, b)
    return checked, bad, first


def assemble_block(cols, idxs, block: int, canon: list):
    """Build path. idxs: positions (file order) of the block's rows. Stable-sort by
    (transaction_index, index); require unique keys, per-transaction index 0..n-1, one transaction_gas
    per transaction, the canonical cross-check, the opcode-step check and pc <= 65535."""
    ti, ix, pc, op, dp, tg = (cols[n] for n in ("transaction_index", "index", "program_counter", "operation",
                                                  "depth", "transaction_gas"))
    order = sorted(idxs, key=lambda i: (ti[i], ix[i]))
    counts = collections.Counter()
    gas = {}
    prev = None
    for i in order:
        key = (ti[i], ix[i])
        if key == prev:
            raise BlockReject(f"duplicate structlog key tx={key[0]} index={key[1]}")
        if prev is None or prev[0] != key[0]:
            if key[1] != 0:
                raise BlockReject(f"tx {key[0]} structlog index starts at {key[1]}")
        elif key[1] != prev[1] + 1:
            raise BlockReject(f"tx {key[0]} structlog index gap {prev[1]} -> {key[1]}")
        if gas.setdefault(key[0], tg[i]) != tg[i]:
            raise BlockReject(f"tx {key[0]} has several transaction_gas values")
        if op[i] == b"":
            raise BlockReject(f"tx {key[0]} index {key[1]} has an empty operation (synthetic row)")
        counts[key[0]] += 1
        prev = key
    mapping, mstats = match_canonical(gas, canon)
    steps = [(ti[i], ix[i], pc[i], op[i], dp[i]) for i in order]
    checked, bad, first = pc_step_check(steps)
    if bad:
        raise BlockReject(f"{bad}/{checked} opcode-step program-counter violations, first {first}")
    vals = [pc[i] for i in order]
    big = [v for v in vals if v > U16_MAX or v < 0]
    if big:
        die(f"block {block}: program_counter {big[0]} outside uint16 (no clamping)")
    if len(vals) < MIN_BLOCK_VALUES:
        raise BlockReject(f"only {len(vals)} structlog rows (< {MIN_BLOCK_VALUES})")
    st = {"block": block, "values": len(vals), "mapping": mapping, "step_pairs_checked": checked,
          "tx_max_steps": max(counts.values()), "tx_median_steps": statistics.median(counts.values()),
          "min": min(vals), "max": max(vals), "distinct": len(set(vals))}
    st.update(mstats)
    return vals, st


def chunk_blocks(cdir: Path, chunk: int, txchunk: int, assemble):
    """Decode one pinned chunk and assemble each selected block with `assemble`.
    Returns [(block, values or None, stats or reject reason)], page stats, selected row groups."""
    cols, sel, pages = load_sl(cdir, chunk)
    canon = load_tx(cdir, txchunk)
    rows = collections.defaultdict(list)
    for i, b in enumerate(cols["block_number"]):
        rows[b].append(i)
    out = []
    for b in selected_blocks(chunk):
        try:
            vals, st = assemble(cols, rows.get(b, []), b, canon.get(b, []))
            out.append((b, vals, st))
        except BlockReject as e:
            out.append((b, None, str(e)))
    return out, pages, sel


def cmd_check(a) -> int:
    res, pages, sel = chunk_blocks(Path(a.chunk_dir), a.chunk, a.txchunk, assemble_block)
    for b, vals, st in res:
        if vals is None:
            print(f"check chunk={a.chunk} block={b} DROPPED: {st}")
        else:
            print(f"check ok chunk={a.chunk} block={b} values={st['values']} traced_tx={st['traced_tx']} "
                  f"canonical_tx={st['canonical_tx']} excluded_type3/4={st['excluded_type3_tx']}/{st['excluded_type4_tx']} "
                  f"mapping={st['mapping']} "
                  f"steps_checked={st['step_pairs_checked']} max={st['max']}")
    print(f"check chunk={a.chunk} row_groups={sel} pages={pages}")
    if all(v is None for _, v, _ in res):
        print(f"WARNING: chunk {a.chunk}: no selected block passed validation", file=sys.stderr)
        return 3  # upstream-incomplete chunk; download.sh counts these (decode errors exit 1)
    return 0


# ------------------------------------------------------------------- build --


def sample_rel(block: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/block_{block}.bin"


def cmd_build(a) -> int:
    recipe, data_root, dl = Path(a.recipe_dir), Path(a.data_root), Path(a.downloads)
    check_ref(dl / "reference" / "rg60.program_counter.bin")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path, stats_path = Path(a.index), Path(a.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out, kept, dropped = [], [], []
    for p in read_chunks(recipe):
        c = p["chunk"]
        res, pages, sel = chunk_blocks(dl / str(c), c, p["tx_chunk"], assemble_block)
        for b, vals, st in res:
            if vals is None:
                dropped.append({"block": b, "chunk": c, "reason": st})
                print(f"DROP block={b} chunk={c}: {st}", flush=True)
                continue
            blob = struct.pack(f"<{len(vals)}H", *vals)
            rel = sample_rel(b)
            (data_root / rel).write_bytes(blob)
            rows_out.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(vals),
                "block_number": b, "chunk": c, "traced_tx": st["traced_tx"], "canonical_tx": st["canonical_tx"],
                "excluded_type3_tx": st["excluded_type3_tx"], "excluded_type4_tx": st["excluded_type4_tx"],
                "mapping": st["mapping"], "min": st["min"], "max": st["max"],
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
            st["chunk"], st["row_groups"] = c, sel
            kept.append(st)
            print(f"block={b} values={st['values']} traced_tx={st['traced_tx']}/{st['canonical_tx']} "
                  f"excluded_type3/4={st['excluded_type3_tx']}/{st['excluded_type4_tx']} (with execution "
                  f"{st['excluded_tx_with_execution']}) mapping={st['mapping']} "
                  f"tx_median_steps={st['tx_median_steps']} max={st['max']}", flush=True)
    if not rows_out:
        die("no block passed validation")
    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    total_vals = sum(r["value_count"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "blocks": kept, "dropped": dropped, "sample_count": len(rows_out),
               "total_values": total_vals, "total_size_bytes": total_bytes,
               "mappings": dict(collections.Counter(s["mapping"] for s in kept))}
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in rows_out]
    print(f"build_summary samples={len(rows_out)} dropped={len(dropped)} values={total_vals} bytes={total_bytes} "
          f"median_values={statistics.median(sizes)} min_values={min(sizes)} max_values={max(sizes)} "
          f"mappings={summary['mappings']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def assemble_verify(cols, idxs, block: int, canon: list):
    """Independent path: direct placement of each pc at slot [tx][index] (no sort), every slot filled
    exactly once, canonical cross-check by a type-skipping walk, opcode-step check on the placed arrays."""
    ti, ix, pc, op, dp, tg = (cols[n] for n in ("transaction_index", "index", "program_counter", "operation",
                                                  "depth", "transaction_gas"))
    n_per = collections.Counter(ti[i] for i in idxs)
    slots = {t: [None] * n for t, n in n_per.items()}
    gas = {}
    for i in idxs:
        t, k = ti[i], ix[i]
        if not (0 <= k < len(slots[t])) or slots[t][k] is not None:
            raise BlockReject(f"verify: tx {t} index {k} out of range or duplicated")
        if op[i] == b"":
            raise BlockReject("verify: empty operation")
        slots[t][k] = (pc[i], op[i], dp[i])
        if gas.setdefault(t, tg[i]) != tg[i]:
            raise BlockReject(f"verify: tx {t} has several transaction_gas values")
    # canonical cross-check, written independently: walk the canonical list once per mapping, assigning
    # successive structlog numbers to the transactions whose type is not skipped
    for mapping, skip in MAPPINGS:
        nxt, ok = 0, True
        for ci, g, ty, z, nz in canon:
            if ty in skip:
                continue
            if nxt in gas:
                ok = gas[nxt] == g
            else:
                ok = g == 21000 + 10 * z + 40 * nz
            nxt += 1
            if not ok:
                break
        if ok and all(t < nxt for t in gas):
            break
    else:
        raise BlockReject("verify: canonical cross-check fails under every mapping")
    vals = []
    for t in sorted(slots):
        s = slots[t]
        for k in range(len(s) - 1):
            (p0, o0, d0), (p1, o1, d1) = s[k], s[k + 1]
            if d0 != d1 or o0 in TERMINAL_OPS:
                continue
            if o0.startswith(b"PUSH") and o0 != b"PUSH0":
                good = p1 - p0 == 1 + int(o0[4:])
            elif o0 == b"JUMP":
                good = o1 == b"JUMPDEST"
            elif o0 == b"JUMPI":
                good = o1 == b"JUMPDEST" or p1 == p0 + 1
            else:
                good = p1 == p0 + 1
            if not good:
                raise BlockReject(f"verify: opcode-step violation in tx {t} at index {k}")
        vals.extend(x[0] for x in s)
    if any(not (0 <= v <= U16_MAX) for v in vals):
        die(f"verify block {block}: program_counter outside uint16")
    if len(vals) < MIN_BLOCK_VALUES:
        raise BlockReject("verify: below MIN_BLOCK_VALUES")
    return vals, {"mapping": mapping, "traced_tx": len(slots), "canonical_tx": len(canon),
                  "excluded_type3_tx": sum(1 for r in canon if r[2] == 3 and 3 in skip),
                  "excluded_type4_tx": sum(1 for r in canon if r[2] == 4 and 4 in skip)}


def cmd_verify(a) -> int:
    recipe, data_root, dl = Path(a.recipe_dir), Path(a.data_root), Path(a.downloads)
    check_ref(dl / "reference" / "rg60.program_counter.bin")
    rows = [json.loads(line) for line in Path(a.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        die(f"sample files and index differ: {len(on_disk ^ set(by_path))} paths")
    st = json.loads(Path(a.stats).read_text())
    counter = collections.Counter()
    sizes = []
    expected_paths = set()
    n_dropped = 0
    for p in read_chunks(recipe):
        c = p["chunk"]
        res, _, _ = chunk_blocks(dl / str(c), c, p["tx_chunk"], assemble_verify)
        for b, vals, info in res:
            rel = sample_rel(b)
            if vals is None:
                n_dropped += 1
                if rel in by_path:
                    die(f"{rel}: emitted by build but rejected by verify ({info})")
                continue
            expected_paths.add(rel)
            if rel not in by_path:
                die(f"{rel}: verify accepts block {b} but build did not emit it")
            blob = (data_root / rel).read_bytes()
            if blob != struct.pack(f"<{len(vals)}H", *vals):
                die(f"{rel}: bytes differ from the independent re-derivation")
            r = by_path[rel]
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                    "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
                    "value_count": len(vals), "block_number": b, "chunk": c, "traced_tx": info["traced_tx"],
                    "canonical_tx": info["canonical_tx"], "excluded_type3_tx": info["excluded_type3_tx"],
                    "excluded_type4_tx": info["excluded_type4_tx"], "mapping": info["mapping"],
                    "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest()}
            for key, v in want.items():
                if r.get(key) != v:
                    die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
            if len(set(vals)) < 100:
                die(f"{rel}: degenerate sample ({len(set(vals))} distinct values)")
            counter.update(vals)
            sizes.append(len(vals))
    if expected_paths != set(by_path):
        die("index does not match the set of blocks verify accepts")
    total_vals = sum(sizes)
    total_bytes = 2 * total_vals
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
    if st["sample_count"] != len(rows) or st["total_values"] != total_vals or len(st["dropped"]) != n_dropped:
        die("ingest_stats.json differs from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} dropped={n_dropped} values={total_vals} bytes={total_bytes} "
          f"median_values={med} distinct_values={len(counter)} top_value={top_val} "
          f"top_value_share={top_n / total_vals:.4f} max={max(counter)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    for name, fn, last in (("footer-info", cmd_footer_info, "chunk"), ("plan-sl", cmd_plan_sl, "chunk"),
                           ("plan-tx", cmd_plan_tx, "txchunk"),
                           ("tx-footer-info", cmd_tx_footer_info, "txchunk")):
        p = sub.add_parser(name)
        p.add_argument("footer")
        p.add_argument("size", type=int)
        p.add_argument(last, type=int)
        p.set_defaults(fn=fn)
    p = sub.add_parser("check-ref")
    p.add_argument("file")
    p.set_defaults(fn=cmd_check_ref)
    p = sub.add_parser("check")
    p.add_argument("chunk_dir")
    p.add_argument("chunk", type=int)
    p.add_argument("txchunk", type=int)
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
