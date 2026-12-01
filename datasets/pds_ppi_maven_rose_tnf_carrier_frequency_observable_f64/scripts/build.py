"""Build MAVEN ROSE TNF DT16 two-way X-band carrier-frequency samples (local files only).

usage: build.py <recipe_dir> <data_root>
"""

import collections
import hashlib
import json
import math
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tnf  # noqa: E402

DATASET_ID = "pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64"
SERIES_ID = "rcv_carr_obs_twoway_xband_f64"


def die(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path):
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(head, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sources = read_tsv(os.path.join(recipe_dir, "sources.tsv"))
    fetched_path = os.path.join(dl, "dt16_tables.tsv")
    if not os.path.exists(fetched_path):
        die(f"{fetched_path} missing: run download.sh first")
    fetched = {r["product_id"]: r for r in read_tsv(fetched_path)}
    if set(fetched) != {s["product_id"] for s in sources}:
        die("dt16_tables.tsv does not cover exactly the pinned products")

    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    if os.path.isdir(os.path.join(data_root, "samples", DATASET_ID)):
        shutil.rmtree(os.path.join(data_root, "samples", DATASET_ID))
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    rows = []
    drops = collections.Counter()
    prdx_all = collections.Counter()
    vld_mode_all = collections.Counter()
    stations = collections.Counter()
    products_without_sample = []
    short_groups = []
    parallel_dups = []
    ul_band0_kept = 0
    big_dev = []  # (sample, n values > 1 MHz from sample median)
    d2_medians = []
    total_records = 0
    f32_exact = 0

    for s in sources:
        pid = s["product_id"]
        name = os.path.basename(s["rel_stem"])
        lab = tnf.parse_label(os.path.join(dl, "labels", name + ".xml"))
        if lab["file_size"] != int(s["dat_bytes"]):
            die(f"{pid}: label file_size != pinned")
        f = fetched[pid]
        t = lab["dt16"]
        if int(f["dt16_offset"]) != t["offset"] or int(f["dt16_records"]) != t["records"]:
            die(f"{pid}: dt16_tables.tsv disagrees with label")
        with open(os.path.join(dl, "dt16", name + ".dt16.bin"), "rb") as fh:
            blob = fh.read()
        if hashlib.sha256(blob).hexdigest() != f["sha256"]:
            die(f"{pid}: DT16 table sha256 mismatch")

        # A table may interleave several receiver channels of one station
        # (same time tags, different dl_chan_num): each (dl_dss_id,
        # dl_chan_num) stream is checked and emitted on its own.
        groups = collections.OrderedDict()
        prev_t = {}
        ordinal = collections.Counter()
        for r in tnf.iter_records(blob, lab):
            tt = tnf.abs_time(r["year"], r["doy"], r["sec"])
            key = (r["dl_dss_id"], r["dl_chan_num"])
            if key in prev_t and tt <= prev_t[key]:
                die(f"{pid}: record {r['i']} time not strictly increasing in stream {key}")
            prev_t[key] = tt
            ordinal[key] += 1
            total_records += 1
            prdx_all[r["prdx_mode"]] += 1
            vld_mode_all[r["vld_dop_mode"]] += 1
            why = tnf.drop_reason(r)
            if why is not None:
                drops[why] += 1
                continue
            groups.setdefault(key, []).append((ordinal[key], tt, r))

        # One channel per (product, station): parallel receiver channels of the
        # same station track the same downlink (same instants, values within
        # ~0.1-0.3 mHz), so only the channel with the most kept records is
        # emitted (tie: lowest dl_chan_num). A non-emitted channel that holds
        # >= MIN_SAMPLE_RECORDS kept time tags absent from the emitted one
        # would be genuinely different material: fatal.
        eligible = collections.defaultdict(list)
        for (dss, chan), recs in groups.items():
            if len(recs) >= tnf.MIN_SAMPLE_RECORDS:
                eligible[dss].append((chan, recs))
        skip = set()
        for dss, chans in eligible.items():
            if len(chans) < 2:
                continue
            chans.sort(key=lambda c: (-len(c[1]), c[0]))
            best_chan, best_recs = chans[0]
            best_t = {x[1] for x in best_recs}
            for chan, recs in chans[1:]:
                unique = sum(1 for x in recs if x[1] not in best_t)
                if unique >= tnf.MIN_SAMPLE_RECORDS:
                    die(f"{pid}: DSS {dss} channel {chan} has {unique} kept time tags not in "
                        f"emitted channel {best_chan}: not a parallel duplicate")
                skip.add((dss, chan))
                drops["parallel_channel_duplicate"] += len(recs)
                parallel_dups.append((pid, dss, chan, len(recs), best_chan, unique))

        emitted = 0
        for (dss, chan), recs in groups.items():
            if len(recs) < tnf.MIN_SAMPLE_RECORDS:
                short_groups.append((pid, dss, chan, len(recs)))
                drops["short_station_group"] += len(recs)
                continue
            if (dss, chan) in skip:
                continue
            ul_band0_kept += sum(1 for x in recs if x[2]["ul_band"] == 0)
            vals = [x[2]["rcv_carr_obs"] for x in recs]
            payload = struct.pack(f"<{len(vals)}d", *vals)
            stored = struct.unpack(f"<{len(vals)}d", payload)
            if any(not math.isfinite(v) for v in stored):
                die(f"{pid}: non-finite stored value")
            f32_exact += sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
            srt = sorted(stored)
            med = srt[len(srt) // 2]
            n_dev = sum(1 for v in stored if abs(v - med) > 1e6)
            d2 = sorted(abs(stored[i + 1] - 2 * stored[i] + stored[i - 1]) for i in range(1, len(stored) - 1))
            d2_medians.append(d2[len(d2) // 2])
            segments = 1 + sum(1 for a, b in zip(recs, recs[1:]) if b[0] != a[0] + 1)
            gaps = [b[1] - a[1] for a, b in zip(recs, recs[1:])]
            n_gap = sum(1 for g in gaps if g != 1.0)
            fname = f"{name}_dss{dss:02d}_ch{chan:02d}.f64"
            if n_dev:
                big_dev.append((fname, n_dev))
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, fname)
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            r0, r1 = recs[0][2], recs[-1][2]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "product_id": pid,
                "source_dat": s["rel_stem"] + ".dat",
                "dl_dss_id": dss,
                "dl_chan_num": chan,
                "start_utc": tnf.iso(r0["year"], r0["doy"], r0["sec"]),
                "stop_utc": tnf.iso(r1["year"], r1["doy"], r1["sec"]),
                "dt16_records": t["records"],
                "two_way_segments": segments,
                "time_steps_not_1s": n_gap,
                "max_time_step_s": max(gaps) if gaps else 0.0,
                "min": min(stored),
                "max": max(stored),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            stations[dss] += 1
            emitted += 1
        if emitted == 0:
            products_without_sample.append(pid)

    if not rows:
        die("no samples emitted")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "products": len(sources),
        "dt16_records_total": total_records,
        "samples": len(rows),
        "values_kept": sum(counts),
        "bytes_kept": 8 * sum(counts),
        "median_values_per_sample": counts[len(counts) // 2],
        "min_values_per_sample": counts[0],
        "max_values_per_sample": counts[-1],
        "dropped_records_by_reason": dict(sorted(drops.items())),
        "prdx_mode_counts_all_records": {str(k): v for k, v in sorted(prdx_all.items())},
        "vld_dop_mode_counts_all_records": {str(k): v for k, v in sorted(vld_mode_all.items())},
        "samples_by_dl_dss_id": {str(k): v for k, v in sorted(stations.items())},
        "products_without_sample": products_without_sample,
        "short_station_groups": short_groups,
        "parallel_channel_duplicates_pid_dss_chan_n_emittedchan_uniquetimes": parallel_dups,
        "kept_values_with_ul_band_0": ul_band0_kept,
        "samples_with_values_over_1MHz_from_median": big_dev,
        "values_over_1MHz_from_sample_median": sum(n for _, n in big_dev),
        "per_sample_median_abs_d2_hz_min_median_max": [
            min(d2_medians), sorted(d2_medians)[len(d2_medians) // 2], max(d2_medians)],
        "float32_exact_values": f32_exact,
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("products_without_sample", "short_station_groups")}, sort_keys=True))
    print(f"last_stop_utc={max(r['stop_utc'] for r in rows)} first_start_utc={min(r['start_utc'] for r in rows)}")
    print(f"products_without_sample={len(products_without_sample)} short_station_groups={len(short_groups)}")


if __name__ == "__main__":
    main()
