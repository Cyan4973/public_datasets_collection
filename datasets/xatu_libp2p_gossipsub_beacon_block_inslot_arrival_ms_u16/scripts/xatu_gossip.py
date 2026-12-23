#!/usr/bin/env python3
"""Plan, validate, build and verify per-day in-slot beacon-block gossip arrival samples
(uint16 milliseconds after slot start) from the ethPandaOps Xatu mainnet
libp2p_gossipsub_beacon_block daily parquet exports.

Subcommands
  footer-len TAIL8                 print the FileMetaData length from the last 8 bytes
  plan FOOTER DAY SIZE ROWS        validate a daily footer against the pins; print
                                   `column<TAB>start<TAB>length` for the four column chunks
                                   to fetch (nothing for an empty day)
  check DAY_DIR DAY SIZE ROWS      decode the fetched chunks of one day (download-time
                                   semantic validation)
  build / verify                   see README.md

The parquet primitives (Thrift compact footer, ZSTD pages, dictionary / RLE pages, REQUIRED
column chunks) come from the accepted recipe
datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/xatu_pq.py, imported in place (not
copied). All four fetched columns are REQUIRED, so no extra decoder is needed.

Pure standard library (Python >= 3.14 for compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import re
import shutil
import statistics
import struct
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
XATU_PQ_DIR = REPO_ROOT / "datasets" / "xatu_mev_relay_builder_bid_value_wei_u64" / "scripts"
if not (XATU_PQ_DIR / "xatu_pq.py").is_file():
    raise SystemExit(f"ERROR: shared parquet reader not found: {XATU_PQ_DIR / 'xatu_pq.py'}")
sys.path.insert(0, str(XATU_PQ_DIR))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_libp2p_gossipsub_beacon_block_inslot_arrival_ms_u16"
SERIES_ID = "inslot_arrival_ms_u16"
SLOT_MS = 12000
MAINNET_GENESIS = 1606824023  # beacon chain genesis time (UTC seconds); 12 s slots
FETCH = ("slot", "wallclock_slot", "propagation_slot_start_diff", "meta_client_name")
UINT32_COLS = ("slot", "wallclock_slot", "propagation_slot_start_diff")
EXPECTED_DAYS = 347

# The single export layout seen on every day of the window (37 top-level columns).
COLUMNS = (
    "updated_date_time", "version", "event_date_time", "slot", "slot_start_date_time", "epoch",
    "epoch_start_date_time", "wallclock_slot", "wallclock_slot_start_date_time",
    "wallclock_epoch", "wallclock_epoch_start_date_time", "propagation_slot_start_diff",
    "block", "proposer_index", "peer_id_unique_key", "message_id", "message_size",
    "topic_layer", "topic_fork_digest_value", "topic_name", "topic_encoding",
    "meta_client_name", "meta_client_id", "meta_client_version", "meta_client_implementation",
    "meta_client_os", "meta_client_ip", "meta_client_geo_city", "meta_client_geo_country",
    "meta_client_geo_country_code", "meta_client_geo_continent_code",
    "meta_client_geo_longitude", "meta_client_geo_latitude",
    "meta_client_geo_autonomous_system_number",
    "meta_client_geo_autonomous_system_organization", "meta_network_id", "meta_network_name",
)

# The sentry fleet of the window: the four Xatu cl-mimicry instances (2x San Francisco sfo3,
# 2x Sydney syd1). On 2025-04-08 ten ams3/blr1 instances join, which is why the window ends on
# 2025-04-07. The name prefix "ethpandaops/mainnet/" appears part-way through the window; it is
# a naming change only.
SENTRY_RE = re.compile(rb"^(?:ethpandaops/mainnet/)?xatu-cl-mimicry-((?:sfo3|syd1)-mainnet-00[12])$")
FLEET = frozenset({"sfo3-mainnet-001", "sfo3-mainnet-002", "syd1-mainnet-001", "syd1-mainnet-002"})


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def read_dates(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "dates.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        date, rpath, size, etag, lastmod, rows = line.split("\t")
        out.append({"date": date, "path": rpath, "size": int(size), "etag": etag,
                    "last_modified": lastmod, "rows": int(rows)})
    return out


def day_slot_range(day: str):
    """[first, last] mainnet slot whose start time falls on the UTC day (the export's partition
    key is slot_start_date_time)."""
    t0 = int(datetime.datetime.fromisoformat(day + "T00:00:00+00:00").timestamp())
    lo = -(-(t0 - MAINNET_GENESIS) // 12)
    hi = -(-(t0 + 86400 - MAINNET_GENESIS) // 12) - 1
    return lo, hi


def u32_stat(b) -> int:
    if b is None or len(b) != 4:
        die("missing or malformed INT32 statistic")
    return struct.unpack("<I", b)[0]


# -------------------------------------------------------------------- plan --


def validate_footer(footer: bytes, day: str, size: int, rows: int):
    """Validate one daily footer against the pins. Returns (schema, columns) or (schema, None)
    for an empty day."""
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    if tuple(sch) != COLUMNS:
        die(f"{day}: schema drift: columns {list(sch)}")
    for name in UINT32_COLS:
        el = sch[name]
        # INT32, REQUIRED, converted UINT_32 (13), logical Int(bitWidth=32, signed=false)
        if el.get(1) != pq.INT32 or el.get(3) != 0 or el.get(6) != 13 or el.get(10) != {10: {1: 32, 2: False}}:
            die(f"{day}: {name} schema drift: {el}")
    if sch["meta_client_name"].get(1) != pq.BYTE_ARRAY or sch["meta_client_name"].get(3) != 0:
        die(f"{day}: meta_client_name schema drift: {sch['meta_client_name']}")
    rgs = pq.row_groups(meta)
    if len(rgs) != 1:
        die(f"{day}: expected exactly one row group, found {len(rgs)}")
    if meta[3] != rows or rgs[0]["num_rows"] != rows:
        die(f"{day}: row count {meta[3]} differs from pinned {rows}")
    if rows == 0:
        return sch, None
    cols = rgs[0]["columns"]
    data_end = size - len(footer)
    for name in FETCH:
        c = cols[name]
        if c["codec"] != 6:
            die(f"{day}: {name}: codec {c['codec']} is not ZSTD")
        if c["num_values"] != rows:
            die(f"{day}: {name}: num_values {c['num_values']} != rows {rows}")
        if c["start"] < 4 or c["compressed"] <= 0 or c["start"] + c["compressed"] > data_end:
            die(f"{day}: {name}: chunk range outside the data section")
        if c["null_count"] not in (0, None):
            die(f"{day}: {name}: non-zero null count")
    lo, hi = day_slot_range(day)
    smin, smax = u32_stat(cols["slot"]["stat_min"]), u32_stat(cols["slot"]["stat_max"])
    if not lo <= smin <= smax <= hi:
        die(f"{day}: slot statistics [{smin}, {smax}] outside the UTC day's slots [{lo}, {hi}]")
    return sch, cols


def cmd_footer_len(args):
    print(pq.footer_length(Path(args.tail8).read_bytes()))


def cmd_plan(args):
    _, cols = validate_footer(Path(args.footer).read_bytes(), args.day, args.size, args.rows)
    if cols is None:
        return
    for name in FETCH:
        c = cols[name]
        print(f"{name}\t{c['start']}\t{c['compressed']}")


# ------------------------------------------------------------ day decoding --


def select_inslot(slot, wall, prop, where="?"):
    """Build-path selection: rows whose block slot equals the wall-clock slot at reception.

    `prop` holds the raw INT32 values as decoded (signed); UInt32 is their unsigned view. An
    in-slot value that is negative as INT32 or >= 12000 is a hard error, never clamped."""
    out = []
    for s, w, p in zip(slot, wall, prop):
        if s != w:
            continue
        if p < 0 or p >= SLOT_MS:
            die(f"{where}: in-slot propagation_slot_start_diff {p & 0xFFFFFFFF} (raw INT32 {p}) "
                f"outside [0, {SLOT_MS}) at slot {s}")
        out.append(p)
    return out


def load_day(day_dir: Path, day: str, size: int, rows: int):
    """Decode the fetched chunks of one day and check their semantics."""
    footer = (day_dir / "footer.bin").read_bytes()
    sch, cols = validate_footer(footer, day, size, rows)
    if cols is None:
        return None
    pages: dict = {}
    raw = {name: pq.read_chunk((day_dir / f"{name}.bin").read_bytes(), cols[name], sch[name], pages)
           for name in FETCH}
    slot, wall, prop = raw["slot"], raw["wallclock_slot"], raw["propagation_slot_start_diff"]
    for name in ("slot", "wallclock_slot"):
        if min(raw[name]) < 0:
            die(f"{day}: {name} has values >= 2^31")
    if min(slot) != u32_stat(cols["slot"]["stat_min"]) or max(slot) != u32_stat(cols["slot"]["stat_max"]):
        die(f"{day}: decoded slot range differs from footer statistics")
    lo, hi = day_slot_range(day)
    if min(slot) < lo or max(slot) > hi:
        die(f"{day}: slot outside the UTC day")
    if any(slot[i] > slot[i + 1] for i in range(len(slot) - 1)):
        die(f"{day}: slot column is not non-decreasing in file order")
    sentries = []
    for n in raw["meta_client_name"]:
        m = SENTRY_RE.match(n)
        if not m:
            die(f"{day}: row from an unexpected client {n!r} (not one of the four sfo3/syd1 cl-mimicry sentries)")
        sentries.append(m.group(1).decode())
    if not set(sentries) <= FLEET:
        die(f"{day}: unexpected sentry set {sorted(set(sentries))}")
    return {"slot": slot, "wall": wall, "prop": prop, "sentry": sentries, "pages": pages}


def day_stats(day: dict, kept: list):
    slot, wall, sentry = day["slot"], day["wall"], day["sentry"]
    n = len(slot)
    past = sum(1 for s, w in zip(slot, wall) if s < w)
    early = sum(1 for s, w in zip(slot, wall) if s > w)
    ins = [i for i in range(n) if slot[i] == wall[i]]
    per_slot = collections.Counter(slot[i] for i in ins)
    pair = collections.Counter((slot[i], sentry[i]) for i in ins)
    sv = sorted(kept)
    return {
        "rows": n, "kept": len(kept), "past_slot_rows_dropped": past,
        "pre_slot_rows_dropped": early, "dropped_fraction": round((n - len(kept)) / n, 6),
        "sentries_present": len(set(sentry)),
        "kept_by_sentry": dict(sorted(collections.Counter(sentry[i] for i in ins).items())),
        "kept_rows_per_slot_hist": {str(k): v for k, v in sorted(collections.Counter(per_slot.values()).items())},
        "repeated_slot_sentry_rows": sum(c - 1 for c in pair.values() if c > 1),
        "min": sv[0], "p50": sv[len(sv) // 2], "max": sv[-1], "pages": day["pages"],
    }


def cmd_check(args):
    day = load_day(Path(args.day_dir), args.day, args.size, args.rows)
    if day is None:
        print(f"check {args.day}: empty day (0 rows)")
        return
    kept = select_inslot(day["slot"], day["wall"], day["prop"], args.day)
    if not kept:
        die(f"{args.day}: no in-slot rows")
    st = day_stats(day, kept)
    print(f"check {args.day}: rows={st['rows']} inslot={st['kept']} dropped={st['dropped_fraction']:.3f} "
          f"past={st['past_slot_rows_dropped']} pre={st['pre_slot_rows_dropped']} "
          f"sentries={st['sentries_present']} max_ms={st['max']}")


# ------------------------------------------------------------------ build --


def cmd_build(args):
    recipe_dir = Path(args.recipe_dir)
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    dates = read_dates(recipe_dir)
    if len(dates) != EXPECTED_DAYS:
        die(f"dates.tsv lists {len(dates)} days, expected {EXPECTED_DAYS}")
    index_rows, per_day, empty_days = [], {}, []
    sentry_tot = collections.Counter()
    tot_rows = tot_kept = tot_past = tot_pre = 0
    for d in dates:
        day = load_day(downloads / d["date"], d["date"], d["size"], d["rows"])
        if day is None:
            empty_days.append(d["date"])
            per_day[d["date"]] = {"rows": 0, "kept": 0}
            continue
        kept = select_inslot(day["slot"], day["wall"], day["prop"], d["date"])
        if not kept:
            die(f"{d['date']}: no in-slot rows")
        blob = struct.pack(f"<{len(kept)}H", *kept)
        stored = struct.unpack(f"<{len(kept)}H", blob)
        path = out_dir / f"{d['date']}.bin"
        path.write_bytes(blob)
        st = day_stats(day, kept)
        per_day[d["date"]] = st
        sentry_tot.update(st["kept_by_sentry"])
        tot_rows += st["rows"]
        tot_kept += st["kept"]
        tot_past += st["past_slot_rows_dropped"]
        tot_pre += st["pre_slot_rows_dropped"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": path.relative_to(data_root).as_posix(),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(kept),
            "date": d["date"], "source_rows": st["rows"], "rows_not_in_slot_dropped": st["rows"] - st["kept"],
            "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(blob).hexdigest(),
        })
        print(f"{d['date']} rows={st['rows']} inslot={st['kept']} dropped={st['dropped_fraction']:.3f} "
              f"(past={st['past_slot_rows_dropped']} pre={st['pre_slot_rows_dropped']}) "
              f"sentries={st['sentries_present']} p50={st['p50']} max={st['max']}")
    idx_path = Path(args.index)
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    with idx_path.open("w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    fr = sorted(v["dropped_fraction"] for v in per_day.values() if v["rows"])
    stats = {
        "dataset_id": DATASET_ID, "pinned_days": len(dates), "samples": len(index_rows),
        "empty_days": empty_days, "source_rows": tot_rows, "values": tot_kept, "bytes": 2 * tot_kept,
        "past_slot_rows_dropped": tot_past, "pre_slot_rows_dropped": tot_pre,
        "dropped_fraction_overall": round((tot_rows - tot_kept) / tot_rows, 6),
        "dropped_fraction_per_day_min_median_max": [fr[0], fr[len(fr) // 2], fr[-1]],
        "days_with_fewer_than_4_sentries": [k for k, v in per_day.items() if v["rows"] and v["sentries_present"] < 4],
        "kept_by_sentry": dict(sorted(sentry_tot.items())), "per_day": per_day,
    }
    st_path = Path(args.stats)
    st_path.parent.mkdir(parents=True, exist_ok=True)
    st_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"build samples={len(index_rows)} values={tot_kept} bytes={2 * tot_kept} source_rows={tot_rows} "
          f"dropped_overall={stats['dropped_fraction_overall']} per_day_min/med/max="
          f"{stats['dropped_fraction_per_day_min_median_max']} empty_days={len(empty_days)}")


# ----------------------------------------------------------------- verify --


def verify_day(slot, wall, prop):
    """Independent path: reinterpret each INT32 as UInt32 via struct, select rows by an index
    list, range-check, and serialise with int.to_bytes."""
    idx = [i for i in range(len(slot)) if slot[i] - wall[i] == 0]
    out = bytearray()
    vals = []
    for i in idx:
        u = struct.unpack("<I", struct.pack("<i", prop[i]))[0]
        if u >= SLOT_MS:
            die(f"verify: in-slot value {u} outside [0, {SLOT_MS})")
        vals.append(u)
        out += u.to_bytes(2, "little")
    kept_slots = [slot[i] for i in idx]
    if kept_slots != sorted(kept_slots):
        die("verify: kept rows are not in non-decreasing slot order")
    return vals, bytes(out)


def cmd_verify(args):
    recipe_dir = Path(args.recipe_dir)
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        die(f"manifest must declare exactly one primary series {SERIES_ID}")
    ser = prim[0]
    for k, v in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little")):
        if ser.get(k) != v:
            die(f"manifest series {k}={ser.get(k)!r}, expected {v!r}")
    index = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        die("duplicate sample_path in index")
    stats = json.loads(Path(args.stats).read_text())
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.relative_to(data_root).as_posix() for p in out_dir.glob("*.bin"))
    if on_disk != sorted(by_path):
        die("sample files on disk differ from the index")
    dates = read_dates(recipe_dir)
    if len(dates) != EXPECTED_DAYS:
        die(f"dates.tsv lists {len(dates)} days, expected {EXPECTED_DAYS}")
    expect_days = [d for d in dates if d["rows"] > 0]
    if len(index) != len(expect_days):
        die(f"index has {len(index)} samples, expected one per non-empty pinned day ({len(expect_days)})")
    all_vals = collections.Counter()
    counts = []
    tot_vals = tot_rows = 0
    for d in expect_days:
        day_dir = downloads / d["date"]
        sch, cols = validate_footer((day_dir / "footer.bin").read_bytes(), d["date"], d["size"], d["rows"])
        raw = {n: pq.read_chunk((day_dir / f"{n}.bin").read_bytes(), cols[n], sch[n]) for n in FETCH}
        for n in raw["meta_client_name"]:
            m = SENTRY_RE.match(n)
            if not m or m.group(1).decode() not in FLEET:
                die(f"{d['date']}: row from unexpected client {n!r}")
        vals, blob = verify_day(raw["slot"], raw["wallclock_slot"], raw["propagation_slot_start_diff"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{d['date']}.bin"
        r = by_path.get(rel)
        if r is None:
            die(f"{d['date']}: sample missing from index")
        if (data_root / rel).read_bytes() != blob:
            die(f"{d['date']}: sample bytes differ from the independent re-derivation")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(blob), "value_count": len(vals), "date": d["date"],
                "source_rows": d["rows"], "rows_not_in_slot_dropped": d["rows"] - len(vals),
                "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                die(f"{d['date']}: index field {k}={r.get(k)!r}, expected {v!r}")
        c = collections.Counter(vals)
        if len(c) < 2:
            die(f"{d['date']}: constant sample")
        top = c.most_common(1)[0][1]
        if top / len(vals) >= 0.05:
            die(f"{d['date']}: one value fills {top / len(vals):.1%} of the sample")
        if len(vals) >= 1000 and len(c) < 200:
            die(f"{d['date']}: only {len(c)} distinct values in {len(vals)}")
        if stats["per_day"][d["date"]]["kept"] != len(vals):
            die(f"{d['date']}: ingest_stats kept count differs")
        all_vals.update(c)
        counts.append(len(vals))
        tot_vals += len(vals)
        tot_rows += d["rows"]
    if stats.get("values") != tot_vals or stats.get("source_rows") != tot_rows or stats.get("samples") != len(index):
        die("ingest_stats.json totals differ from the re-derivation")
    if stats.get("empty_days") != [d["date"] for d in dates if d["rows"] == 0]:
        die("ingest_stats.json empty_days differ from dates.tsv")
    total_bytes = 2 * tot_vals
    if ser.get("sample_count") != len(index) or ser.get("total_size_bytes") != total_bytes:
        die(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
            f"!= realized {len(index)}/{total_bytes}")
    med = statistics.median(counts)
    if tot_vals < 10_000 and total_bytes < 100_000:
        die("below the aggregate floor")
    if med < 1000:
        die(f"median sample {med} values is below 1000")
    if total_bytes > 1_000_000_000:
        die("primary output exceeds 1 GB")
    if len(all_vals) < 2000:
        die(f"only {len(all_vals)} distinct values overall")
    over8 = sum(n for v, n in all_vals.items() if v > 255)
    if over8 / tot_vals < 0.9:
        die(f"only {over8 / tot_vals:.1%} of values exceed 255 (hollow 16-bit)")
    print(f"verify ok samples={len(index)} values={tot_vals} bytes={total_bytes} median={med} "
          f"distinct={len(all_vals)} over_u8={over8 / tot_vals:.4f} source_rows={tot_rows}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    for name, fn, first in (("plan", cmd_plan, "footer"), ("check", cmd_check, "day_dir")):
        p = sub.add_parser(name)
        p.add_argument(first)
        p.add_argument("day")
        p.add_argument("size", type=int)
        p.add_argument("rows", type=int)
        p.set_defaults(fn=fn)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        for a in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats"):
            p.add_argument(a, required=True)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    try:
        args.fn(args)
    except pq.ParquetError as e:
        die(str(e))


if __name__ == "__main__":
    main()
