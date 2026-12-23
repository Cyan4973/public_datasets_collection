"""Build: decode the 24 DAM5H monitor files of the local 8633hm46p5-1.zip and
write one raw uint8 sample per kept tube channel (one fly): its CT per-minute
total beam-crossing counts over the whole recorded run, in stored minute order.
"""
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dam_parse_a as A  # noqa: E402
import dam_pins as P  # noqa: E402

DATA_ROOT = os.environ["DATA_ROOT"]
ZIP = os.path.join(os.environ["DOWNLOAD_DIR"], P.ZIP_NAME)
SERIES_DIR = os.path.join(os.environ["SAMPLES_DIR"], P.SERIES_ID)
INDEX = os.path.join(os.environ["INDEX_DIR"], "samples.jsonl")
STATS = os.path.join(os.environ["FILTER_DIR"], "ingest_stats.json")


def load_monitor_info(z):
    text = z.read(P.member_name(P.MONITOR_INFO)).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if rows[0] != P.MONITOR_INFO_HEADER:
        sys.exit("monitor info header %r" % rows[0])
    info = {r[0]: dict(zip(rows[0], r)) for r in rows[1:] if r}
    if sorted(info) != sorted(P.MONITORS):
        sys.exit("monitor info lists %r" % sorted(info))
    return info


def main():
    if os.path.getsize(ZIP) != P.ZIP_SIZE:
        sys.exit("zip size mismatch; re-run download.sh")
    if os.path.isdir(SERIES_DIR):
        shutil.rmtree(SERIES_DIR)
    os.makedirs(SERIES_DIR)
    rows, stats, digests = [], {"monitors": {}, "dropped_channels": []}, {}
    with zipfile.ZipFile(ZIP) as z:
        info = load_monitor_info(z)
        for mon in P.MONITORS:
            crc, cs, us, off = P.MEMBERS[mon + ".txt"]
            zi = z.getinfo(P.monitor_member(mon))
            if (zi.CRC, zi.compress_size, zi.file_size, zi.header_offset) != (crc, cs, us, off):
                sys.exit("member pins changed: " + mon)
            data = z.read(zi)
            try:
                rec = A.parse_monitor(data, P.monitor_number(mon), P.N_CHANNELS, P.MAX_VALUE)
            except A.ParseError as e:
                sys.exit("%s: %s" % (mon, e))
            meta = info[mon]
            kept = 0
            for c, series in enumerate(rec["channels"], 1):
                nonzero = len(series) - series.count(0)
                distinct = len(set(series))
                if nonzero < P.MIN_NONZERO_MINUTES:
                    stats["dropped_channels"].append({"monitor_id": mon, "channel": c, "nonzero_minutes": nonzero, "sum": sum(series)})
                    continue
                if distinct < P.MIN_DISTINCT_VALUES:
                    sys.exit("%s ch%02d: only %d distinct values" % (mon, c, distinct))
                dig = hashlib.sha256(series).hexdigest()
                if dig in digests:
                    sys.exit("%s ch%02d duplicates %s" % (mon, c, digests[dig]))
                digests[dig] = "%s ch%02d" % (mon, c)
                name = P.sample_name(mon, c)
                path = os.path.join(SERIES_DIR, name)
                with open(path, "wb") as f:
                    f.write(series)
                kept += 1
                rows.append({
                    "dataset_id": P.DATASET_ID,
                    "series_id": P.SERIES_ID,
                    "sample_path": os.path.relpath(path, DATA_ROOT),
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(series),
                    "value_count": len(series),
                    "role": "primary",
                    "monitor_id": mon,
                    "channel": c,
                    "genotype": meta["genotype"],
                    "age": meta["age"],
                    "sex": meta["sex"],
                    "first_minute": A.minute_to_iso(rec["first_minute"]),
                    "last_minute": A.minute_to_iso(rec["last_minute"]),
                    "gap_count": rec["gap_count"],
                    "missing_minutes": rec["missing_minutes"],
                    "min": min(series),
                    "max": max(series),
                    "distinct_values": distinct,
                    "zero_fraction": round(series.count(0) / len(series), 6),
                    "sha256": dig,
                })
            stats["monitors"][mon] = {
                "genotype": meta["genotype"], "age": meta["age"], "sex": meta["sex"],
                "ct_rows": rec["ct_rows"],
                "first_minute": A.minute_to_iso(rec["first_minute"]),
                "last_minute": A.minute_to_iso(rec["last_minute"]),
                "gap_count": rec["gap_count"], "missing_minutes": rec["missing_minutes"],
                "type_counts": rec["type_counts"], "channels_kept": kept,
            }
            print("%-15s ct_rows=%d %s..%s gaps=%d missing=%d kept=%d/32 max=%d" % (
                mon, rec["ct_rows"], A.minute_to_iso(rec["first_minute"]), A.minute_to_iso(rec["last_minute"]),
                rec["gap_count"], rec["missing_minutes"], kept, max(max(s) for s in rec["channels"])))
    with open(INDEX + ".tmp", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(INDEX + ".tmp", INDEX)
    total = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    stats.update({"sample_count": len(rows), "total_size_bytes": total,
                  "median_value_count": vc[len(vc) // 2] if vc else 0,
                  "min_nonzero_minutes_rule": P.MIN_NONZERO_MINUTES})
    with open(STATS, "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("dropped channels: %d %s" % (len(stats["dropped_channels"]),
          ["%s:ch%02d" % (d["monitor_id"], d["channel"]) for d in stats["dropped_channels"]]))
    print("samples=%d total_size_bytes=%d median_values=%d" % (len(rows), total, stats["median_value_count"]))


if __name__ == "__main__":
    main()
