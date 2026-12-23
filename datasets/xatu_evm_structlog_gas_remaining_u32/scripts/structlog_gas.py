#!/usr/bin/env python3
"""Plan, validate, build and verify per-block EVM remaining-gas traces (uint32).

Source: ethPandaOps Xatu public parquet exports (CC BY 4.0), Ethereum mainnet:
  default.canonical_execution_transaction_structlog  (100-block chunks; one row per executed
      opcode step of every traced transaction). Only these column chunks of the row groups that
      hold the selected blocks are range-fetched: block_number, transaction_index, index,
      gas (the emitted field) and the validation columns gas_cost, operation, depth,
      transaction_gas.
  default.canonical_execution_transaction            (1000-block chunks; one row per transaction).
      Range-fetched: block_number, transaction_index, gas_limit, gas_used, transaction_type,
      n_input_zero_bytes, n_input_nonzero_bytes (block completeness + gas-limit bound).

The parquet reader is imported (not copied) from the accepted recipe
datasets/xatu_evm_structlog_program_counter_u16/scripts/xatu_pq.py.

Subcommands (pure stdlib, no network; curl in download.sh does every transfer)
  footer-len TAIL8                     print the FileMetaData length from the last 8 bytes
  footer-info FOOTER SIZE CHUNK        discover.sh helper: rows, block min/max, row groups
  tx-footer-info FOOTER SIZE TXCHUNK   discover.sh helper: transaction export rows, block min/max
  check-chunks RECIPE_DIR              chunks.tsv sanity + disjointness from the program-counter recipe
  plan-sl FOOTER SIZE CHUNK            `rg<TAB>column<TAB>start<TAB>length` for the structlog
                                       row groups covering the selected blocks
  plan-tx FOOTER SIZE TXCHUNK          same for every row group of the transaction file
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

REPO_ROOT = Path(__file__).resolve().parents[3]
PQ_DIR = REPO_ROOT / "datasets" / "xatu_evm_structlog_program_counter_u16" / "scripts"
sys.path.insert(0, str(PQ_DIR))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_evm_structlog_gas_remaining_u32"
SERIES_ID = "gas_remaining_u32"
SL_CHUNK = 100  # structlog partition width (blocks)
TX_CHUNK = 1000  # transaction partition width (blocks)
# Populated pre-Fusaka export window (W1 of the program-counter recipe). The structlog exports from about
# 23,721,300 to 24,041,300 are empty 620/647-byte files (re-checked 2026-12-22), and Fusaka (EIP-7825
# per-transaction gas cap 2^24) activated at the slot of 2025-12-03 21:49:11 UTC, about block 23,935,700,
# i.e. ~220,000 blocks after LAST_SL_CHUNK. Every selected block is therefore pre-Fusaka.
FIRST_SL_CHUNK = 22_731_300
LAST_SL_CHUNK = 23_716_300
BLOCK_OFFSET = 20  # selected blocks: C+20, C+21 (the program-counter recipe uses C+50..C+52)
BLOCKS_PER_CHUNK = 2
U32_MAX = 0xFFFF_FFFF
MIN_BLOCK_VALUES = 1000  # a block trace shorter than this is dropped (logged), never padded
# The 30 chunks pinned by the accepted xatu_evm_structlog_program_counter_u16 (its chunks.tsv); this recipe
# must not reuse any of them (screener requirement). Also cross-checked against that file when present.
PC_CHUNKS = frozenset((
    22731300, 22773800, 22816300, 22858800, 22901400, 22943900, 22986400, 23028900, 23078000, 23113900,
    23157000, 23199000, 23241500, 23296000, 23326500, 23369000, 23411500, 23454000, 23496500, 23539100,
    23581600, 23624100, 23666600, 23709100, 24081600, 24124100, 24166700, 24209200, 24251700, 24294200))
PC_CHUNKS_TSV = REPO_ROOT / "datasets" / "xatu_evm_structlog_program_counter_u16" / "chunks.tsv"
# Candidate mappings structlog transaction_index -> canonical transaction, tried in order (the W1 export
# omits blob (3) and set-code (4) transactions; see the program-counter recipe's README).
MAPPINGS = (("skip_type3_type4", (3, 4)), ("skip_type3", (3,)), ("identity", ()))
# Opcodes whose gas_cost includes gas handed to a child frame (and whose next same-depth step receives the
# child's leftover gas back), so gas[k+1] = gas[k] - gas_cost[k] does not apply to them.
CALL_OPS = frozenset((b"CALL", b"CALLCODE", b"DELEGATECALL", b"STATICCALL", b"CREATE", b"CREATE2"))

SL_COLUMNS = {
    "block_number": (pq.INT64, 64),
    "transaction_index": (pq.INT32, 32),
    "index": (pq.INT32, 32),
    "gas": (pq.INT64, 64),
    "gas_cost": (pq.INT64, 64),
    "operation": (pq.BYTE_ARRAY, None),
    "depth": (pq.INT64, 64),
    "transaction_gas": (pq.INT64, 64),
}
TX_COLUMNS = {
    "block_number": (pq.INT64, 64),
    "transaction_index": (pq.INT64, 64),
    "gas_limit": (pq.INT64, 64),
    "gas_used": (pq.INT64, 64),
    "transaction_type": (pq.INT32, 32),
    "n_input_zero_bytes": (pq.INT32, 32),
    "n_input_nonzero_bytes": (pq.INT32, 32),
}


def die(msg: str):
    raise SystemExit(f"ERROR: {msg}")


def selected_blocks(chunk: int):
    return list(range(chunk + BLOCK_OFFSET, chunk + BLOCK_OFFSET + BLOCKS_PER_CHUNK))


def pc_chunks_from_file():
    if not PC_CHUNKS_TSV.exists():
        return set()
    out = set()
    for line in PC_CHUNKS_TSV.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            out.add(int(line.split("\t")[0]))
    return out


def read_chunks(recipe_dir: Path):
    out = []
    excluded = PC_CHUNKS | pc_chunks_from_file()
    for line in (recipe_dir / "chunks.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 8:
            die(f"chunks.tsv: bad line {line!r}")
        c, txc = int(f[0]), int(f[4])
        if c % SL_CHUNK or not (FIRST_SL_CHUNK <= c <= LAST_SL_CHUNK):
            die(f"chunks.tsv: {c} is not a structlog chunk in {FIRST_SL_CHUNK}..{LAST_SL_CHUNK}")
        if c in excluded:
            die(f"chunks.tsv: chunk {c} is already used by xatu_evm_structlog_program_counter_u16")
        if txc != c - c % TX_CHUNK:
            die(f"chunks.tsv: transaction chunk {txc} does not contain structlog chunk {c}")
        out.append({"chunk": c, "sl_size": int(f[1]), "sl_etag": f[2], "sl_last_modified": f[3],
                    "tx_chunk": txc, "tx_size": int(f[5]), "tx_etag": f[6], "tx_last_modified": f[7]})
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
    meta, _, rgs, _ = tx_plan(Path(a.footer).read_bytes(), a.size, a.txchunk)
    st = [rg["columns"]["block_number"] for rg in rgs]
    print(f"{meta[3]}\t{min(_stat_u(c['stat_min']) for c in st)}\t{max(_stat_u(c['stat_max']) for c in st)}")
    return 0


def cmd_check_chunks(a) -> int:
    ch = read_chunks(Path(a.recipe_dir))
    print(f"chunks.tsv ok: {len(ch)} chunks {ch[0]['chunk']}..{ch[-1]['chunk']}, none shared with the "
          f"program-counter recipe ({len(PC_CHUNKS | pc_chunks_from_file())} excluded chunks)")
    return 0


def cmd_plan_sl(a) -> int:
    for k, name, start, length in sl_plan(Path(a.footer).read_bytes(), a.size, a.chunk)[4]:
        print(f"{k}\t{name}\t{start}\t{length}")
    return 0


def cmd_plan_tx(a) -> int:
    for k, name, start, length in tx_plan(Path(a.footer).read_bytes(), a.size, a.txchunk)[3]:
        print(f"{k}\t{name}\t{start}\t{length}")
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
    """Decode the transaction projection: {block: [(index, gas_limit, gas_used, type, z, nz), ...] sorted}."""
    footer = (cdir / "tx_footer.bin").read_bytes()
    size = int((cdir / "tx_size.txt").read_text().strip())
    _, sch, rgs, _ = tx_plan(footer, size, txchunk)
    cols = {n: [] for n in TX_COLUMNS}
    for k, rg in enumerate(rgs):
        for name in TX_COLUMNS:
            cols[name].extend(pq.read_chunk((cdir / f"tx{k}.{name}.bin").read_bytes(), rg["columns"][name], sch[name]))
    per = collections.defaultdict(list)
    for b, i, gl, gu, t, z, nz in zip(*(cols[n] for n in TX_COLUMNS)):
        if not (txchunk <= b < txchunk + TX_CHUNK):
            die(f"transaction chunk {txchunk}: row of block {b} outside the chunk")
        per[b].append((i, gl, gu, t, z, nz))
    for b in per:
        per[b].sort()
        if [r[0] for r in per[b]] != list(range(len(per[b]))):
            die(f"transaction chunk {txchunk}: block {b} transaction_index is not 0..n-1")
    return per


def no_code_gas(z: int, nz: int) -> int:
    """Receipt gas of a transaction that executes no EVM code and carries no access/authorization list,
    after Pectra (EIP-7623): 21000 + max(4z + 16nz, 10z + 40nz) = 21000 + 10z + 40nz."""
    return 21000 + 10 * z + 40 * nz


def base_intrinsic(z: int, nz: int) -> int:
    """Lower bound of the intrinsic gas deducted before the first opcode: 21000 + 4z + 16nz (equality for a
    plain call without access list; creations and access lists deduct more)."""
    return 21000 + 4 * z + 16 * nz


# ------------------------------------------------------- block validation --


class BlockReject(Exception):
    pass


def match_canonical(sl_tx_gas: dict, canon: list):
    """Map structlog transaction_index -> canonical transaction (same rule as the program-counter recipe).
    A mapping is accepted when every traced transaction's transaction_gas equals the mapped receipt gas_used
    and every untraced transaction of the mapped list has exactly the no-code gas.
    Returns (mapping name, mapped list, stats) or raises BlockReject."""
    errors = []
    for name, skip in MAPPINGS:
        lst = [r for r in canon if r[3] not in skip]
        bad = None
        for k, g in sl_tx_gas.items():
            if k >= len(lst):
                bad = f"structlog tx {k} beyond {len(lst)} mapped transactions"
                break
            if lst[k][2] != g:
                bad = f"structlog tx {k} transaction_gas {g} != receipt gas_used {lst[k][2]} of canonical tx {lst[k][0]}"
                break
        if bad is None:
            for k, (ci, gl, g, t, z, nz) in enumerate(lst):
                if k not in sl_tx_gas and g != no_code_gas(z, nz):
                    bad = (f"canonical tx {ci} (type {t}) has no structlog rows but gas_used {g} != no-code gas "
                           f"{no_code_gas(z, nz)}")
                    break
        if bad is None:
            excl = [r for r in canon if r[3] in skip]
            return name, lst, {
                "canonical_tx": len(canon), "traced_tx": len(sl_tx_gas),
                "untraced_no_code_tx": len(lst) - len(sl_tx_gas),
                "excluded_type3_tx": sum(1 for r in excl if r[3] == 3),
                "excluded_type4_tx": sum(1 for r in excl if r[3] == 4),
                "excluded_tx_with_execution": sum(1 for r in excl if r[2] != no_code_gas(r[4], r[5])),
            }
        errors.append(f"{name}: {bad}")
    raise BlockReject("; ".join(errors))


def gas_step_check(rows):
    """rows: [(tx, index, gas, gas_cost, op, depth)] in execution order. Consecutive steps of one transaction
    at the same call depth belong to the same frame; unless the first is a CALL/CREATE-family opcode, the
    remaining gas must drop by exactly the step's gas_cost. Returns (checked pairs, violations, first)."""
    checked = bad = 0
    first = None
    for a, b in zip(rows, rows[1:]):
        if a[0] != b[0] or a[5] != b[5] or a[4] in CALL_OPS:
            continue
        checked += 1
        if b[2] != a[2] - a[3]:
            bad += 1
            if first is None:
                first = (a, b)
    return checked, bad, first


def assemble_block(cols, idxs, block: int, canon: list):
    """Build path. idxs: positions (file order) of the block's rows. Stable-sort by (transaction_index,
    index); require unique keys, per-transaction index 0..n-1, one transaction_gas per transaction, the
    canonical cross-check, the gas-cost identity, the per-transaction gas bounds and gas <= 2^32-1."""
    ti, ix, gs, gc, op, dp, tg = (cols[n] for n in ("transaction_index", "index", "gas", "gas_cost", "operation",
                                                      "depth", "transaction_gas"))
    order = sorted(idxs, key=lambda i: (ti[i], ix[i]))
    counts = collections.Counter()
    gas_used = {}
    first_gas = {}
    max_gas = {}
    prev = None
    for i in order:
        key = (ti[i], ix[i])
        if key == prev:
            raise BlockReject(f"duplicate structlog key tx={key[0]} index={key[1]}")
        if prev is None or prev[0] != key[0]:
            if key[1] != 0:
                raise BlockReject(f"tx {key[0]} structlog index starts at {key[1]}")
            first_gas[key[0]] = gs[i]
        elif key[1] != prev[1] + 1:
            raise BlockReject(f"tx {key[0]} structlog index gap {prev[1]} -> {key[1]}")
        if gas_used.setdefault(key[0], tg[i]) != tg[i]:
            raise BlockReject(f"tx {key[0]} has several transaction_gas values")
        if op[i] == b"":
            raise BlockReject(f"tx {key[0]} index {key[1]} has an empty operation (synthetic row)")
        max_gas[key[0]] = max(max_gas.get(key[0], 0), gs[i])
        counts[key[0]] += 1
        prev = key
    mapping, lst, mstats = match_canonical(gas_used, canon)
    exact = 0
    for t, g0 in first_gas.items():
        if max_gas[t] != g0:
            raise BlockReject(f"tx {t}: a step has more gas ({max_gas[t]}) than the first step ({g0})")
        _, gl, _, _, z, nz = lst[t]
        if g0 > gl - base_intrinsic(z, nz):
            raise BlockReject(f"tx {t}: first-step gas {g0} exceeds gas_limit {gl} - intrinsic {base_intrinsic(z, nz)}")
        exact += g0 == gl - base_intrinsic(z, nz)
    steps = [(ti[i], ix[i], gs[i], gc[i], op[i], dp[i]) for i in order]
    checked, bad, first = gas_step_check(steps)
    if bad:
        raise BlockReject(f"{bad}/{checked} gas-cost identity violations, first {first}")
    vals = [gs[i] for i in order]
    big = [v for v in vals if v > U32_MAX or v < 0]
    if big:
        die(f"block {block}: gas {big[0]} outside uint32 (no clamping)")
    if len(vals) < MIN_BLOCK_VALUES:
        raise BlockReject(f"only {len(vals)} structlog rows (< {MIN_BLOCK_VALUES})")
    st = {"block": block, "values": len(vals), "mapping": mapping, "step_pairs_checked": checked,
          "first_gas_eq_limit_minus_base_intrinsic": exact,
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
                  f"mapping={st['mapping']} gas_pairs_checked={st['step_pairs_checked']} "
                  f"first_gas_exact={st['first_gas_eq_limit_minus_base_intrinsic']}/{st['traced_tx']} max={st['max']}")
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
            blob = struct.pack(f"<{len(vals)}I", *vals)
            rel = sample_rel(b)
            (data_root / rel).write_bytes(blob)
            stored = struct.unpack(f"<{len(vals)}I", blob)
            rows_out.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(vals),
                "block_number": b, "chunk": c, "traced_tx": st["traced_tx"], "canonical_tx": st["canonical_tx"],
                "excluded_type3_tx": st["excluded_type3_tx"], "excluded_type4_tx": st["excluded_type4_tx"],
                "mapping": st["mapping"], "min": min(stored), "max": max(stored),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
            st["chunk"], st["row_groups"] = c, sel
            kept.append(st)
            print(f"block={b} values={st['values']} traced_tx={st['traced_tx']}/{st['canonical_tx']} "
                  f"excluded_type3/4={st['excluded_type3_tx']}/{st['excluded_type4_tx']} (with execution "
                  f"{st['excluded_tx_with_execution']}) mapping={st['mapping']} gas_pairs={st['step_pairs_checked']} "
                  f"first_gas_exact={st['first_gas_eq_limit_minus_base_intrinsic']} "
                  f"tx_median_steps={st['tx_median_steps']} max={st['max']} distinct={st['distinct']}", flush=True)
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
          f"max_gas={max(r['max'] for r in rows_out)} mappings={summary['mappings']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def assemble_verify(cols, idxs, block: int, canon: list):
    """Independent path: direct placement of each row at slot [tx][index] (no sort), every slot filled
    exactly once, canonical cross-check by a type-skipping walk, gas bounds and the gas-cost identity on the
    placed arrays."""
    ti, ix, gs, gc, op, dp, tg = (cols[n] for n in ("transaction_index", "index", "gas", "gas_cost", "operation",
                                                      "depth", "transaction_gas"))
    n_per = collections.Counter(ti[i] for i in idxs)
    slots = {t: [None] * n for t, n in n_per.items()}
    gas_used = {}
    for i in idxs:
        t, k = ti[i], ix[i]
        if not (0 <= k < len(slots[t])) or slots[t][k] is not None:
            raise BlockReject(f"verify: tx {t} index {k} out of range or duplicated")
        if op[i] == b"":
            raise BlockReject("verify: empty operation")
        slots[t][k] = (gs[i], gc[i], op[i], dp[i])
        if gas_used.setdefault(t, tg[i]) != tg[i]:
            raise BlockReject(f"verify: tx {t} has several transaction_gas values")
    # canonical cross-check, written independently: walk the canonical list once per mapping, assigning
    # successive structlog numbers to the transactions whose type is not skipped
    for mapping, skip in MAPPINGS:
        nxt, ok, limit_of = 0, True, {}
        for ci, gl, g, ty, z, nz in canon:
            if ty in skip:
                continue
            if nxt in gas_used:
                ok = gas_used[nxt] == g
                limit_of[nxt] = gl - (21000 + 4 * z + 16 * nz)
            else:
                ok = g == 21000 + 10 * z + 40 * nz
            nxt += 1
            if not ok:
                break
        if ok and all(t < nxt for t in gas_used):
            break
    else:
        raise BlockReject("verify: canonical cross-check fails under every mapping")
    vals = []
    for t in sorted(slots):
        s = slots[t]
        g0 = s[0][0]
        if any(x[0] > g0 for x in s):
            raise BlockReject(f"verify: tx {t} has a step above its first-step gas")
        if g0 > limit_of[t]:
            raise BlockReject(f"verify: tx {t} first-step gas above gas_limit - base intrinsic")
        for k in range(len(s) - 1):
            (g_a, c_a, o_a, d_a), (g_b, _, _, d_b) = s[k], s[k + 1]
            if d_a == d_b and o_a not in CALL_OPS and g_a - c_a != g_b:
                raise BlockReject(f"verify: gas-cost identity violation in tx {t} at index {k}")
        vals.extend(x[0] for x in s)
    if any(not (0 <= v <= U32_MAX) for v in vals):
        die(f"verify block {block}: gas outside uint32")
    if len(vals) < MIN_BLOCK_VALUES:
        raise BlockReject("verify: below MIN_BLOCK_VALUES")
    return vals, {"mapping": mapping, "traced_tx": len(slots), "canonical_tx": len(canon),
                  "excluded_type3_tx": sum(1 for r in canon if r[3] == 3 and 3 in skip),
                  "excluded_type4_tx": sum(1 for r in canon if r[3] == 4 and 4 in skip)}


def cmd_verify(a) -> int:
    recipe, data_root, dl = Path(a.recipe_dir), Path(a.data_root), Path(a.downloads)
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
    deltas = collections.Counter()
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
            if blob != struct.pack(f"<{len(vals)}I", *vals):
                die(f"{rel}: bytes differ from the independent re-derivation")
            stored = struct.unpack(f"<{len(blob) // 4}I", blob)
            r = by_path[rel]
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(blob),
                    "value_count": len(vals), "block_number": b, "chunk": c, "traced_tx": info["traced_tx"],
                    "canonical_tx": info["canonical_tx"], "excluded_type3_tx": info["excluded_type3_tx"],
                    "excluded_type4_tx": info["excluded_type4_tx"], "mapping": info["mapping"],
                    "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(blob).hexdigest()}
            for key, v in want.items():
                if r.get(key) != v:
                    die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
            if len(set(vals)) < 100:
                die(f"{rel}: degenerate sample ({len(set(vals))} distinct values)")
            counter.update(vals)
            deltas.update(y - x for x, y in zip(vals, vals[1:]))
            sizes.append(len(vals))
    if expected_paths != set(by_path):
        die("index does not match the set of blocks verify accepts")
    total_vals = sum(sizes)
    total_bytes = 4 * total_vals
    top_val, top_n = counter.most_common(1)[0]
    if top_n >= 0.8 * total_vals:
        die(f"degenerate series: value {top_val} fills {top_n}/{total_vals}")
    if len(counter) < 1000:
        die(f"degenerate series: only {len(counter)} distinct values")
    above16 = sum(n for v, n in counter.items() if v > 0xFFFF)
    if above16 < 0.1 * total_vals:
        die(f"hollow 32-bit series: only {above16}/{total_vals} values exceed uint16")
    top_d, top_dn = deltas.most_common(1)[0]
    if top_dn >= 0.95 * sum(deltas.values()):
        die(f"degenerate series: delta {top_d} fills {top_dn}/{sum(deltas.values())}")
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
    ndel = sum(deltas.values())
    print(f"verify_summary=ok samples={len(rows)} dropped={n_dropped} values={total_vals} bytes={total_bytes} "
          f"median_values={med} distinct_values={len(counter)} top_value={top_val} "
          f"top_value_share={top_n / total_vals:.4f} max={max(counter)} distinct_deltas={len(deltas)} "
          f"top_deltas={[(d, round(n / ndel, 4)) for d, n in deltas.most_common(8)]} "
          f"positive_delta_share={sum(n for d, n in deltas.items() if d > 0) / ndel:.4f}")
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
    p = sub.add_parser("check-chunks")
    p.add_argument("recipe_dir")
    p.set_defaults(fn=cmd_check_chunks)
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
