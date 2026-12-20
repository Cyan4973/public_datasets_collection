"""Xatu canonical_beacon_block_withdrawal -> per-UTC-day uint64 withdrawal amounts (gwei).

Pure standard library (Python >= 3.14 for compression.zstd). No network: curl in the shell
scripts fetches bytes, this module only validates and decodes what curl wrote.

Subcommands
  days                          list the 366 UTC days of 2024 as "<day>\t<YYYY/M/D>"
  pin        (discover.sh)      parse fetched tails + headers -> days.tsv
  tail-ranges (download.sh)     curl config entries for the footers still missing
  accept-tails (download.sh)    validate fetched tails against days.tsv, keep the exact footer
  chunk-ranges (download.sh)    curl config entries for the column chunks still missing
  accept-days (download.sh)     validate + fully decode fetched column chunks of whole days
  finalize   (download.sh)      write downloads/<id>/days_realized.tsv
  build / verify
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_beacon_withdrawal_amount_gwei_u64"
SERIES_ID = "withdrawal_amount_gwei_u64"
BASE_URL = "https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal"
YEAR = 2024
GENESIS_TIME = 1606824023  # mainnet beacon genesis (2020-12-01 12:00:23 UTC)
SECONDS_PER_SLOT = 12
SLOTS_PER_DAY = 7200
MAX_WITHDRAWALS_PER_PAYLOAD = 16
COLUMNS = ("slot", "withdrawal_index", "withdrawal_amount")
COLUMN_TYPES = {"slot": (pq.INT32, None), "withdrawal_index": (pq.INT32, None), "withdrawal_amount": (pq.FLBA, 16)}
DAYS_TSV_FIELDS = ["day", "path", "size", "etag", "last_modified", "num_rows", "row_groups", "footer_len",
                   "slot_min", "slot_max", "windex_min", "windex_max"]
U32 = 0xFFFFFFFF


class RecipeError(RuntimeError):
    pass


# ----------------------------------------------------------------- helpers --


def u128_to_u64(b: bytes) -> int:
    """ClickHouse UInt128 (16 bytes little-endian) -> int; the high 8 bytes must be zero."""
    if len(b) != 16:
        raise ValueError(f"UInt128 value has {len(b)} bytes, expected 16")
    if any(b[8:]):
        raise ValueError(f"UInt128 value {b.hex()} does not fit uint64 (non-zero high bytes)")
    return int.from_bytes(b[:8], "little")


def all_days():
    d = dt.date(YEAR, 1, 1)
    out = []
    while d.year == YEAR:
        out.append(d)
        d += dt.timedelta(days=1)
    return out


def day_path(d: dt.date) -> str:
    return f"{d.year}/{d.month}/{d.day}"  # non-zero-padded: zero-padded paths are 404


def day_slot_range(d: dt.date):
    """[first, end) slots whose slot start time falls in UTC day d."""
    t0 = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
    t1 = t0 + 86400
    s0 = -(-(t0 - GENESIS_TIME) // SECONDS_PER_SLOT)
    s1 = -(-(t1 - GENESIS_TIME) // SECONDS_PER_SLOT)
    return s0, s1


def read_days_tsv(recipe_dir: Path):
    rows = []
    for line in (recipe_dir / "days.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.split("\t")
        if f[0] == "day":
            continue
        r = dict(zip(DAYS_TSV_FIELDS, f))
        for k in ("size", "num_rows", "row_groups", "footer_len", "slot_min", "slot_max", "windex_min", "windex_max"):
            r[k] = int(r[k])
        rows.append(r)
    if [r["day"] for r in rows] != [d.isoformat() for d in all_days()]:
        raise RecipeError("days.tsv must list every UTC day of 2024 in order")
    return rows


def parse_headers(path: Path):
    """Last HTTP response in a curl --dump-header file -> (status, {lower-name: value})."""
    text = path.read_text(errors="replace")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    status, hdr = None, {}
    for b in blocks:
        lines = b.strip().splitlines()
        if not lines[0].startswith("HTTP/"):
            continue
        st = int(lines[0].split()[1])
        if st == 200 and "connection established" in lines[0].lower():
            continue  # proxy CONNECT response
        status, hdr = st, {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
    return status, hdr


def content_range(hdr):
    m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", hdr.get("content-range", ""))
    if not m:
        raise RecipeError(f"bad Content-Range {hdr.get('content-range')!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def etag_of(hdr):
    return hdr.get("etag", "").strip('"')


def footer_info(footer: bytes):
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    for name in COLUMNS:
        if name not in sch:
            raise RecipeError(f"column {name} missing from schema")
        ptype, width = COLUMN_TYPES[name]
        el = sch[name]
        if el.get(1) != ptype or el.get(3, 0) != 0 or (width and el.get(2) != width):
            raise RecipeError(f"column {name}: unexpected schema element {el}")
    rgs = pq.row_groups(meta)
    if not rgs:
        raise RecipeError("no row groups")
    total = 0
    for rg in rgs:
        for name in COLUMNS:
            c = rg["columns"].get(name)
            if c is None or c["num_values"] != rg["num_rows"] or c["codec"] not in (0, 6):
                raise RecipeError(f"column chunk {name} missing or inconsistent")
        total += rg["num_rows"]
    if total != meta[3]:
        raise RecipeError("row group rows do not add up to num_rows")

    def stat_u32(name, key):
        vals = []
        for rg in rgs:
            v = rg["columns"][name][key]
            if v is None or len(v) != 4:
                raise RecipeError(f"{name}: missing {key} statistics")
            vals.append(int.from_bytes(v, "little"))
        return vals

    return {
        "meta": meta, "schema": sch, "row_groups": rgs, "num_rows": total,
        "slot_min": min(stat_u32("slot", "stat_min")), "slot_max": max(stat_u32("slot", "stat_max")),
        "windex_min": min(stat_u32("withdrawal_index", "stat_min")),
        "windex_max": max(stat_u32("withdrawal_index", "stat_max")),
    }


def chunk_name(day: str, k: int, col: str) -> str:
    return f"{day}.rg{k}.{col}.chunk"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


# ------------------------------------------------------------ day decoding --


def decode_day(dl: Path, pin: dict, order: str = "index"):
    """Decode the three projected columns of one day and return (amounts, info).

    order='index': sort rows by withdrawal_index (build).
    order='slot'  : stable sort by slot, then by withdrawal_index within each slot (verify).
    """
    day = pin["day"]
    footer = (dl / f"{day}.footer").read_bytes()
    fi = footer_info(footer)
    for k in ("num_rows", "slot_min", "slot_max", "windex_min", "windex_max"):
        if fi[k] != pin[k]:
            raise RecipeError(f"{day}: footer {k}={fi[k]} differs from days.tsv {pin[k]}")
    if len(fi["row_groups"]) != pin["row_groups"]:
        raise RecipeError(f"{day}: row group count differs from days.tsv")
    slots, widx, raw = [], [], []
    page_stats: dict = {}
    amt_stat_min = amt_stat_max = None
    for k, rg in enumerate(fi["row_groups"]):
        for name in COLUMNS:
            col = rg["columns"][name]
            buf = (dl / chunk_name(day, k, name)).read_bytes()
            vals = pq.read_chunk(buf, col, fi["schema"][name], page_stats)
            if name == "slot":
                slots.extend(v & U32 for v in vals)
            elif name == "withdrawal_index":
                widx.extend(v & U32 for v in vals)
            else:
                raw.extend(vals)
                lo, hi = col["stat_min"], col["stat_max"]
                if lo is not None:
                    amt_stat_min = lo if amt_stat_min is None else min(amt_stat_min, lo)
                    amt_stat_max = hi if amt_stat_max is None else max(amt_stat_max, hi)
    n = len(raw)
    if not (len(slots) == len(widx) == n == pin["num_rows"]):
        raise RecipeError(f"{day}: column lengths differ")
    # footer FLBA statistics are unsigned-lexicographic over the raw 16 bytes
    if amt_stat_min is not None and (min(raw) != amt_stat_min or max(raw) != amt_stat_max):
        raise RecipeError(f"{day}: decoded withdrawal_amount bytes disagree with footer statistics")
    amounts_in = []
    for v in raw:
        try:
            amounts_in.append(u128_to_u64(v))
        except ValueError as e:
            raise RecipeError(f"{day}: {e}") from None
    s0, s1 = day_slot_range(dt.date.fromisoformat(day))
    if min(slots) < s0 or max(slots) >= s1:
        raise RecipeError(f"{day}: slots {min(slots)}..{max(slots)} outside the UTC day [{s0}, {s1})")
    rows = list(zip(widx, slots, amounts_in))
    if order == "index":
        rows.sort()
    else:
        by_slot = collections.defaultdict(list)
        for r in rows:
            by_slot[r[1]].append(r)
        rows = []
        for s in sorted(by_slot):
            rows.extend(sorted(by_slot[s], key=lambda r: r[0]))
    # exact duplicate rows (same index, slot, amount) are dropped; conflicting duplicates are fatal
    dedup, dup_exact = [], 0
    for r in rows:
        if dedup and dedup[-1][0] == r[0]:
            if dedup[-1] != r:
                raise RecipeError(f"{day}: conflicting rows for withdrawal_index {r[0]}")
            dup_exact += 1
            continue
        dedup.append(r)
    rows = dedup
    gaps = []
    for a, b in zip(rows, rows[1:]):
        if b[0] <= a[0]:
            raise RecipeError(f"{day}: withdrawal_index not strictly increasing in (slot, index) order")
        if b[1] < a[1]:
            raise RecipeError(f"{day}: slot decreases along withdrawal_index")
        if b[0] != a[0] + 1:
            gaps.append([a[0], b[0], a[1], b[1]])
    per_slot = collections.Counter(r[1] for r in rows)
    if max(per_slot.values()) > MAX_WITHDRAWALS_PER_PAYLOAD:
        raise RecipeError(f"{day}: a block carries more than {MAX_WITHDRAWALS_PER_PAYLOAD} withdrawals")
    amounts = [r[2] for r in rows]
    if min(amounts) <= 0:
        raise RecipeError(f"{day}: zero withdrawal amount (spec requires balance > 0)")
    info = {
        "day": day,
        "rows_in": n,
        "duplicates_dropped": dup_exact,
        "values": len(amounts),
        "windex_first": rows[0][0],
        "windex_last": rows[-1][0],
        "index_gaps": gaps,
        "slots_in_day": s1 - s0,
        "blocks": len(per_slot),
        "blocks_full_16": sum(1 for c in per_slot.values() if c == MAX_WITHDRAWALS_PER_PAYLOAD),
        "block_count_hist": dict(sorted(collections.Counter(per_slot.values()).items())),
        "slots_without_withdrawals": (s1 - s0) - len(per_slot),
        "min": min(amounts),
        "max": max(amounts),
        "ge_2_32": sum(1 for a in amounts if a >= 1 << 32),
        "distinct": len(set(amounts)),
        "page_stats": page_stats,
    }
    return amounts, info


# -------------------------------------------------------------- discovery --


def cmd_days(args):
    for d in all_days():
        print(f"{d.isoformat()}\t{day_path(d)}")
    return 0


def cmd_pin(args):
    tails = Path(args.tails)
    out_rows = []
    for d in all_days():
        day = d.isoformat()
        status, hdr = parse_headers(tails / f"{day}.hdr")
        if status != 206:
            raise RecipeError(f"{day}: HTTP {status}")
        start, end, size = content_range(hdr)
        blob = (tails / f"{day}.tail").read_bytes()
        if len(blob) != end - start + 1 or end != size - 1:
            raise RecipeError(f"{day}: tail length mismatch")
        ml = pq.footer_length(blob[-8:])
        if ml + 8 > len(blob):
            raise RecipeError(f"{day}: footer ({ml} B) longer than the fetched tail; increase TAIL_BYTES")
        fi = footer_info(blob[-8 - ml:])
        out_rows.append([day, day_path(d), size, etag_of(hdr), hdr.get("last-modified", ""), fi["num_rows"],
                         len(fi["row_groups"]), ml, fi["slot_min"], fi["slot_max"], fi["windex_min"], fi["windex_max"]])
    with open(args.out, "w") as f:
        f.write("# Pinned 2024 daily files of Xatu mainnet canonical_beacon_block_withdrawal (discover.sh).\n")
        f.write("# size/etag/last_modified from the range responses (ETag = MD5 of the whole object);\n")
        f.write("# num_rows, row_groups, footer_len and the slot / withdrawal_index min/max from the parquet footer.\n")
        f.write("\t".join(DAYS_TSV_FIELDS) + "\n")
        for r in out_rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    tot = sum(r[2] for r in out_rows)
    rows = sum(r[5] for r in out_rows)
    contiguous = sum(1 for r in out_rows if r[11] - r[10] + 1 == r[5])
    print(f"pinned {len(out_rows)} days, {tot} object bytes, {rows} rows, "
          f"{contiguous} days with windex_max-windex_min+1 == num_rows, "
          f"row_groups={collections.Counter(r[6] for r in out_rows)}")
    prev = None
    for r in out_rows:
        if prev is not None and r[10] != prev[11] + 1:
            print(f"cross-day index jump {prev[0]} -> {r[0]}: {prev[11]} -> {r[10]}")
        prev = r
    return 0


# --------------------------------------------------------------- download --


def curl_entry(url, out, hdr, rng, ua):
    return (f'url = "{url}"\noutput = "{out}"\ndump-header = "{hdr}"\nrange = "{rng}"\n'
            f'user-agent = "{ua}"\nsilent\nshow-error\nfail\nlocation\nmax-filesize = 8000000\n'
            "speed-limit = 1024\nspeed-time = 120\nretry = 4\nretry-delay = 5\nretry-all-errors\n")


def cmd_tail_ranges(args):
    dl = Path(args.dl)
    entries = []
    for p in read_days_tsv(Path(args.recipe_dir)):
        day = p["day"]
        if (dl / f"{day}.footer").exists():
            continue
        n = p["footer_len"] + 8
        entries.append(curl_entry(f"{BASE_URL}/{p['path']}.parquet", dl / f"{day}.footer.part",
                                  dl / f"{day}.footer.hdr", f"{p['size'] - n}-{p['size'] - 1}", args.ua))
        if args.limit and len(entries) >= args.limit:
            break
    sys.stdout.write("next\n".join(entries))
    return 0


def check_range_response(hdr_path: Path, part: Path, pin: dict, start: int, end: int):
    status, hdr = parse_headers(hdr_path)
    if status != 206:
        raise RecipeError(f"HTTP {status} (expected 206)")
    cs, ce, total = content_range(hdr)
    if (cs, ce, total) != (start, end, pin["size"]):
        raise RecipeError(f"Content-Range {cs}-{ce}/{total} != {start}-{end}/{pin['size']}")
    if etag_of(hdr) != pin["etag"]:
        raise RecipeError(f"ETag {etag_of(hdr)} != pinned {pin['etag']} (object re-exported upstream)")
    if part.stat().st_size != end - start + 1:
        raise RecipeError("body length differs from the requested range")


def cmd_accept_tails(args):
    dl = Path(args.dl)
    bad = 0
    for p in read_days_tsv(Path(args.recipe_dir)):
        day = p["day"]
        part, hdr = dl / f"{day}.footer.part", dl / f"{day}.footer.hdr"
        if (dl / f"{day}.footer").exists() or not part.exists():
            continue
        n = p["footer_len"] + 8
        try:
            if not hdr.exists():
                raise RecipeError("no response headers")
            check_range_response(hdr, part, p, p["size"] - n, p["size"] - 1)
            fi = footer_info(part.read_bytes())
            for k in ("num_rows", "slot_min", "slot_max", "windex_min", "windex_max"):
                if fi[k] != p[k]:
                    raise RecipeError(f"footer {k}={fi[k]} != pinned {p[k]}")
            if len(fi["row_groups"]) != p["row_groups"]:
                raise RecipeError("row group count differs from days.tsv")
        except (RecipeError, pq.ParquetError, OSError) as e:
            print(f"REJECT footer {day}: {e}", file=sys.stderr)
            part.unlink(missing_ok=True)
            bad += 1
        else:
            os.replace(part, dl / f"{day}.footer")
        hdr.unlink(missing_ok=True)
    if bad:
        print(f"{bad} footers rejected (will be retried)", file=sys.stderr)
    return 0


def cmd_chunk_ranges(args):
    dl = Path(args.dl)
    entries = []
    for p in read_days_tsv(Path(args.recipe_dir)):
        day = p["day"]
        if (dl / f"{day}.ok").exists() or not (dl / f"{day}.footer").exists():
            continue
        fi = footer_info((dl / f"{day}.footer").read_bytes())
        for k, rg in enumerate(fi["row_groups"]):
            for name in COLUMNS:
                c = rg["columns"][name]
                out = dl / chunk_name(day, k, name)
                if out.exists() and out.stat().st_size == c["compressed"]:
                    continue
                entries.append(curl_entry(f"{BASE_URL}/{p['path']}.parquet", str(out) + ".part", str(out) + ".hdr",
                                          f"{c['start']}-{c['start'] + c['compressed'] - 1}", args.ua))
        if args.limit and len(entries) >= args.limit:
            break
    sys.stdout.write("next\n".join(entries))
    return 0


def cmd_accept_days(args):
    dl = Path(args.dl)
    bad = 0
    for p in read_days_tsv(Path(args.recipe_dir)):
        day = p["day"]
        if (dl / f"{day}.ok").exists() or not (dl / f"{day}.footer").exists():
            continue
        fi = footer_info((dl / f"{day}.footer").read_bytes())
        files, pending = [], False
        # 1. transport checks of freshly fetched parts
        for k, rg in enumerate(fi["row_groups"]):
            for name in COLUMNS:
                c = rg["columns"][name]
                out = dl / chunk_name(day, k, name)
                part, hdr = Path(str(out) + ".part"), Path(str(out) + ".hdr")
                if part.exists():
                    try:
                        if not hdr.exists():
                            raise RecipeError("no response headers")
                        check_range_response(hdr, part, p, c["start"], c["start"] + c["compressed"] - 1)
                    except (RecipeError, OSError) as e:
                        print(f"REJECT {out.name}: {e}", file=sys.stderr)
                        part.unlink(missing_ok=True)
                        bad += 1
                    else:
                        os.replace(part, out)
                hdr.unlink(missing_ok=True)
                if not out.exists():
                    pending = True
                files.append(out)
        if pending:
            continue
        # 2. semantic decode of the whole day
        try:
            amounts, info = decode_day(dl, p)
        except (RecipeError, pq.ParquetError, OSError) as e:
            print(f"REJECT day {day}: {e}; deleting its chunks", file=sys.stderr)
            for f in files:
                f.unlink(missing_ok=True)
            bad += 1
            continue
        rec = {"day": day, "etag": p["etag"], "size": p["size"], "values": info["values"],
               "chunks": {f.name: [f.stat().st_size, sha256_file(f)] for f in files}}
        (dl / f"{day}.ok").write_text(json.dumps(rec, sort_keys=True) + "\n")
        print(f"ok {day}: values={info['values']} blocks={info['blocks']} full16={info['blocks_full_16']} "
              f"gaps={len(info['index_gaps'])} dups={info['duplicates_dropped']} ge2^32={info['ge_2_32']}")
    if bad:
        print(f"{bad} parts/days rejected (will be retried)", file=sys.stderr)
    return 0


def cmd_missing(args):
    dl = Path(args.dl)
    n = sum(1 for p in read_days_tsv(Path(args.recipe_dir)) if not (dl / f"{p['day']}.ok").exists())
    print(n)
    return 0


def cmd_finalize(args):
    dl = Path(args.dl)
    lines = ["day\tobject_size\tetag\tvalues\tchunk_file\tchunk_bytes\tchunk_sha256"]
    total = 0
    for p in read_days_tsv(Path(args.recipe_dir)):
        rec = json.loads((dl / f"{p['day']}.ok").read_text())
        total += (dl / f"{p['day']}.footer").stat().st_size
        for name, (size, sha) in sorted(rec["chunks"].items()):
            lines.append(f"{p['day']}\t{p['size']}\t{p['etag']}\t{rec['values']}\t{name}\t{size}\t{sha}")
            total += size
    Path(args.out).write_text("\n".join(lines) + "\n")
    print(f"finalized {len(lines) - 1} chunks, {total} bytes fetched (footers + chunks)")
    return 0


# ------------------------------------------------------------ build/verify --


def sort_hist(h):
    return {str(k): v for k, v in sorted(h.items(), key=lambda kv: int(kv[0]))}


def bitlen_hist(values):
    return sort_hist(collections.Counter(v.bit_length() for v in values))


def write_index_row(f, data_root: Path, rel: str, n: int):
    row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
           "bit_width": 64, "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": 8 * n,
           "value_count": n}
    f.write(json.dumps(row, sort_keys=True) + "\n")
    return row


def summarize(infos, all_hist, total_values):
    ge = sum(i["ge_2_32"] for i in infos)
    return {
        "dataset_id": DATASET_ID,
        "days": len(infos),
        "values": total_values,
        "bytes": 8 * total_values,
        "values_ge_2_32": ge,
        "fraction_ge_2_32": ge / total_values,
        "bit_length_hist": all_hist,
        "blocks": sum(i["blocks"] for i in infos),
        "blocks_full_16": sum(i["blocks_full_16"] for i in infos),
        "slots_without_withdrawals": sum(i["slots_without_withdrawals"] for i in infos),
        "duplicates_dropped": sum(i["duplicates_dropped"] for i in infos),
        "index_gap_count": sum(len(i["index_gaps"]) for i in infos),
        "min": min(i["min"] for i in infos),
        "max": max(i["max"] for i in infos),
    }


def cross_day_jumps(infos):
    out = []
    for a, b in zip(infos, infos[1:]):
        if b["windex_first"] != a["windex_last"] + 1:
            out.append([a["day"], b["day"], a["windex_last"], b["windex_first"]])
    return out


def cmd_build(args):
    recipe = Path(args.recipe_dir)
    dl = Path(args.downloads) / "days"
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    infos, total, hist = [], 0, collections.Counter()
    with open(args.index + ".tmp", "w") as idx:
        for p in read_days_tsv(recipe):
            if not (dl / f"{p['day']}.ok").exists():
                raise RecipeError(f"{p['day']}: not downloaded/accepted")
            amounts, info = decode_day(dl, p, order="index")
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/day_{p['day']}.bin"
            arr = array("Q", amounts)
            if sys.byteorder != "little":
                arr.byteswap()
            (data_root / rel).write_bytes(arr.tobytes())
            write_index_row(idx, data_root, rel, len(amounts))
            info["sha256"] = hashlib.sha256((data_root / rel).read_bytes()).hexdigest()
            info["bit_length_hist"] = bitlen_hist(amounts)
            hist.update(info["bit_length_hist"])
            infos.append(info)
            total += len(amounts)
            print(f"{p['day']}: {len(amounts)} values, blocks={info['blocks']} missed_slots="
                  f"{info['slots_without_withdrawals']} gaps={len(info['index_gaps'])} ge2^32={info['ge_2_32']}")
    os.replace(args.index + ".tmp", args.index)
    summary = summarize(infos, sort_hist(hist), total)
    summary["cross_day_index_jumps"] = cross_day_jumps(infos)
    Path(args.stats).write_text(json.dumps({"summary": summary, "days": infos}, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    check_manifest(Path(args.manifest), len(infos), 8 * total)
    return 0


def check_manifest(manifest: Path, samples: int, size: int):
    doc = tomllib.loads(manifest.read_text())
    prim = [s for s in doc["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise RecipeError("manifest must declare exactly one primary series " + SERIES_ID)
    s = prim[0]
    if s.get("sample_count") != samples or s.get("total_size_bytes") != size:
        raise RecipeError(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                          f"!= realized {samples}/{size}")


def cmd_verify(args):
    recipe = Path(args.recipe_dir)
    dl = Path(args.downloads) / "days"
    data_root = Path(args.data_root)
    stats = json.loads(Path(args.stats).read_text())
    by_day = {i["day"]: i for i in stats["days"]}
    index_rows = [json.loads(x) for x in Path(args.index).read_text().splitlines() if x.strip()]
    pins = read_days_tsv(recipe)
    if len(index_rows) != len(pins):
        raise RecipeError(f"index has {len(index_rows)} rows, expected {len(pins)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(x.name for x in out_dir.glob("*"))
    if on_disk != sorted(f"day_{p['day']}.bin" for p in pins):
        raise RecipeError("sample directory holds unexpected or missing files")
    infos, total, hist = [], 0, collections.Counter()
    for p, row in zip(pins, index_rows):
        day = p["day"]
        rec = json.loads((dl / f"{day}.ok").read_text())
        for name, (size, sha) in rec["chunks"].items():
            f = dl / name
            if f.stat().st_size != size or sha256_file(f) != sha:
                raise RecipeError(f"{name}: differs from the accepted download record")
        # independent ordering path: group by slot, sort each block by withdrawal_index
        amounts, info = decode_day(dl, p, order="slot")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/day_{day}.bin"
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
                  "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                  "sample_size_bytes": 8 * len(amounts), "value_count": len(amounts)}
        for k, v in expect.items():
            if row.get(k) != v:
                raise RecipeError(f"{day}: index field {k}={row.get(k)!r} != {v!r}")
        blob = (data_root / rel).read_bytes()
        stored = array("Q")
        stored.frombytes(blob)
        if sys.byteorder != "little":
            stored.byteswap()
        if list(stored) != amounts:
            raise RecipeError(f"{day}: stored sample differs from the independent re-derivation")
        if hashlib.sha256(blob).hexdigest() != by_day[day]["sha256"]:
            raise RecipeError(f"{day}: sha256 differs from ingest stats")
        if info["distinct"] < 1000 or info["min"] == info["max"]:
            raise RecipeError(f"{day}: degenerate sample ({info['distinct']} distinct values)")
        if info["values"] < 100_000:
            raise RecipeError(f"{day}: only {info['values']} withdrawals (expected about 115k per day)")
        for k in ("values", "blocks", "blocks_full_16", "slots_without_withdrawals", "ge_2_32", "min", "max",
                  "index_gaps", "duplicates_dropped", "windex_first", "windex_last"):
            if by_day[day][k] != info[k]:
                raise RecipeError(f"{day}: ingest stats {k} differ from verify")
        top = collections.Counter(amounts).most_common(1)[0][1]
        if top >= 0.8 * len(amounts):
            raise RecipeError(f"{day}: one value fills >= 80% of the sample")
        h = bitlen_hist(amounts)
        hist.update(h)
        info["bit_length_hist"] = h
        infos.append(info)
        total += len(amounts)
    summary = summarize(infos, sort_hist(hist), total)
    summary["cross_day_index_jumps"] = cross_day_jumps(infos)
    for k, v in summary.items():
        if stats["summary"].get(k) != v and not isinstance(v, float):
            raise RecipeError(f"summary {k} differs: build={stats['summary'].get(k)!r} verify={v!r}")
    # completeness: the protocol's withdrawal_index is a global counter, so the year must be one contiguous run
    # (days.tsv pins already showed windex_max - windex_min + 1 == num_rows for every day and no day-to-day jump)
    if summary["index_gap_count"] or summary["cross_day_index_jumps"] or summary["duplicates_dropped"]:
        raise RecipeError(f"withdrawal_index stream is not one contiguous run: {summary['index_gap_count']} gaps, "
                          f"{len(summary['cross_day_index_jumps'])} day-boundary jumps, "
                          f"{summary['duplicates_dropped']} duplicates")
    if summary["values_ge_2_32"] == 0:
        raise RecipeError("no value >= 2^32: the uint64 width would be unjustified")
    check_manifest(Path(args.manifest), len(infos), 8 * total)
    print(json.dumps(summary, sort_keys=True))
    print(f"verify ok: {len(infos)} samples, {total} values, {8 * total} bytes, "
          f"{summary['fraction_ge_2_32']:.5f} of values >= 2^32")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("days")
    a = sub.add_parser("pin")
    a.add_argument("--tails", required=True)
    a.add_argument("--out", required=True)
    for name in ("tail-ranges", "chunk-ranges"):
        a = sub.add_parser(name)
        a.add_argument("--recipe-dir", required=True)
        a.add_argument("--dl", required=True)
        a.add_argument("--ua", required=True)
        a.add_argument("--limit", type=int, default=0)
    for name in ("accept-tails", "accept-days", "missing"):
        a = sub.add_parser(name)
        a.add_argument("--recipe-dir", required=True)
        a.add_argument("--dl", required=True)
    a = sub.add_parser("finalize")
    a.add_argument("--recipe-dir", required=True)
    a.add_argument("--dl", required=True)
    a.add_argument("--out", required=True)
    for name in ("build", "verify"):
        a = sub.add_parser(name)
        for opt in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            a.add_argument(opt, required=True)
    args = ap.parse_args()
    fn = {"days": cmd_days, "pin": cmd_pin, "tail-ranges": cmd_tail_ranges, "accept-tails": cmd_accept_tails,
          "chunk-ranges": cmd_chunk_ranges, "accept-days": cmd_accept_days, "missing": cmd_missing,
          "finalize": cmd_finalize, "build": cmd_build, "verify": cmd_verify}[args.cmd]
    try:
        return fn(args)
    except (RecipeError, pq.ParquetError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
