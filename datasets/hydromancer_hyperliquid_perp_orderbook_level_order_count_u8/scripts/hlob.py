"""plan / check-date / build / verify for
hydromancer_hyperliquid_perp_orderbook_level_order_count_u8.

Local files only (download.sh does all network I/O with curl).

Per pinned day (resources.tsv) the downloads directory holds
  <date>/footer.bin                     last footer_len+8 bytes of the file
  <date>/rgNNN.<col>.bin                one column chunk per row group, for
                                        col in coin, dex, time, bids_n, asks_n

Sample = one (dex='hyperliquid', coin) market's UTC day: for each of its
1,440 one-minute snapshots in time order, the bids level order counts
(source list order) then the asks level order counts, as uint8.

Market-day exclusion rules (deterministic, first matching reason wins):
  other_dex          dex != 'hyperliquid' (HIP-3 venues; not counted as dropped)
  split_run          the (dex, coin) rows are not one contiguous run in the file
  snapshot_count     snapshot count != 1440
  time_order         times not strictly increasing, or outside the file's UTC day
  null_slot          a null bids/asks list, null level element or null n
  max_n_gt_255       any level order count > 255 (never clipped)
  single_value_fill  the most common value is >= 80% of the sample's values
  degenerate         fewer than 1,000 values or fewer than 2 distinct values
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlobpq as P  # noqa: E402

DATASET_ID = "hydromancer_hyperliquid_perp_orderbook_level_order_count_u8"
SERIES_ID = "level_order_count"
MAIN_DEX = "hyperliquid"
SNAPSHOTS_PER_DAY = 1440
FILL_LIMIT = 0.80
MAX_U8 = 255
MIN_VALUES = 1000
COLUMNS = [  # (file tag, parquet path, physical type, converted type, max_rep, max_def, repetitions)
    ("coin", "coin", P.BYTE_ARRAY, 0, 0, 0, [0]),
    ("dex", "dex", P.BYTE_ARRAY, 0, 0, 0, [0]),
    ("time", "time", P.INT64, 10, 0, 0, [0]),  # TIMESTAMP_MICROS
    ("bids_n", "bids.list.element.n", P.INT32, 13, 1, 4, [1, 2, 1, 1]),  # UINT_32
    ("asks_n", "asks.list.element.n", P.INT32, 13, 1, 4, [1, 2, 1, 1]),
]
REASONS = ["split_run", "snapshot_count", "time_order", "null_slot", "max_n_gt_255", "single_value_fill", "degenerate"]
COIN_RE = re.compile(r"^[A-Za-z0-9]+$")


class RecipeError(RuntimeError):
    pass


def load_resources(path):
    out = []
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        out.append({
            "date": f[0], "path": f[1], "size": int(f[2]), "xet": f[3], "lfs": f[4],
            "footer_len": int(f[5]), "footer_sha256": f[6], "num_rows": int(f[7]),
            "row_groups": int(f[8]), "chunk_bytes": int(f[9]),
        })
    return out


def resource_for(resources, date):
    for r in resources:
        if r["date"] == date:
            return r
    raise RecipeError(f"date {date} not pinned in resources.tsv")


def load_footer(res, downloads):
    path = os.path.join(downloads, res["date"], "footer.bin")
    raw = open(path, "rb").read()
    if len(raw) != res["footer_len"] + 8:
        raise RecipeError(f"{res['date']}: footer.bin has {len(raw)} bytes, pinned {res['footer_len'] + 8}")
    if hashlib.sha256(raw).hexdigest() != res["footer_sha256"]:
        raise RecipeError(f"{res['date']}: footer sha256 differs from pin")
    meta = P.read_footer(raw)
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{res['date']}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    if len(meta[4]) != res["row_groups"]:
        raise RecipeError(f"{res['date']}: footer row groups {len(meta[4])} != pinned {res['row_groups']}")
    leaves = P.schema_leaves(meta)
    for tag, path_, ptype, conv, mrep, mdef, reps in COLUMNS:
        lf = leaves.get(path_)
        if lf is None:
            raise RecipeError(f"{res['date']}: schema lacks {path_}")
        got = (lf["physical_type"], lf["converted_type"], lf["max_rep"], lf["max_def"], lf["repetitions"])
        if got != (ptype, conv, mrep, mdef, reps):
            raise RecipeError(f"{res['date']}: schema of {path_} is {got}, expected {(ptype, conv, mrep, mdef, reps)}")
    plan = []
    total = 0
    for tag, path_, ptype, *_ in COLUMNS:
        for i, (nrows, info) in enumerate(P.column_chunks(meta, path_)):
            if info["type"] != ptype:
                raise RecipeError(f"{res['date']}: chunk {path_} rg{i} physical type {info['type']}")
            if info["codec"] != P.CODEC_ZSTD:
                raise RecipeError(f"{res['date']}: chunk {path_} rg{i} codec {info['codec']} (expected ZSTD)")
            if info["start"] < 4 or info["start"] + info["length"] > res["size"] - res["footer_len"] - 8:
                raise RecipeError(f"{res['date']}: chunk {path_} rg{i} range outside the file body")
            plan.append((f"rg{i:03d}.{tag}.bin", info["start"], info["length"], i, tag, nrows, info))
            total += info["length"]
    if total != res["chunk_bytes"]:
        raise RecipeError(f"{res['date']}: chunk byte total {total} != pinned {res['chunk_bytes']}")
    return meta, plan


def read_chunk(downloads, date, name, length):
    path = os.path.join(downloads, date, name)
    buf = open(path, "rb").read()
    if len(buf) != length:
        raise RecipeError(f"{date}: {name} has {len(buf)} bytes, expected {length}")
    return buf


def assemble_alt(rep, dfn, values):
    """Independent list assembly (verify): split at rep == 0, map def levels."""
    starts = [i for i, r in enumerate(rep) if r == 0]
    if rep and rep[0] != 0:
        raise RecipeError("first slot is a continuation")
    starts.append(len(rep))
    rows = []
    vi = 0
    for a, b in zip(starts, starts[1:]):
        d0 = dfn[a]
        if d0 < 2:
            if b - a != 1:
                raise RecipeError("null/empty list followed by repeated slots")
            rows.append(None if d0 == 0 else [])
            continue
        row = []
        for d in dfn[a:b]:
            if d < 2:
                raise RecipeError("list-level definition inside a list")
            if d == 4:
                row.append(values[vi])
                vi += 1
            else:
                row.append(None)
        rows.append(row)
    if vi != len(values):
        raise RecipeError("unconsumed leaf values")
    return rows


def decode_day(res, downloads, alt=False, stats=None):
    """Decode the five columns of one day. Returns dict tag -> per-row list."""
    meta, plan = load_footer(res, downloads)
    cols = {tag: [] for tag, *_ in COLUMNS}
    spec = {tag: (ptype, mrep, mdef) for tag, _p, ptype, _c, mrep, mdef, _r in COLUMNS}
    for name, _start, length, _rg, tag, nrows, info in plan:
        buf = read_chunk(downloads, res["date"], name, length)
        ptype, mrep, mdef = spec[tag]
        rep, dfn, vals = P.decode_column_chunk(buf, info, ptype, mrep, mdef, stats)
        if mrep:
            if alt:
                rows = assemble_alt(rep, dfn, vals)
            else:
                rows, _nulls = P.assemble_lists(rep, dfn, vals, mdef)
            if len(rows) != nrows:
                raise RecipeError(f"{res['date']}: {name} assembled {len(rows)} rows, row group has {nrows}")
            if stats is not None:
                for d in dfn:
                    key = f"def_level_{d}"
                    stats[key] = stats.get(key, 0) + 1
            cols[tag].extend(rows)
        else:
            if len(vals) != nrows:
                raise RecipeError(f"{res['date']}: {name} decoded {len(vals)} values, row group has {nrows}")
            cols[tag].extend(vals)
    for tag in cols:
        if len(cols[tag]) != res["num_rows"]:
            raise RecipeError(f"{res['date']}: column {tag} has {len(cols[tag])} rows, footer {res['num_rows']}")
    return cols


def day_bounds_us(date):
    d0 = dt.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    start = int(d0.timestamp()) * 1_000_000
    return start, start + 86_400 * 1_000_000


def coin_file(coin):
    if COIN_RE.match(coin):
        return coin
    return "x_" + coin.encode().hex()


def market_days(res, cols):
    """Run-walk grouping (build). Returns (records, other_dex_markets).

    records: list of dict(coin, start, end, split) for dex == 'hyperliquid', in
    file order of first appearance."""
    coin, dex = cols["coin"], cols["dex"]
    n = len(coin)
    runs = []
    i = 0
    while i < n:
        j = i + 1
        while j < n and coin[j] == coin[i] and dex[j] == dex[i]:
            j += 1
        runs.append((dex[i], coin[i], i, j))
        i = j
    seen = collections.Counter((d, c) for d, c, _, _ in runs)
    other = len({(d, c) for d, c, _, _ in runs if d != MAIN_DEX.encode()})
    out = []
    done = set()
    for d, c, a, b in runs:
        if d != MAIN_DEX.encode() or (d, c) in done:
            continue
        done.add((d, c))
        out.append({"coin": c.decode("utf-8"), "start": a, "end": b, "split": seen[(d, c)] > 1})
    return out, other


def evaluate(res, cols, rec):
    """Apply the exclusion rules to one market-day; returns (reason|None, payload, info)."""
    a, b = rec["start"], rec["end"]
    info = {"snapshot_count": b - a}
    if rec["split"]:
        return "split_run", None, info
    if b - a != SNAPSHOTS_PER_DAY:
        return "snapshot_count", None, info
    t = cols["time"][a:b]
    lo, hi = day_bounds_us(res["date"])
    if any(t[k + 1] <= t[k] for k in range(len(t) - 1)) or t[0] < lo or t[-1] >= hi:
        return "time_order", None, info
    bids, asks = cols["bids_n"][a:b], cols["asks_n"][a:b]
    flat = []
    layout = []
    for bl, al in zip(bids, asks):
        if bl is None or al is None or None in bl or None in al:
            return "null_slot", None, info
        flat.extend(bl)
        flat.extend(al)
        key = (len(bl), len(al))
        if layout and layout[-1][0] == key[0] and layout[-1][1] == key[1]:
            layout[-1][2] += 1
        else:
            layout.append([key[0], key[1], 1])
    vmax = max((v & 0xFFFFFFFF for v in flat), default=0)
    info["max"] = vmax
    if vmax > MAX_U8 or min(flat, default=0) < 0:
        return "max_n_gt_255", None, info
    payload = bytes(flat)
    counts = collections.Counter(payload)
    top_value, top_count = counts.most_common(1)[0] if counts else (0, 0)
    info["top_value"] = top_value
    info["top_share"] = round(top_count / len(payload), 6) if payload else 1.0
    if payload and top_count / len(payload) >= FILL_LIMIT:
        return "single_value_fill", None, info
    if len(payload) < MIN_VALUES or len(counts) < 2:
        return "degenerate", None, info
    info["layout"] = layout
    info["min"] = min(payload)
    info["distinct"] = len(counts)
    info["first_time_us"] = t[0]
    info["last_time_us"] = t[-1]
    return None, payload, info


def process_day(res, downloads, stats=None):
    cols = decode_day(res, downloads, stats=stats)
    recs, other = market_days(res, cols)
    kept, dropped = [], collections.defaultdict(list)
    for rec in recs:
        reason, payload, info = evaluate(res, cols, rec)
        if reason:
            entry = {"coin": rec["coin"], **{k: info[k] for k in ("snapshot_count", "max", "top_share") if k in info}}
            dropped[reason].append(entry)
        else:
            kept.append((rec["coin"], payload, info))
    return kept, dropped, other, len(recs)


# ------------------------------------------------------------------ commands --


def cmd_plan(a):
    res = resource_for(load_resources(a.resources), a.date)
    _meta, plan = load_footer(res, a.downloads)
    for name, start, length, *_ in plan:
        print(f"{name}\t{start}\t{start + length - 1}\t{length}")


def cmd_check_date(a):
    res = resource_for(load_resources(a.resources), a.date)
    kept, dropped, other, nmain = process_day(res, a.downloads)
    if not kept:
        raise RecipeError(f"{a.date}: no market-day survives the exclusion rules")
    nvals = sum(len(p) for _, p, _ in kept)
    drops = ",".join(f"{k}={len(v)}" for k, v in sorted(dropped.items()))
    print(f"check_date={a.date} rows={res['num_rows']} main_markets={nmain} other_dex_markets={other} "
          f"kept={len(kept)} values={nvals} dropped[{drops}]")


def sample_rel(date, coin):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{date}/{coin_file(coin)}.bin"


def index_row(date, coin, payload, info):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(date, coin),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(payload),
        "value_count": len(payload),
        "date": date,
        "dex": MAIN_DEX,
        "coin": coin,
        "snapshot_count": info["snapshot_count"],
        "first_time_us": info["first_time_us"],
        "last_time_us": info["last_time_us"],
        "level_layout_rle": info["layout"],
        "min": info["min"],
        "max": info["max"],
        "distinct_values": info["distinct"],
        "top_value": info["top_value"],
        "top_value_share": info["top_share"],
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def manifest_series(path):
    with open(path, "rb") as f:
        m = tomllib.load(f)
    for s in m["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise RecipeError("manifest lacks the primary series")


def cmd_build(a):
    resources = load_resources(a.resources)
    out_root = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    if os.path.isdir(out_root):
        for dirpath, _dirs, files in os.walk(out_root, topdown=False):
            for fn in files:
                os.remove(os.path.join(dirpath, fn))
            os.rmdir(dirpath)
    rows = []
    stats = {"dataset_id": DATASET_ID, "rules": {"main_dex": MAIN_DEX, "snapshots_per_day": SNAPSHOTS_PER_DAY,
                                                 "fill_limit": FILL_LIMIT, "max_value": MAX_U8, "min_values": MIN_VALUES,
                                                 "reason_order": REASONS},
             "days": {}, "page_stats": {}}
    hist = [0] * 256
    for res in resources:
        page_stats = {}
        kept, dropped, other, nmain = process_day(res, a.downloads, stats=page_stats)
        if not kept:
            raise RecipeError(f"{res['date']}: no market-day survives the exclusion rules")
        os.makedirs(os.path.join(out_root, res["date"]), exist_ok=True)
        names = set()
        for coin, payload, info in kept:
            rel = sample_rel(res["date"], coin)
            if rel in names:
                raise RecipeError(f"duplicate sample path {rel}")
            names.add(rel)
            with open(os.path.join(a.data_root, rel), "wb") as f:
                f.write(payload)
            for v, c in collections.Counter(payload).items():
                hist[v] += c
            rows.append(index_row(res["date"], coin, payload, info))
        day = {
            "num_rows": res["num_rows"], "main_markets": nmain, "other_dex_markets": other,
            "kept": len(kept), "kept_values": sum(len(p) for _, p, _ in kept),
            "dropped": {k: dropped[k] for k in REASONS if k in dropped},
        }
        stats["days"][res["date"]] = day
        for k, v in page_stats.items():
            stats["page_stats"][k] = stats["page_stats"].get(k, 0) + v
        drops = ",".join(f"{k}={len(v)}" for k, v in day["dropped"].items())
        print(f"date={res['date']} main_markets={nmain} kept={len(kept)} values={day['kept_values']} dropped[{drops}]",
              flush=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    drop_tot = collections.Counter()
    for d in stats["days"].values():
        for k, v in d["dropped"].items():
            drop_tot[k] += len(v)
    stats["totals"] = {
        "samples": len(rows), "values": total_values, "bytes": total_values,
        "main_market_days": sum(d["main_markets"] for d in stats["days"].values()),
        "dropped": {k: drop_tot[k] for k in REASONS if k in drop_tot},
        "value_histogram": {str(v): c for v, c in enumerate(hist) if c},
        "median_values_per_sample": sorted(r["value_count"] for r in rows)[len(rows) // 2],
    }
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
        f.write("\n")
    top = sorted(((c, v) for v, c in enumerate(hist) if c), reverse=True)[:6]
    print(f"build_totals samples={len(rows)} values={total_values} bytes={total_values} "
          f"dropped={dict(stats['totals']['dropped'])} top_values={[(v, round(c / total_values, 4)) for c, v in top]}")
    s = manifest_series(a.manifest)
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_values:
        print(f"WARNING: manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
              f"!= realized {len(rows)}/{total_values}; verify will fail until the manifest is updated")


def cmd_verify(a):
    """Independent re-derivation: alternate list assembly, dict-based grouping,
    struct-based serialization; compares every byte and index field."""
    resources = load_resources(a.resources)
    index = [json.loads(line) for line in open(a.index, encoding="utf-8") if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise RecipeError("duplicate sample_path in index")
    stats = json.load(open(a.stats, encoding="utf-8"))
    expected_paths = set()
    drop_tot = collections.Counter()
    n_checked = 0
    for res in resources:
        date = res["date"]
        cols = decode_day(res, a.downloads, alt=True)
        lo, hi = day_bounds_us(date)
        groups = collections.defaultdict(list)  # (dex, coin) -> row indices
        for i, (d, c) in enumerate(zip(cols["dex"], cols["coin"])):
            groups[(d, c)].append(i)
        main = {c: idx for (d, c), idx in groups.items() if d == MAIN_DEX.encode()}
        other = sum(1 for (d, _c) in groups if d != MAIN_DEX.encode())
        day_drops = collections.Counter()
        kept = 0
        for c, idx in main.items():
            coin = c.decode("utf-8")
            contiguous = idx[-1] - idx[0] + 1 == len(idx)
            reason = None
            vals = []
            if not contiguous:
                reason = "split_run"
            elif len(idx) != SNAPSHOTS_PER_DAY:
                reason = "snapshot_count"
            else:
                ts = [cols["time"][i] for i in idx]
                if not (lo <= ts[0] and ts[-1] < hi and all(x < y for x, y in zip(ts, ts[1:]))):
                    reason = "time_order"
            if reason is None:
                for i in idx:
                    bl, al = cols["bids_n"][i], cols["asks_n"][i]
                    if bl is None or al is None or any(v is None for v in bl) or any(v is None for v in al):
                        reason = "null_slot"
                        break
                    vals += bl
                    vals += al
            if reason is None and any(v < 0 or v > MAX_U8 for v in vals):
                reason = "max_n_gt_255"
            if reason is None:
                hist = collections.Counter(vals)
                if vals and max(hist.values()) * 5 >= len(vals) * 4:
                    reason = "single_value_fill"
                elif len(vals) < MIN_VALUES or len(hist) < 2:
                    reason = "degenerate"
            rel = sample_rel(date, coin)
            if reason:
                day_drops[reason] += 1
                if rel in by_path:
                    raise RecipeError(f"{rel} is indexed but should be excluded ({reason})")
                continue
            kept += 1
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise RecipeError(f"{rel} missing from index")
            want = struct.pack(f"<{len(vals)}B", *vals)
            path = os.path.join(a.data_root, rel)
            got = open(path, "rb").read()
            if got != want:
                raise RecipeError(f"{rel}: sample bytes differ from the independent re-derivation")
            hist = collections.Counter(vals)
            top_v, top_c = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
            layout = []
            for i in idx:
                key = [len(cols["bids_n"][i]), len(cols["asks_n"][i])]
                if layout and layout[-1][:2] == key:
                    layout[-1][2] += 1
                else:
                    layout.append(key + [1])
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(want),
                "value_count": len(vals), "date": date, "dex": MAIN_DEX, "coin": coin,
                "snapshot_count": len(idx), "first_time_us": cols["time"][idx[0]],
                "last_time_us": cols["time"][idx[-1]], "level_layout_rle": layout,
                "min": min(vals), "max": max(vals), "distinct_values": len(hist),
                "top_value_share": round(top_c / len(vals), 6),
                "sha256": hashlib.sha256(want).hexdigest(),
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    raise RecipeError(f"{rel}: index field {k}={row.get(k)!r}, re-derived {v!r}")
            if hist[row["top_value"]] != top_c:
                raise RecipeError(f"{rel}: index top_value is not a most common value")
            if sum(r[2] for r in layout) != len(idx) or sum((r[0] + r[1]) * r[2] for r in layout) != len(vals):
                raise RecipeError(f"{rel}: level layout does not account for every value")
            n_checked += 1
        sd = stats["days"].get(date)
        if sd is None:
            raise RecipeError(f"ingest_stats lacks {date}")
        sdrops = {k: len(v) for k, v in sd["dropped"].items()}
        if sdrops != dict(day_drops) or sd["kept"] != kept or sd["main_markets"] != len(main) \
                or sd["other_dex_markets"] != other:
            raise RecipeError(f"{date}: ingest_stats {sd['kept']}/{sdrops} != re-derived {kept}/{dict(day_drops)}")
        if kept == 0:
            raise RecipeError(f"{date}: no kept market-day")
        drop_tot.update(day_drops)
        print(f"verify_date={date} kept={kept} dropped={dict(sorted(day_drops.items()))}", flush=True)
    if set(by_path) != expected_paths:
        raise RecipeError(f"index has {len(set(by_path) - expected_paths)} unexpected samples")
    out_root = os.path.join(a.data_root, "samples", DATASET_ID)
    on_disk = set()
    for dirpath, _dirs, files in os.walk(out_root):
        for fn in files:
            on_disk.add(os.path.relpath(os.path.join(dirpath, fn), a.data_root))
    if on_disk != expected_paths:
        raise RecipeError(f"samples directory holds {len(on_disk - expected_paths)} stray files")
    total = sum(r["value_count"] for r in index)
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2]
    s = manifest_series(a.manifest)
    if s.get("sample_count") != len(index) or s.get("total_size_bytes") != total:
        raise RecipeError(f"manifest {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {len(index)}/{total}")
    if stats["totals"]["samples"] != len(index) or stats["totals"]["values"] != total:
        raise RecipeError("ingest_stats totals disagree with index")
    if dict(stats["totals"]["dropped"]) != {k: drop_tot[k] for k in REASONS if k in drop_tot}:
        raise RecipeError("ingest_stats dropped totals disagree with re-derivation")
    if total > 1_000_000_000:
        raise RecipeError("primary bytes exceed the 1 GB cap")
    if total < 10_000 or median < 1_000:
        raise RecipeError(f"acceptance floor not met (values={total}, median={median})")
    print(f"verify_totals samples={len(index)} values={total} bytes={total} median_values={median} "
          f"checked={n_checked} dropped={dict(sorted(drop_tot.items()))}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "check-date", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        if name in ("plan", "check-date"):
            p.add_argument("--date", required=True)
        else:
            p.add_argument("--data-root", required=True)
            p.add_argument("--index", required=True)
            p.add_argument("--stats", required=True)
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-date": cmd_check_date, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    except (RecipeError, P.ParquetError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
