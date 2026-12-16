"""Ethereum mainnet EIP-1559 base fee per gas (wei, uint64), one UTC calendar month per sample.

Source: ethPandaOps Xatu public parquet exports (CC BY 4.0) of the ClickHouse table
default.canonical_execution_block, partitioned in 1000-block chunks:
https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_block/1000/<C>.parquet
(rows C .. C+999, one row group, written by ClickHouse, ZSTD).

Sub-commands (pure stdlib, no network; curl in download.sh does all transfers):
  chunks        print the chunk starts covering the pinned window (months.tsv)
  missing       print the chunks that are not yet accepted locally
  accept        validate freshly fetched <C>.parquet.part files (HTTP status, size, ETag = MD5,
                spot pins, full semantic decode) and promote them to <C>.parquet + <C>.sum
  finalize      check that every chunk is accepted, write chunks.tsv, print the byte total
  build         write samples/<id>/base_fee_per_gas_wei_u64/month_<YYYY-MM>.bin + index + stats
  verify        independent re-derivation (timestamp grouping, footer statistics cross-check)
"""

from __future__ import annotations

import argparse
import array
import datetime
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_execution_block_base_fee_per_gas_wei_u64"
SERIES_ID = "base_fee_per_gas_wei_u64"
LONDON_BLOCK = 12_965_000
LONDON_BASE_FEE = 1_000_000_000  # EIP-1559 INITIAL_BASE_FEE
CHUNK = 1000
TS_LO = int(datetime.datetime(2021, 8, 5, tzinfo=datetime.UTC).timestamp() * 1000)
TS_HI = int(datetime.datetime(2024, 1, 2, tzinfo=datetime.UTC).timestamp() * 1000)
U32 = 1 << 32
U63 = 1 << 63
MIN_TARGET = 10_000_000
# Spot pins recorded during the author-phase probe (2026-12-16): content-length and ETag (= MD5).
SPOT_PINS = {
    12965000: (64470, "132bce6197365f1268b7c1e95ac91d44"),
    15000000: (68243, "a5580b09036451d19e52958ff3d30725"),
    18908000: (59301, "ff4967c3982296f5417e483500e75eff"),
}
# column name -> (physical type, repetition): 0 REQUIRED, 1 OPTIONAL
COLUMNS = {
    "block_date_time": (pq.INT64, 0),
    "block_number": (pq.INT64, 0),
    "base_fee_per_gas": (pq.INT64, 1),
}
EXPECTED_SCHEMA = ["updated_date_time", "block_date_time", "block_number", "block_hash", "author", "gas_used",
                   "extra_data", "extra_data_string", "base_fee_per_gas", "meta_network_id", "meta_network_name"]


def step_ok(prev: int, cur: int) -> bool:
    """EIP-1559 step bound with the protocol's integer slack.

    The step is prev * (gas_used - target) // target // 8 with target = parent_gas_limit // 2.
    For an odd parent gas limit a completely full block has gas_used = 2 * target + 1, so the
    step can exceed prev/8 by prev/(8 * target) (seen on chain, e.g. block 13340850 after the
    full block 13340849 with gas limit 29,970,677). gas_limit is not exported, so we allow
    8*|step| <= prev + prev // MIN_TARGET with a conservative MIN_TARGET of 10M gas (the
    mainnet target was about 15M throughout 2021-08..2023-12).
    """
    return 8 * abs(cur - prev) <= prev + prev // MIN_TARGET


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


# ----------------------------------------------------------------- window --


def read_months(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "months.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        month, first, last, count = line.split("\t")
        first, last, count = int(first), int(last), int(count)
        if last - first + 1 != count:
            die(f"months.tsv: {month} count mismatch")
        out.append((month, first, last))
    for (_, _, l0), (_, f1, _) in zip(out, out[1:]):
        if f1 != l0 + 1:
            die("months.tsv: months are not contiguous")
    if out[0][1] != LONDON_BLOCK:
        die("months.tsv must start at the London fork block")
    return out


def month_bounds_ms(month: str):
    y, m = int(month[:4]), int(month[5:7])
    lo = datetime.datetime(y, m, 1, tzinfo=datetime.UTC)
    hi = datetime.datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=datetime.UTC)
    return int(lo.timestamp() * 1000), int(hi.timestamp() * 1000)


def window_chunks(months):
    first, last = months[0][1], months[-1][2]
    return list(range(first // CHUNK * CHUNK, last // CHUNK * CHUNK + 1, CHUNK))


# ---------------------------------------------------------- chunk decoding --


def decode_chunk(buf: bytes, chunk: int, stats: dict | None = None):
    """Decode one whole 1000-block parquet chunk; returns (block_number, block_date_time_ms, base_fee, footer_cols)."""
    if buf[:4] != pq.MAGIC:
        raise pq.ParquetError("missing leading PAR1 magic")
    ml = pq.footer_length(buf[-8:])
    if ml + 12 > len(buf):
        raise pq.ParquetError("footer longer than file")
    meta = pq.parse_footer(buf[len(buf) - 8 - ml:])
    sch = pq.top_level_schema(meta)
    if list(sch) != EXPECTED_SCHEMA:
        raise pq.ParquetError(f"unexpected schema {list(sch)}")
    rgs = pq.row_groups(meta)
    if len(rgs) != 1 or rgs[0]["num_rows"] != CHUNK or meta[3] != CHUNK:
        raise pq.ParquetError(f"expected one row group of {CHUNK} rows, got {[r['num_rows'] for r in rgs]}")
    cols = rgs[0]["columns"]
    out = {}
    for name, (ptype, rep) in COLUMNS.items():
        el = sch[name]
        if el.get(1) != ptype or el.get(3, 0) != rep:
            raise pq.ParquetError(f"{name}: schema type/repetition changed: {el}")
        c = cols[name]
        if c["codec"] not in (0, 6):
            raise pq.ParquetError(f"{name}: codec {c['codec']}")
        if c["start"] + c["compressed"] > len(buf) - 8 - ml:
            raise pq.ParquetError(f"{name}: column chunk overruns the footer")
        out[name] = pq.read_chunk(buf[c["start"]:c["start"] + c["compressed"]], c, el, stats)
    bn, ts, bf = out["block_number"], out["block_date_time"], out["base_fee_per_gas"]
    if bn != list(range(chunk, chunk + CHUNK)):
        raise pq.ParquetError(f"block_number is not exactly {chunk}..{chunk + CHUNK - 1}")
    return bn, ts, bf, cols


def semantic_check(bn, ts, bf, chunk: int) -> None:
    for i in range(CHUNK):
        if not TS_LO <= ts[i] < TS_HI:
            raise pq.ParquetError(f"block {bn[i]}: block_date_time {ts[i]} outside 2021-08-05..2024-01-02")
        if not 8 <= bf[i] < U63:
            raise pq.ParquetError(f"block {bn[i]}: base_fee_per_gas {bf[i]} outside [8, 2^63)")
        if i and ts[i] <= ts[i - 1]:
            raise pq.ParquetError(f"block {bn[i]}: timestamp not strictly increasing")
        if i and not step_ok(bf[i - 1], bf[i]):
            raise pq.ParquetError(f"block {bn[i]}: base fee step exceeds the EIP-1559 1/8 bound")
    if chunk == LONDON_BLOCK and bf[0] != LONDON_BASE_FEE:
        raise pq.ParquetError(f"London block base fee {bf[0]} != {LONDON_BASE_FEE}")


# ---------------------------------------------------------------- download --


def parse_headers(path: Path):
    """Last HTTP response block of a curl --dump-header file (proxy CONNECT blocks are skipped)."""
    blocks = re.split(r"\r?\n(?=HTTP/)", path.read_bytes().decode("latin-1").strip())
    last = blocks[-1].splitlines()
    status = int(last[0].split()[1]) if last and last[0].startswith("HTTP/") else 0
    hdr = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return status, hdr


def cmd_chunks(a) -> int:
    for c in window_chunks(read_months(Path(a.recipe_dir))):
        print(c)
    return 0


def accepted(d: Path, c: int) -> bool:
    p, s = d / f"{c}.parquet", d / f"{c}.sum"
    if not (p.is_file() and s.is_file()):
        return False
    try:
        size = int(s.read_text().split("\t")[1])
    except (IndexError, ValueError):
        return False
    return p.stat().st_size == size


def cmd_missing(a) -> int:
    d = Path(a.chunks_dir)
    for c in window_chunks(read_months(Path(a.recipe_dir))):
        if not accepted(d, c):
            print(c)
    return 0


def cmd_accept(a) -> int:
    d = Path(a.chunks_dir)
    ok = bad = 0
    for c in map(int, a.chunk):
        part, hdrf = d / f"{c}.parquet.part", d / f"{c}.hdr"
        reason = None
        if not part.is_file() or not hdrf.is_file():
            reason = "no response"
        else:
            status, hdr = parse_headers(hdrf)
            buf = part.read_bytes()
            md5 = hashlib.md5(buf).hexdigest()
            etag = hdr.get("etag", "").strip('"').lower()
            clen = hdr.get("content-length")
            if status != 200:
                reason = f"HTTP {status}"
            elif clen is None or int(clen) != len(buf):
                reason = f"size {len(buf)} != content-length {clen}"
            elif not re.fullmatch(r"[0-9a-f]{32}", etag):
                reason = f"ETag {etag!r} is not a single-part MD5"
            elif md5 != etag:
                reason = f"MD5 {md5} != ETag {etag}"
            elif c in SPOT_PINS and SPOT_PINS[c] != (len(buf), md5):
                die(f"chunk {c}: upstream object changed: size={len(buf)} md5={md5}, pinned {SPOT_PINS[c]}")
            else:
                try:
                    bn, ts, bf, _ = decode_chunk(buf, c)
                    semantic_check(bn, ts, bf, c)
                except pq.ParquetError as e:
                    reason = f"semantic: {e}"
        if reason:
            bad += 1
            print(f"reject chunk {c}: {reason}", file=sys.stderr)
            part.unlink(missing_ok=True)
            continue
        lastmod = hdr.get("last-modified", "")
        tmp = d / f"{c}.sum.tmp"
        tmp.write_text(f"{c}\t{len(buf)}\t{md5}\t{lastmod}\n")
        os.replace(part, d / f"{c}.parquet")
        os.replace(tmp, d / f"{c}.sum")
        hdrf.unlink(missing_ok=True)
        ok += 1
    print(f"accept batch ok={ok} rejected={bad}")
    return 0


def cmd_finalize(a) -> int:
    d = Path(a.chunks_dir)
    chunks = window_chunks(read_months(Path(a.recipe_dir)))
    rows, total = [], 0
    for c in chunks:
        if not accepted(d, c):
            die(f"chunk {c} missing after all retries")
        rows.append((d / f"{c}.sum").read_text().rstrip("\n"))
        total += int(rows[-1].split("\t")[1])
    Path(a.out).write_text("# chunk\tsize_bytes\tmd5\tlast_modified\n" + "\n".join(rows) + "\n")
    print(f"chunks={len(chunks)} bytes={total}")
    return 0


# ------------------------------------------------------------------- build --


def iter_chunks(chunks_dir: Path, chunks, stats=None):
    for c in chunks:
        buf = (chunks_dir / f"{c}.parquet").read_bytes()
        yield c, decode_chunk(buf, c, stats)


def cmd_build(a) -> int:
    recipe = Path(a.recipe_dir)
    months = read_months(recipe)
    chunks_dir = Path(a.downloads) / "chunks"
    data_root = Path(a.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    page_stats: dict = {}
    if months[0][1] % CHUNK:
        die("window must start on a chunk boundary")

    def blocks():
        """Flat (block, ts_ms, fee) stream over the window chunks, semantically checked per chunk."""
        for c, (bn, ts, bf, _) in iter_chunks(chunks_dir, window_chunks(months), page_stats):
            semantic_check(bn, ts, bf, c)
            yield from zip(bn, ts, bf)

    stream = blocks()
    prev = None  # (block, ts, fee) of the last block of the previous month
    rows_out = []
    month_stats = {}
    all_lt32 = 0
    total_vals = 0
    gmin, gmax = None, None
    max_step = 0.0
    for month, first, last in months:
        lo_ms, hi_ms = month_bounds_ms(month)
        blk = []
        for _ in range(last - first + 1):
            try:
                blk.append(next(stream))
            except StopIteration:
                break
        if not blk or blk[0][0] != first or blk[-1][0] != last or len(blk) != last - first + 1:
            die(f"{month}: realized blocks {blk[0][0] if blk else None}..{blk[-1][0] if blk else None} "
                f"differ from pinned {first}..{last}")
        for i, (b, t, f) in enumerate(blk):
            if i and b != blk[i - 1][0] + 1:
                die(f"{month}: block gap/duplicate at {b}")
            if i and not step_ok(blk[i - 1][2], f):
                die(f"{month}: EIP-1559 1/8 step bound violated at block {b}")
            if not lo_ms <= t < hi_ms:
                die(f"{month}: block {b} timestamp {t} outside the month")
        if prev is not None:
            if prev[0] + 1 != first or prev[1] >= lo_ms:
                die(f"{month}: previous block {prev[0]} ts {prev[1]} does not end the previous month")
            if not step_ok(prev[2], blk[0][2]):
                die(f"{month}: EIP-1559 bound violated across the month boundary")
        prev = blk[-1]
        fees = array.array("Q", (f for _, _, f in blk))
        if sys.byteorder != "little":
            fees.byteswap()
        data = fees.tobytes()
        name = f"month_{month}.bin"
        (out_dir / name).write_bytes(data)
        vals = [f for _, _, f in blk]
        lt32 = sum(1 for v in vals if v < U32)
        steps = max(abs(vals[i] / vals[i - 1] - 1) for i in range(1, len(vals)))
        max_step = max(max_step, steps)
        all_lt32 += lt32
        total_vals += len(vals)
        gmin = min(vals) if gmin is None else min(gmin, min(vals))
        gmax = max(vals) if gmax is None else max(gmax, max(vals))
        rec = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": len(vals),
            "month": month, "first_block": first, "last_block": last,
            "first_block_time_ms": blk[0][1], "last_block_time_ms": blk[-1][1],
            "min": min(vals), "max": max(vals), "values_below_2_32": lt32,
            "distinct_values": len(set(vals)), "sha256": hashlib.sha256(data).hexdigest(),
        }
        rows_out.append(rec)
        month_stats[month] = {"blocks": len(vals), "min": min(vals), "max": max(vals), "below_2_32": lt32,
                              "max_abs_rel_step": round(steps, 6)}
        print(f"{month} blocks={len(vals)} min={min(vals)} max={max(vals)} below_2^32={lt32}", flush=True)
    # trailing blocks of the last chunk belong to 2024-01 and are discarded
    tail = list(stream)
    if any(t < month_bounds_ms(months[-1][0])[1] for _, t, _ in tail):
        die("blocks after the window carry timestamps inside the window")
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "months": month_stats, "sample_count": len(rows_out),
               "total_values": total_vals, "total_size_bytes": total_bytes, "min": gmin, "max": gmax,
               "values_below_2_32": all_lt32, "share_below_2_32": round(all_lt32 / total_vals, 6),
               "max_abs_rel_step": max_step, "discarded_tail_blocks_2024": len(tail), "pages": page_stats}
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build_summary samples={len(rows_out)} values={total_vals} bytes={total_bytes} min={gmin} max={gmax} "
          f"share_below_2^32={all_lt32 / total_vals:.4f} max_abs_rel_step={max_step:.6f} "
          f"discarded_2024_tail={len(tail)} pages={page_stats}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def cmd_verify(a) -> int:
    """Independent path: group every decoded block by the UTC month of its own timestamp
    (not by the pinned block ranges), cross-check each chunk against its footer statistics,
    then compare months, bytes, index fields and manifest totals."""
    recipe = Path(a.recipe_dir)
    months = read_months(recipe)
    pinned = {m: (f, l) for m, f, l in months}
    chunks_dir = Path(a.downloads) / "chunks"
    data_root = Path(a.data_root)
    last_month = months[-1][0]
    win_end = month_bounds_ms(last_month)[1]
    derived = {}  # month -> [first, last, array('Q')]
    prev_b = prev_t = prev_f = None
    for c in window_chunks(months):
        buf = (chunks_dir / f"{c}.parquet").read_bytes()
        bn, ts, bf, cols = decode_chunk(buf, c)
        fc = cols["base_fee_per_gas"]
        if (struct.unpack("<q", fc["stat_min"])[0], struct.unpack("<q", fc["stat_max"])[0]) != (min(bf), max(bf)):
            die(f"chunk {c}: decoded base fee min/max differ from footer statistics")
        if fc["null_count"] not in (None, 0):
            die(f"chunk {c}: null_count {fc['null_count']}")
        for b, t, f in zip(bn, ts, bf):
            if t >= win_end:
                continue
            if prev_b is not None:
                if b != prev_b + 1 or t <= prev_t:
                    die(f"block {b}: not contiguous / timestamp not increasing")
                if not step_ok(prev_f, f):
                    die(f"block {b}: EIP-1559 1/8 step bound violated ({prev_f} -> {f})")
            if f <= 7:
                die(f"block {b}: base fee {f} <= 7 wei")
            m = datetime.datetime.fromtimestamp(t / 1000, datetime.UTC).strftime("%Y-%m")
            ent = derived.get(m)
            if ent is None:
                ent = derived[m] = [b, b, array.array("Q")]
            ent[1] = b
            ent[2].append(f)
            prev_b, prev_t, prev_f = b, t, f
    if list(derived) != [m for m, _, _ in months]:
        die(f"derived months {list(derived)} differ from months.tsv")
    rows = [json.loads(x) for x in Path(a.index).read_text().splitlines() if x.strip()]
    by_month = {r["month"]: r for r in rows}
    if len(rows) != len(months) or set(by_month) != set(derived):
        die("index rows do not match the derived months")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    files = sorted(p.name for p in out_dir.glob("*"))
    if files != sorted(f"month_{m}.bin" for m in derived):
        die("samples directory holds unexpected files")
    total_bytes = total_vals = lt32 = 0
    gmin, gmax = None, None
    for m, (first, last, arr) in derived.items():
        if (first, last) != pinned[m]:
            die(f"{m}: derived block range {first}..{last} != pinned {pinned[m]}")
        if len(arr) != last - first + 1:
            die(f"{m}: value count mismatch")
        if sys.byteorder != "little":
            arr.byteswap()
        data = arr.tobytes()
        if sys.byteorder != "little":
            arr.byteswap()
        r = by_month[m]
        path = data_root / r["sample_path"]
        disk = path.read_bytes()
        if disk != data:
            die(f"{m}: sample bytes differ from the re-derivation")
        vals = arr.tolist()
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
               "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
               "value_count": len(vals), "first_block": first, "last_block": last, "min": min(vals),
               "max": max(vals), "values_below_2_32": sum(1 for v in vals if v < U32),
               "distinct_values": len(set(vals)), "sha256": hashlib.sha256(data).hexdigest(),
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/month_{m}.bin"}
        for k, v in exp.items():
            if r.get(k) != v:
                die(f"{m}: index field {k}={r.get(k)!r}, expected {v!r}")
        if min(vals) == max(vals):
            die(f"{m}: constant sample")
        if len(set(vals)) < 1000 or len(vals) < 1000:
            die(f"{m}: degenerate sample ({len(set(vals))} distinct of {len(vals)})")
        total_bytes += len(data)
        total_vals += len(vals)
        lt32 += exp["values_below_2_32"]
        gmin = min(vals) if gmin is None else min(gmin, min(vals))
        gmax = max(vals) if gmax is None else max(gmax, max(vals))
    if total_vals < 10_000 and total_bytes < 100_000:
        die("below the repository floor (10,000 values or 100 KB)")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
            f"realized {len(rows)} / {total_bytes}")
    st = json.loads(Path(a.stats).read_text())
    if st["total_values"] != total_vals or st["values_below_2_32"] != lt32:
        die("ingest_stats.json differs from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} values={total_vals} bytes={total_bytes} min={gmin} max={gmax} "
          f"share_below_2^32={lt32 / total_vals:.4f} (EIP-1559 1/8 step bound, contiguity, footer statistics, "
          f"timestamp month grouping all checked)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("chunks")
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("missing")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--chunks-dir", required=True)
    p = sub.add_parser("accept")
    p.add_argument("--chunks-dir", required=True)
    p.add_argument("chunk", nargs="+")
    p = sub.add_parser("finalize")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--chunks-dir", required=True)
    p.add_argument("--out", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
    a = ap.parse_args()
    return {"chunks": cmd_chunks, "missing": cmd_missing, "accept": cmd_accept, "finalize": cmd_finalize,
            "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
