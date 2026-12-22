"""Decode, build and verify solarchive_solana_tx_account_pre_balance_lamports_u64.

Commands (all local, no network):
  plan        --files F --chunks C --downloads D --day DAY
              print "<stem>\t<dest>\t<start>\t<end>\t<length>" for every pinned chunk
  check-day   --files F --chunks C --downloads D --day DAY
              footer cross-check + full decode/validation of one downloaded day
  build       ... write samples, samples.jsonl, ingest stats
  verify      ... independently re-derive every sample and check index/manifest

Missing-value policy (identical in build, check-day and verify):
  * a transaction row whose balance_changes list is null (def 0) or empty
    (def 1) contributes no value
  * a list element that is null (def 2) or whose `before` is null (def 3) is
    fatal: a referenced account without a pre-balance is not expected
  * every present value must be a non-negative DECIMAL(38,9) whose unscaled
    integer is an exact multiple of 10^9 and whose quotient fits in uint64;
    anything else is fatal
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import solpq  # noqa: E402

DATASET_ID = "solarchive_solana_tx_account_pre_balance_lamports_u64"
SERIES_ID = "account_pre_balance_lamports_u64"
PATH = ("balance_changes", "list", "element", "before")
WIDTH = 16
MAX_REP, MAX_DEF = 1, 4
SCALE = 10**9
U64 = 1 << 64
CAP = 1_000_000_000
FILL_MAX = 0.80
LITTLE = sys.byteorder == "little"


class RecipeError(RuntimeError):
    pass


# ------------------------------------------------------------ resources ----


def load_files(path):
    out = []
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            out.append(
                {
                    "day": f[0],
                    "stem": f[1],
                    "size": int(f[2]),
                    "sha256": f[3],
                    "etag": f[4],
                    "footer_len": int(f[5]),
                    "footer_sha256": f[6],
                    "num_rows": int(f[7]),
                    "num_row_groups": int(f[8]),
                    "slots": int(f[9]),
                    "chunk_bytes": int(f[10]),
                }
            )
    return out


def load_chunks(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            out.setdefault((f[0], f[1]), []).append(
                {
                    "rg": int(f[2]),
                    "start": int(f[3]),
                    "length": int(f[4]),
                    "num_values": int(f[5]),
                    "num_rows": int(f[6]),
                    "uncompressed": int(f[7]),
                }
            )
    return out


def days_of(files):
    seen = []
    for f in files:
        if f["day"] not in seen:
            seen.append(f["day"])
    return seen


def chunk_path(downloads, day, stem, rg):
    return os.path.join(downloads, day, f"{stem}.rg{rg:02d}.bin")


def footer_path(downloads, day, stem):
    return os.path.join(downloads, day, f"{stem}.footer.bin")


def day_plan(files, chunks, downloads, day):
    """Cross-check the pinned chunk table against the local footer of every
    part file of `day`; return [(file_row, [(chunk_row, footer_info)])]."""
    plan = []
    for f in files:
        if f["day"] != day:
            continue
        fp = footer_path(downloads, day, f["stem"])
        tail = open(fp, "rb").read()
        if len(tail) != f["footer_len"] + 8:
            raise RecipeError(f"{fp}: {len(tail)} bytes, expected {f['footer_len'] + 8}")
        if hashlib.sha256(tail).hexdigest() != f["footer_sha256"]:
            raise RecipeError(f"{fp}: sha256 differs from pinned footer")
        meta = solpq.read_footer(tail)
        el, rep, dfn = solpq.leaf_info(meta, PATH)
        if (el.get(1), el.get(2), el.get(6), el.get(7), el.get(8), rep, dfn) != (7, WIDTH, 5, 9, 38, MAX_REP, MAX_DEF):
            raise RecipeError(f"{fp}: unexpected schema for {'.'.join(PATH)}: {el} rep={rep} def={dfn}")
        if meta[3] != f["num_rows"]:
            raise RecipeError(f"{fp}: num_rows {meta[3]} != pinned {f['num_rows']}")
        info = solpq.column_chunks(meta, PATH)
        pinned = chunks.get((day, f["stem"]), [])
        if len(info) != f["num_row_groups"] or len(pinned) != len(info):
            raise RecipeError(f"{day}/{f['stem']}: row group count mismatch")
        pairs = []
        for (nrows, ci), cr in zip(info, pinned):
            want = (cr["start"], cr["length"], cr["num_values"], cr["num_rows"], cr["uncompressed"])
            got = (ci["start"], ci["length"], ci["num_values"], nrows, ci["uncompressed"])
            if want != got:
                raise RecipeError(f"{day}/{f['stem']} rg{cr['rg']}: footer {got} != pinned {want}")
            if ci["start"] + ci["length"] > f["size"] - f["footer_len"] - 8:
                raise RecipeError(f"{day}/{f['stem']} rg{cr['rg']}: chunk overlaps footer")
            pairs.append((cr, ci))
        if sum(c["num_values"] for c, _ in pairs) != f["slots"]:
            raise RecipeError(f"{day}/{f['stem']}: slot total mismatch")
        plan.append((f, pairs))
    if not plan:
        raise RecipeError(f"day {day} not pinned")
    return plan


def decode_chunk(downloads, day, f, cr, ci, stats):
    """Decode one chunk, apply the level policy; return (raw 16-byte values,
    n_null_or_empty_lists)."""
    p = chunk_path(downloads, day, f["stem"], cr["rg"])
    buf = open(p, "rb").read()
    reps, defs, vals = solpq.decode_flba_chunk(buf, ci, WIDTH, MAX_REP, MAX_DEF, stats)
    if reps.count(0) != cr["num_rows"]:
        raise RecipeError(f"{p}: {reps.count(0)} record starts (rep 0) != num_rows {cr['num_rows']}")
    if reps and reps[0] != 0:
        raise RecipeError(f"{p}: first repetition level is not 0")
    bad = defs.count(2) + defs.count(3)
    if bad:
        raise RecipeError(f"{p}: {bad} null list elements / null before values (fatal by policy)")
    empty = defs.count(0) + defs.count(1)
    present = defs.count(MAX_DEF)
    if present + empty != len(defs) or present * WIDTH != len(vals):
        raise RecipeError(f"{p}: level / value count inconsistency")
    # a null/empty list must be the whole record: its slot must start a record
    if empty:
        for i, d in enumerate(defs):
            if d < 2 and reps[i] != 0:
                raise RecipeError(f"{p}: null/empty-list level inside a list")
    return vals, empty


def to_lamports_build(vals: bytes) -> array:
    """Build path: big-endian signed 128-bit integer via int.from_bytes."""
    out = array("Q")
    app = out.append
    for i in range(0, len(vals), WIDTH):
        x = int.from_bytes(vals[i : i + WIDTH], "big", signed=True)
        if x < 0:
            raise RecipeError(f"negative balance {x}")
        q, r = divmod(x, SCALE)
        if r:
            raise RecipeError(f"balance {x} is not an integer number of lamports")
        if q >= U64:
            raise RecipeError(f"balance {q} does not fit in uint64")
        app(q)
    return out


def to_lamports_verify(vals: bytes) -> array:
    """Verify path: independent (signed hi, unsigned lo) 64-bit word split."""
    out = array("Q")
    app = out.append
    for hi, lo in struct.iter_unpack(">qQ", vals):
        if hi < 0:
            raise RecipeError("negative balance (sign word)")
        x = (hi << 64) | lo
        if x % SCALE:
            raise RecipeError(f"balance {x} is not an integer number of lamports")
        q = x // SCALE
        if q >> 64:
            raise RecipeError(f"balance {q} does not fit in uint64")
        app(q)
    return out


def le_bytes(a: array) -> bytes:
    if not LITTLE:
        a = array("Q", a)
        a.byteswap()
    return a.tobytes()


def iter_day(files, chunks, downloads, day, convert, stats):
    for f, pairs in day_plan(files, chunks, downloads, day):
        for cr, ci in pairs:
            vals, empty = decode_chunk(downloads, day, f, cr, ci, stats)
            stats["records"] = stats.get("records", 0) + cr["num_rows"]
            stats["null_or_empty_lists"] = stats.get("null_or_empty_lists", 0) + empty
            yield convert(vals)


def sample_rel(day):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{day}.bin"


# --------------------------------------------------------------- commands ----


def cmd_plan(a):
    files, chunks = load_files(a.files), load_chunks(a.chunks)
    for f in files:
        if f["day"] != a.day:
            continue
        for cr in chunks[(a.day, f["stem"])]:
            print(f"{f['stem']}\t{chunk_path(a.downloads, a.day, f['stem'], cr['rg'])}\t{cr['start']}\t{cr['start'] + cr['length'] - 1}\t{cr['length']}")


def cmd_check_day(a):
    files, chunks = load_files(a.files), load_chunks(a.chunks)
    stats = {}
    n = 0
    vmax = 0
    for arr in iter_day(files, chunks, a.downloads, a.day, to_lamports_build, stats):
        n += len(arr)
        if arr:
            vmax = max(vmax, max(arr))
    if n == 0:
        raise RecipeError(f"{a.day}: no values")
    print(f"check_day {a.day} values={n} records={stats['records']} null_or_empty_lists={stats['null_or_empty_lists']} max={vmax} pages={ {k: v for k, v in stats.items() if k.startswith(('page', 'enc'))} }")


def index_row(day, nbytes, count, vmin, vmax, sha, records, empty, files):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(day),
        "numeric_kind": "uint",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": nbytes,
        "value_count": count,
        "min": vmin,
        "max": vmax,
        "sha256": sha,
        "utc_day": day,
        "transactions": records,
        "transactions_without_balance_changes": empty,
        "source_files": [f"txs/{day}/{f['stem']}.parquet" for f in files if f["day"] == day],
    }


def manifest_series(path):
    m = tomllib.load(open(path, "rb"))
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise RecipeError(f"manifest lacks series {SERIES_ID}")


def cmd_build(a):
    files, chunks = load_files(a.files), load_chunks(a.chunks)
    out_dir = os.path.join(a.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    keep = set()
    rows = []
    allstats = {}
    total = 0
    for day in days_of(files):
        stats = {}
        rel = sample_rel(day)
        dest = os.path.join(a.data_root, rel)
        keep.add(os.path.basename(dest))
        h = hashlib.sha256()
        n = 0
        vmin, vmax = None, None
        with open(dest + ".part", "wb") as fo:
            for arr in iter_day(files, chunks, a.downloads, day, to_lamports_build, stats):
                if not arr:
                    continue
                b = le_bytes(arr)
                fo.write(b)
                h.update(b)
                n += len(arr)
                lo, hi = min(arr), max(arr)
                vmin = lo if vmin is None else min(vmin, lo)
                vmax = hi if vmax is None else max(vmax, hi)
        os.replace(dest + ".part", dest)
        if n < 1000:
            raise RecipeError(f"{day}: only {n} values")
        nbytes = os.path.getsize(dest)
        total += nbytes
        rows.append(index_row(day, nbytes, n, vmin, vmax, h.hexdigest(), stats["records"], stats["null_or_empty_lists"], files))
        allstats[day] = stats
        print(f"sample {day} values={n} bytes={nbytes} min={vmin} max={vmax} records={stats['records']} null_or_empty_lists={stats['null_or_empty_lists']}")
    if total > CAP:
        raise RecipeError(f"primary output {total} exceeds {CAP}")
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    with open(a.index + ".part", "w") as fo:
        for r in rows:
            fo.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".part", a.index)
    with open(a.stats, "w") as fo:
        json.dump({"per_day": allstats, "samples": len(rows), "values": sum(r["value_count"] for r in rows), "bytes": total}, fo, indent=1, sort_keys=True)
    s = manifest_series(a.manifest)
    print(f"build total samples={len(rows)} values={sum(r['value_count'] for r in rows)} bytes={total}")
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total:
        print(f"WARNING: manifest sample_count/total_size_bytes ({s.get('sample_count')}/{s.get('total_size_bytes')}) != realized ({len(rows)}/{total})")


def cmd_verify(a):
    files, chunks = load_files(a.files), load_chunks(a.chunks)
    rows = [json.loads(l) for l in open(a.index) if l.strip()]
    days = days_of(files)
    if [r.get("utc_day") for r in rows] != days:
        raise RecipeError(f"index days {[r.get('utc_day') for r in rows]} != pinned {days}")
    out_dir = os.path.join(a.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    if sorted(os.listdir(out_dir)) != sorted(f"{d}.bin" for d in days):
        raise RecipeError(f"unexpected files in {out_dir}")
    total = 0
    counts = []
    for r, day in zip(rows, days):
        stats = {}
        expect = array("Q")
        for arr in iter_day(files, chunks, a.downloads, day, to_lamports_verify, stats):
            expect.extend(arr)
        n = len(expect)
        dest = os.path.join(a.data_root, r["sample_path"])
        got = array("Q")
        with open(dest, "rb") as fh:
            got.frombytes(fh.read())
        if not LITTLE:
            got.byteswap()
        if got != expect:
            raise RecipeError(f"{day}: sample bytes differ from independent re-derivation")
        raw = memoryview(expect).cast("B") if LITTLE else le_bytes(expect)
        want = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_rel(day),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "min": min(expect),
            "max": max(expect),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "transactions": stats["records"],
            "transactions_without_balance_changes": stats["null_or_empty_lists"],
        }
        for k, v in want.items():
            if r.get(k) != v:
                raise RecipeError(f"{day}: index field {k}={r.get(k)!r}, expected {v!r}")
        pinned_slots = sum(f["slots"] for f in files if f["day"] == day)
        if n + stats["null_or_empty_lists"] != pinned_slots:
            raise RecipeError(f"{day}: values {n} + empty lists {stats['null_or_empty_lists']} != footer slots {pinned_slots}")
        c = Counter(expect)
        top_v, top_n = c.most_common(1)[0]
        share = top_n / n
        if len(c) < 1000:
            raise RecipeError(f"{day}: only {len(c)} distinct values (degenerate)")
        if share >= FILL_MAX:
            raise RecipeError(f"{day}: value {top_v} fills {share:.1%} of the sample")
        big = sum(1 for x in expect if x >> 32)
        if not big:
            raise RecipeError(f"{day}: no value uses the upper 32 bits (hollow u64)")
        print(f"verify {day} values={n} distinct={len(c)} top={top_v}:{share:.3f} above_2^32={big / n:.3f} min={want['min']} max={want['max']} ok")
        total += len(raw)
        counts.append(n)
        del c, expect, got, raw
    if total > CAP:
        raise RecipeError(f"primary bytes {total} exceed {CAP}")
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if sum(counts) < 10_000 or median < 1000:
        raise RecipeError("acceptance floor not met")
    s = manifest_series(a.manifest)
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total:
        raise RecipeError(f"manifest sample_count/total_size_bytes ({s.get('sample_count')}/{s.get('total_size_bytes')}) != realized ({len(rows)}/{total})")
    if s.get("numeric_kind") != "uint" or s.get("bit_width") != 64 or s.get("endianness") != "little":
        raise RecipeError("manifest series type disagrees with output")
    print(f"verify total samples={len(rows)} values={sum(counts)} bytes={total} median_values={median} ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "check-day", "build", "verify"])
    ap.add_argument("--files", required=True)
    ap.add_argument("--chunks", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--day")
    ap.add_argument("--data-root")
    ap.add_argument("--index")
    ap.add_argument("--stats")
    ap.add_argument("--manifest")
    a = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-day": cmd_check_day, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    except (RecipeError, solpq.ParquetError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
