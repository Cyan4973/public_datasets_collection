"""Build uint8 departure-delay samples from the Rijden de Treinen train archive.

Usage: python3 -I rdt_delay.py build <DATA_ROOT>

One sample per monthly file services-YYYY-MM.csv.gz (2023-01..2026-11, 47
files): the 'Stop:Departure delay' column (whole minutes) of every kept row,
in the publisher's file order (service, then stop), one uint8 per row.

Row rules, applied in this order (the first matching rule counts the drop):
  1. a row without exactly 20 fields                   -> fatal
  2. replacement service: Service:Type containing 'bus' or 'ipv trein'
     (case-insensitive, dots ignored)  -> drop (rail-replacement
     buses 'Stopbus/Snelbus/Taxibus ipv trein' and 'Metro ipv trein' / 'Metro i.p.v. trein')
  3. Service:Completely cancelled == 'true'            -> drop
  4. Stop:Departure cancelled == 'true'                -> drop (delay is a filler 0)
  5. Stop:Departure delay empty                        -> drop (no departure
     scheduled, i.e. the terminal stop)
  6. delay not an integer literal                      -> fatal
  7. delay < 0 or > 255                                -> drop and count (fatal above 1e-3 of candidates)
  8. NO-REAL-TIME GROUP (per month, over the rows kept by 1-7): a
     (Service:Company, Service:Type) group with >= 1,000 rows and a zero
     share >= 0.999 is dropped entirely (no real-time coverage; every delay
     is a placeholder 0). Data-driven, not a hardcoded list.
  9. FEED OUTAGE (per month, over the rows kept by 1-8): rows are grouped by
     the scheduled-departure hour key Stop:Departure time[:13] (published
     local string, e.g. '2024-07-09T06'); every row in an hour with >= 300
     rows and a zero share >= 0.95 is dropped (feed outage, all stops read 0).
 10. otherwise keep int(delay) as one uint8, in file order.
Cancel flags must be 'true', 'false' or empty (fatal otherwise). A kept row's
Stop:Departure time must start with YYYY-MM-DDTHH (fatal otherwise).
All stops of international services (ICE, Eurostar, Nightjet, EuroCity,
European Sleeper) are kept, including foreign stops, in every month.
"""
import csv
import gzip
import hashlib
import json
import multiprocessing
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "rijdendetreinen_nl_train_departure_delay_minutes_u8"
SERIES_ID = "departure_delay_minutes_u8"
EXPECTED_FILES = 47
COL_TYPE, COL_COMPANY, COL_COMPLETE_CANC = 2, 3, 5
COL_DEP_TIME, COL_DEP_DELAY, COL_DEP_CANC = 14, 15, 16
FLAGS = {"true", "false", ""}
INT_RE = re.compile(r"^-?\d+$")
HOUR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}")
MIN_KEPT = 500_000
MAX_OUT_OF_RANGE_FRACTION = 1e-3
GROUP_MIN_ROWS, GROUP_ZERO_SHARE = 1_000, 0.999
HOUR_MIN_ROWS, HOUR_ZERO_SHARE = 300, 0.95


def build_month(args):
    src, out = args
    counts = {
        "rows_total": 0, "rows_replacement_dropped": 0, "rows_service_cancelled_dropped": 0,
        "rows_departure_cancelled_dropped": 0, "rows_no_departure_dropped": 0,
        "rows_out_of_range_dropped": 0, "rows_no_realtime_group_dropped": 0,
        "rows_feed_outage_dropped": 0,
    }
    oor = []
    # Buffered first pass: candidate rows after rules 1-7.
    vals = bytearray()
    gids = []
    hours = []
    group_ids = {}
    with gzip.open(src, "rt", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header[COL_TYPE] != "Service:Type" or header[COL_COMPANY] != "Service:Company" \
                or header[COL_COMPLETE_CANC] != "Service:Completely cancelled" \
                or header[COL_DEP_TIME] != "Stop:Departure time" \
                or header[COL_DEP_DELAY] != "Stop:Departure delay" or header[COL_DEP_CANC] != "Stop:Departure cancelled":
            raise SystemExit(f"{src.name}: unexpected header {header}")
        for row in reader:
            counts["rows_total"] += 1
            if len(row) != 20:
                raise SystemExit(f"{src.name}: row {counts['rows_total']} has {len(row)} fields")
            stype = row[COL_TYPE]
            if row[COL_COMPLETE_CANC] not in FLAGS or row[COL_DEP_CANC] not in FLAGS:
                raise SystemExit(f"{src.name}: unexpected cancel flag in row {counts['rows_total']}: {row}")
            lt = stype.lower().replace(".", "")
            if "bus" in lt or "ipv trein" in lt:
                counts["rows_replacement_dropped"] += 1
                continue
            if row[COL_COMPLETE_CANC] == "true":
                counts["rows_service_cancelled_dropped"] += 1
                continue
            if row[COL_DEP_CANC] == "true":
                counts["rows_departure_cancelled_dropped"] += 1
                continue
            d = row[COL_DEP_DELAY]
            if d == "":
                counts["rows_no_departure_dropped"] += 1
                continue
            if not INT_RE.match(d):
                raise SystemExit(f"{src.name}: non-integer departure delay {d!r} in row {counts['rows_total']}")
            v = int(d)
            if v < 0 or v > 255:
                counts["rows_out_of_range_dropped"] += 1
                if len(oor) < 50:
                    oor.append(v)
                continue
            t = row[COL_DEP_TIME]
            if not HOUR_RE.match(t):
                raise SystemExit(f"{src.name}: bad departure time {t!r} in row {counts['rows_total']}")
            key = (row[COL_COMPANY], stype)
            g = group_ids.get(key)
            if g is None:
                g = group_ids[key] = len(group_ids)
            vals.append(v)
            gids.append(g)
            hours.append(t[:13])
    n_cand = len(vals)
    if counts["rows_out_of_range_dropped"] > MAX_OUT_OF_RANGE_FRACTION * n_cand:
        raise SystemExit(f"{src.name}: {counts['rows_out_of_range_dropped']} out-of-range delays (examples {oor[:10]})")

    # Rule 8: no-real-time (company, type) groups.
    g_n = [0] * len(group_ids)
    g_z = [0] * len(group_ids)
    for v, g in zip(vals, gids):
        g_n[g] += 1
        if v == 0:
            g_z[g] += 1
    names = {g: key for key, g in group_ids.items()}
    drop_group = [g_n[g] >= GROUP_MIN_ROWS and g_z[g] >= GROUP_ZERO_SHARE * g_n[g] for g in range(len(group_ids))]
    dropped_groups = [{"company": names[g][0], "type": names[g][1], "rows": g_n[g], "zero_rows": g_z[g]}
                      for g in range(len(group_ids)) if drop_group[g]]
    dropped_groups.sort(key=lambda r: (-r["rows"], r["company"], r["type"]))

    # Rule 9: feed-outage hours over the rows surviving rule 8.
    h_n = {}
    h_z = {}
    for v, g, h in zip(vals, gids, hours):
        if drop_group[g]:
            continue
        h_n[h] = h_n.get(h, 0) + 1
        if v == 0:
            h_z[h] = h_z.get(h, 0) + 1
    drop_hours = {h for h, c in h_n.items() if c >= HOUR_MIN_ROWS and h_z.get(h, 0) >= HOUR_ZERO_SHARE * c}
    dropped_hours = [{"hour": h, "rows": h_n[h], "zero_rows": h_z.get(h, 0)} for h in sorted(drop_hours)]
    max_hour_zero_share_kept = max((h_z.get(h, 0) / c for h, c in h_n.items()
                                    if c >= HOUR_MIN_ROWS and h not in drop_hours), default=0.0)

    buf = bytearray()
    hist = [0] * 256
    kept_types = {}
    type_of = {g: names[g][1] for g in names}
    for v, g, h in zip(vals, gids, hours):
        if drop_group[g]:
            counts["rows_no_realtime_group_dropped"] += 1
            continue
        if h in drop_hours:
            counts["rows_feed_outage_dropped"] += 1
            continue
        buf.append(v)
        hist[v] += 1
        st = type_of[g]
        kept_types[st] = kept_types.get(st, 0) + 1
    del vals, gids, hours

    n = len(buf)
    if n < MIN_KEPT:
        raise SystemExit(f"{src.name}: only {n} kept values")
    distinct = sum(1 for c in hist if c)
    zero_fraction = hist[0] / n
    if distinct < 20 or max(hist) >= 0.95 * n:
        raise SystemExit(f"{src.name}: degenerate (distinct={distinct}, top fraction={max(hist) / n:.4f})")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".bin.tmp")
    tmp.write_bytes(bytes(buf))
    tmp.replace(out)
    lo = next(i for i in range(256) if hist[i])
    hi = max(i for i in range(256) if hist[i])
    return {
        "source_file": src.name,
        "month": src.name[len("services-"):len("services-") + 7],
        "value_count": n,
        "sha256": hashlib.sha256(buf).hexdigest(),
        "min": lo, "max": hi, "distinct_values": distinct,
        "zero_fraction": round(zero_fraction, 6),
        "out_of_range_examples": oor,
        "dropped_no_realtime_groups": dropped_groups,
        "dropped_feed_outage_hours": dropped_hours,
        "max_hour_zero_share_kept": round(max_hour_zero_share_kept, 4),
        "kept_service_types": dict(sorted(kept_types.items(), key=lambda kv: -kv[1])),
        **counts,
    }


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        raise SystemExit(__doc__)
    root = Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    inv = [l.split("\t") for l in (dl / "download_inventory.tsv").read_text().splitlines()[1:] if l.strip()]
    if len(inv) != EXPECTED_FILES:
        raise SystemExit(f"inventory lists {len(inv)} files, expected {EXPECTED_FILES}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    jobs = []
    for name, size, sha, *_ in inv:
        src = dl / "services" / name
        if src.stat().st_size != int(size):
            raise SystemExit(f"{name}: size changed since download validation")
        jobs.append((src, sample_dir / name.replace(".csv.gz", ".bin")))
    with ProcessPoolExecutor(max_workers=12, mp_context=multiprocessing.get_context("fork")) as ex:
        results = list(ex.map(build_month, jobs))
    index_rows = []
    total_values = 0
    counter_keys = ("rows_total", "rows_replacement_dropped", "rows_service_cancelled_dropped",
                    "rows_departure_cancelled_dropped", "rows_no_departure_dropped",
                    "rows_out_of_range_dropped", "rows_no_realtime_group_dropped", "rows_feed_outage_dropped")
    for (src, out), r in zip(jobs, results):
        rel = out.relative_to(root).as_posix()
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": r["value_count"],
            "value_count": r["value_count"], "sha256": r["sha256"],
            "source_file": r["source_file"], "month": r["month"],
            "min": r["min"], "max": r["max"], "distinct_values": r["distinct_values"],
            "zero_fraction": r["zero_fraction"],
        }
        row.update({k: r[k] for k in counter_keys})
        index_rows.append(row)
        total_values += r["value_count"]
        groups = ";".join(f"{g['company']}/{g['type']}:{g['rows']}" for g in r["dropped_no_realtime_groups"]) or "-"
        hrs = r["dropped_feed_outage_hours"]
        hr_s = f"{len(hrs)}h[{hrs[0]['hour']}..{hrs[-1]['hour']}]" if hrs else "0h"
        print(f"{r['source_file']}: kept={r['value_count']} rows={r['rows_total']} zero={r['zero_fraction']:.4f} "
              f"max={r['max']} repl={r['rows_replacement_dropped']} svc_canc={r['rows_service_cancelled_dropped']} "
              f"dep_canc={r['rows_departure_cancelled_dropped']} no_dep={r['rows_no_departure_dropped']} "
              f"oor={r['rows_out_of_range_dropped']} no_rt={r['rows_no_realtime_group_dropped']} ({groups}) "
              f"outage={r['rows_feed_outage_dropped']} {hr_s} max_kept_hour_zero={r['max_hour_zero_share_kept']}",
              flush=True)
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(results, indent=1, sort_keys=True) + "\n")
    print(f"samples={len(index_rows)} total_values={total_values} total_bytes={total_values}")


if __name__ == "__main__":
    main()
