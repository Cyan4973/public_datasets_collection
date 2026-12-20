#!/usr/bin/env python3
"""Build uint16 15-minute intensity samples, one per URB detector-month.

Streams each pinned monthly ZIP member line by line (never extracted to disk),
keeps tipo_elem == URB rows, applies the missing-value policy documented in
manifest.toml, deduplicates (id, fecha) keeping the first row in source order,
sorts each detector by fecha, drops synchronized publisher constant-fill runs
(>= 5 identical non-zero slots starting at a slot shared by >= 50 detectors),
applies the coverage/degeneracy filters, drops duplicate measurement points
(>= 95 % slot-aligned equal to a lower id) and writes one little-endian uint16
file per remaining detector-month.
"""
import argparse
import bisect
import calendar
import collections
import io
import json
import os
import re
import shutil
import sys
import zipfile
from array import array

DATASET_ID = "madrid_urb_traffic_detector_15min_intensity_u16"
SERIES_ID = "urb_detector_15min_intensity_vehph_u16"
EXPECTED_HEADER = b'id;"fecha";"tipo_elem";"intensidad";"ocupacion";"carga";"vmed";"error";periodo_integracion'
MIN_COVERAGE = 0.90
MAX_FILL = 0.80
MAX_MALFORMED_SHARE = 0.001
STUCK_RUN = 16          # >= 16 consecutive slots (4 h) of one identical non-zero value
DEAD_RUN = 96           # >= 96 consecutive slots (one day) of zeros
SPIKE_ABS = 10000       # veh/h; physically implausible for an urban measurement point
SPIKE_REL = 3           # value > SPIKE_REL * p99 of the detector-month ...
SPIKE_REL_FLOOR = 2000  # ... and >= this many veh/h
SYNC_FILL_RUN = 5            # a run of >= 5 consecutive slots holding one identical non-zero value ...
SYNC_FILL_MIN_DETECTORS = 50  # ... that starts at a slot where >= 50 detectors start such a run = publisher fill
DUP_EQUAL_SHARE = 0.95       # detector-months equal on >= 95 % of common slots are duplicate measurement points
DUP_WINDOWS = (500, 1200, 2000, 2500)  # candidate generation: hash of fully present 60-slot windows
DUP_WINDOW_LEN = 60
FECHA_RE = re.compile(rb"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")
INT_RE = re.compile(rb"^-?\d+$")
ID_RE = re.compile(rb"^\d+$")


def unquote(field):
    if len(field) >= 2 and field[:1] == b'"' and field[-1:] == b'"':
        return field[1:-1]
    return field


def load_resources(path):
    rows = []
    with open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def dst_fallback_day(year, month):
    """Day of the EU DST fall-back (last Sunday of October) if in this month, else None."""
    if month != 10:
        return None
    return max(d for d in range(25, 32) if calendar.weekday(year, 10, d) == 6)


def ingest_month(zip_path, member_name, year, month):
    days = calendar.monthrange(year, month)[1]
    fallback_day = dst_fallback_day(year, month)
    anomalous = set()
    slots_in_month = days * 96
    tally = collections.Counter()
    tipo_rows = collections.Counter()
    error_drops = collections.Counter()
    periodo_hist = collections.Counter()
    detectors = {}
    with zipfile.ZipFile(zip_path) as archive:
        with archive.open(member_name) as raw_member, io.BufferedReader(raw_member, buffer_size=1 << 22) as member:
            header = member.readline().rstrip(b"\r\n")
            if header != EXPECTED_HEADER:
                raise SystemExit(f"FATAL: unexpected header {header!r}")
            for raw in member:
                line = raw.rstrip(b"\r\n")
                if not line:
                    tally["blank_lines"] += 1
                    continue
                tally["rows"] += 1
                fields = line.split(b";")
                if len(fields) != 9:
                    tally["malformed_rows"] += 1
                    continue
                tipo = unquote(fields[2])
                tipo_rows[tipo.decode("ascii", "replace")] += 1
                if tipo != b"URB":
                    continue
                tally["urb_rows"] += 1
                ident = fields[0]
                intensidad = unquote(fields[3])
                error = unquote(fields[7])
                periodo = fields[8]
                fecha = FECHA_RE.match(unquote(fields[1]))
                if not ID_RE.match(ident) or not INT_RE.match(intensidad) or not ID_RE.match(periodo) or fecha is None:
                    tally["urb_malformed_rows"] += 1
                    continue
                if error != b"N":
                    error_drops[error.decode("ascii", "replace")] += 1
                    tally["urb_dropped_error_flag"] += 1
                    continue
                value = int(intensidad)
                if value < 0:
                    tally["urb_dropped_negative_missing"] += 1
                    continue
                if value > 65535:
                    # Only glitch rows exceed uint16 (seen once, 67914 veh/h on one detector);
                    # the detector-month is excluded as a spike, so cap the stored row value.
                    tally["urb_rows_over_uint16"] += 1
                    value = 65535
                p = int(periodo)
                if p < 1:
                    tally["urb_dropped_periodo_zero"] += 1
                    continue
                y, mo, d, hh, mi, ss = (int(g) for g in fecha.groups())
                if (y, mo) != (year, month) or not 1 <= d <= days or hh > 23:
                    tally["urb_dropped_out_of_month"] += 1
                    continue
                if ss != 0 or mi % 15 != 0:
                    tally["urb_dropped_off_grid"] += 1
                    continue
                periodo_hist[p] += 1
                slot = (d - 1) * 96 + hh * 4 + mi // 15
                key = int(ident)
                if p > 15:
                    if d == fallback_day and (hh == 2 or (hh == 3 and mi == 0)):
                        tally["urb_periodo_gt15_dst_rows"] += 1
                    else:
                        tally["urb_periodo_gt15_anomaly_rows"] += 1
                        anomalous.add(key)
                entry = detectors.get(key)
                if entry is None:
                    entry = detectors[key] = (array("H"), array("H"))
                entry[0].append(slot)
                entry[1].append(value)
                tally["urb_rows_accepted"] += 1
    if tally["urb_malformed_rows"] > MAX_MALFORMED_SHARE * max(1, tally["urb_rows"]):
        raise SystemExit(f"FATAL: {tally['urb_malformed_rows']} malformed URB rows out of {tally['urb_rows']}")
    if tally["malformed_rows"] > MAX_MALFORMED_SHARE * max(1, tally["rows"]):
        raise SystemExit(f"FATAL: {tally['malformed_rows']} malformed rows out of {tally['rows']}")
    return detectors, slots_in_month, tally, tipo_rows, error_drops, periodo_hist, anomalous


def finalize(slots, values):
    """Keep the first row per slot in source order, then order by slot."""
    first = {}
    duplicates = 0
    for slot, value in zip(slots, values):
        if slot in first:
            duplicates += 1
        else:
            first[slot] = value
    order = array("H", sorted(first))
    ordered = array("H", (first[slot] for slot in order))
    return order, ordered, duplicates


def longest_runs(order, ordered):
    """Longest run of one identical non-zero value and longest zero run, over consecutive slots."""
    best_nonzero = best_zero = 0
    run = 0
    for i, value in enumerate(ordered):
        if i and order[i] == order[i - 1] + 1 and value == ordered[i - 1]:
            run += 1
        else:
            run = 1
        if value:
            best_nonzero = max(best_nonzero, run)
        else:
            best_zero = max(best_zero, run)
    return best_nonzero, best_zero


def fill_runs(order, ordered):
    """(first_index, end_index) of maximal runs of >= SYNC_FILL_RUN consecutive slots with one non-zero value."""
    runs = []
    i = 0
    n = len(ordered)
    while i < n:
        j = i + 1
        while j < n and order[j] == order[j - 1] + 1 and ordered[j] == ordered[i]:
            j += 1
        if ordered[i] and j - i >= SYNC_FILL_RUN:
            runs.append((i, j))
        i = j
    return runs


def remove_sync_fill(finalized):
    """Drop every row of a fill run that starts at a slot shared by >= SYNC_FILL_MIN_DETECTORS detectors."""
    runs_by_detector = {}
    starts = collections.Counter()
    for ident, (order, ordered) in finalized.items():
        runs = fill_runs(order, ordered)
        if runs:
            runs_by_detector[ident] = runs
            for i, _ in runs:
                starts[order[i]] += 1
    flagged = {slot: count for slot, count in starts.items() if count >= SYNC_FILL_MIN_DETECTORS}
    dropped_rows = {}
    rows_by_slot = collections.Counter()
    for ident, runs in runs_by_detector.items():
        drop = set()
        for i, j in runs:
            if finalized[ident][0][i] in flagged:
                drop.update(range(i, j))
                rows_by_slot[finalized[ident][0][i]] += j - i
        if drop:
            order, ordered = finalized[ident]
            keep = [k for k in range(len(order)) if k not in drop]
            finalized[ident] = (array("H", (order[k] for k in keep)), array("H", (ordered[k] for k in keep)))
            dropped_rows[ident] = len(drop)
    return flagged, dropped_rows, rows_by_slot


def aligned_equal_share(a, b):
    """Share of the common slots where two (order, ordered) series hold the same value."""
    (oa, va), (ob, vb) = a, b
    i = j = common = equal = 0
    while i < len(oa) and j < len(ob):
        if oa[i] == ob[j]:
            common += 1
            equal += va[i] == vb[j]
            i += 1
            j += 1
        elif oa[i] < ob[j]:
            i += 1
        else:
            j += 1
    return equal / common if common else 0.0


def find_duplicates(passing):
    """Pairs (low, high, share) of passing detector-months equal on >= DUP_EQUAL_SHARE of common slots."""
    buckets = collections.defaultdict(list)
    for ident, (order, ordered) in passing.items():
        for start in DUP_WINDOWS:
            pos = bisect.bisect_left(order, start)
            end = pos + DUP_WINDOW_LEN - 1
            if end < len(order) and order[pos] == start and order[end] == start + DUP_WINDOW_LEN - 1:
                buckets[(start, ordered[pos:end + 1].tobytes())].append(ident)
    candidates = set()
    for idents in buckets.values():
        for x in range(len(idents)):
            for y in range(x + 1, len(idents)):
                candidates.add((min(idents[x], idents[y]), max(idents[x], idents[y])))
    pairs = []
    for low, high in sorted(candidates):
        share = aligned_equal_share(passing[low], passing[high])
        if share >= DUP_EQUAL_SHARE:
            pairs.append((low, high, share))
    return pairs, len(candidates)


def has_spike(ordered):
    ranked = sorted(ordered)
    p99 = ranked[int(0.99 * (len(ranked) - 1))]
    top = ranked[-1]
    return top > SPIKE_ABS or (top > SPIKE_REL * p99 and top >= SPIKE_REL_FLOOR)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("FATAL: this builder writes native arrays and requires a little-endian host")
    data_root = args.data_root
    sample_dir = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for path in (sample_dir, index_dir):
        if os.path.isdir(path):
            shutil.rmtree(path)
    os.makedirs(os.path.join(sample_dir, SERIES_ID))
    os.makedirs(index_dir)
    os.makedirs(filtered_dir, exist_ok=True)

    index_rows = []
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "min_coverage": MIN_COVERAGE, "max_fill": MAX_FILL,
             "stuck_run": STUCK_RUN, "dead_run": DEAD_RUN, "spike_abs": SPIKE_ABS, "spike_rel": SPIKE_REL,
             "spike_rel_floor": SPIKE_REL_FLOOR, "sync_fill_run": SYNC_FILL_RUN,
             "sync_fill_min_detectors": SYNC_FILL_MIN_DETECTORS, "duplicate_equal_share": DUP_EQUAL_SHARE,
             "duplicate_windows": list(DUP_WINDOWS), "duplicate_window_len": DUP_WINDOW_LEN, "months": {}}
    global_values = collections.Counter()
    for resource in load_resources(args.resources):
        month_label = resource["month"]
        mm, yyyy = month_label.split("-")
        year, month = int(yyyy), int(mm)
        zip_path = os.path.join(data_root, "downloads", DATASET_ID, f"{month_label}.zip")
        print(f"ingest {month_label} {zip_path}", flush=True)
        detectors, slots_in_month, tally, tipo_rows, error_drops, periodo_hist, anomalous = ingest_month(zip_path, resource["member"], year, month)
        excluded = collections.Counter()
        kept = 0
        duplicates_total = 0
        finalized = {}
        for ident in sorted(detectors):
            slots, values = detectors[ident]
            order, ordered, duplicates = finalize(slots, values)
            duplicates_total += duplicates
            finalized[ident] = (order, ordered)
        del detectors
        flagged, sync_dropped, sync_rows_by_slot = remove_sync_fill(finalized)
        passing = {}
        for ident in sorted(finalized):
            order, ordered = finalized[ident]
            n = len(ordered)
            coverage = n / slots_in_month
            counts = collections.Counter(ordered)
            top = counts.most_common(1)[0][1] if counts else 0
            if ident in anomalous:
                excluded["integration_anomaly"] += 1
                continue
            if coverage < MIN_COVERAGE:
                excluded["low_coverage"] += 1
                continue
            if len(counts) < 2:
                excluded["constant"] += 1
                continue
            if top >= MAX_FILL * n:
                excluded["single_value_fill"] += 1
                continue
            run_nonzero, run_zero = longest_runs(order, ordered)
            if run_nonzero >= STUCK_RUN:
                excluded["stuck_run"] += 1
                continue
            if run_zero >= DEAD_RUN:
                excluded["dead_day"] += 1
                continue
            if has_spike(ordered):
                excluded["spike"] += 1
                continue
            passing[ident] = (order, ordered)
        dup_pairs, dup_candidates = find_duplicates(passing)
        dup_excluded = {high for _, high, _ in dup_pairs}
        excluded["duplicate"] = len(dup_excluded)
        if not excluded["duplicate"]:
            del excluded["duplicate"]
        for ident in sorted(passing):
            if ident in dup_excluded:
                continue
            order, ordered = passing[ident]
            n = len(ordered)
            coverage = n / slots_in_month
            counts = collections.Counter(ordered)
            name = f"{yyyy}-{mm}_{ident:06d}.bin"
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
            with open(os.path.join(data_root, rel), "wb") as out:
                ordered.tofile(out)
            global_values.update(counts)
            kept += 1
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": 2 * n,
                "value_count": n,
                "month": f"{yyyy}-{mm}",
                "detector_id": ident,
                "slots_in_month": slots_in_month,
                "coverage": round(coverage, 6),
                "min": min(ordered),
                "max": max(ordered),
            })
        kept_ids = {ident for ident in passing if ident not in dup_excluded}
        stats["months"][month_label] = {
            "rows": tally["rows"],
            "rows_by_tipo_elem": dict(sorted(tipo_rows.items())),
            "urb_rows": tally["urb_rows"],
            "urb_rows_accepted": tally["urb_rows_accepted"],
            "urb_duplicate_rows_dropped": duplicates_total,
            "urb_malformed_rows": tally["urb_malformed_rows"],
            "malformed_rows": tally["malformed_rows"],
            "urb_dropped_error_flag": tally["urb_dropped_error_flag"],
            "urb_dropped_error_flag_by_value": dict(sorted(error_drops.items())),
            "urb_dropped_negative_missing": tally["urb_dropped_negative_missing"],
            "urb_dropped_periodo_zero": tally["urb_dropped_periodo_zero"],
            "urb_accepted_periodo_gt15_rows": sum(v for k, v in periodo_hist.items() if k > 15),
            "urb_periodo_gt15_dst_rows": tally["urb_periodo_gt15_dst_rows"],
            "urb_periodo_gt15_anomaly_rows": tally["urb_periodo_gt15_anomaly_rows"],
            "urb_rows_over_uint16": tally["urb_rows_over_uint16"],
            "urb_dropped_out_of_month": tally["urb_dropped_out_of_month"],
            "urb_dropped_off_grid": tally["urb_dropped_off_grid"],
            "urb_accepted_by_periodo_integracion": {str(k): v for k, v in sorted(periodo_hist.items())},
            "slots_in_month": slots_in_month,
            "urb_detectors_seen": len(finalized),
            "detector_months_kept": kept,
            "detector_months_excluded": dict(sorted(excluded.items())),
            "sync_fill_flagged_slots": {f"{slot} ({year:04d}-{month:02d}-{slot // 96 + 1:02d} {slot % 96 // 4:02d}:{slot % 4 * 15:02d})": count
                                        for slot, count in sorted(flagged.items())},
            "sync_fill_rows_by_flagged_slot": {str(slot): sync_rows_by_slot[slot] for slot in sorted(flagged)},
            "urb_dropped_sync_fill_rows": sum(sync_dropped.values()),
            "sync_fill_detectors": len(sync_dropped),
            "sync_fill_rows_in_kept_samples": sum(v for k, v in sync_dropped.items() if k in kept_ids),
            "sync_fill_kept_detector_months": sum(1 for k in sync_dropped if k in kept_ids),
            "duplicate_candidate_pairs": dup_candidates,
            "duplicate_pairs": [[low, high, round(share, 6)] for low, high, share in dup_pairs],
        }
        print(json.dumps({month_label: stats["months"][month_label]}), flush=True)
        del finalized, passing

    total_values = sum(global_values.values())
    nonzero = sum(c for v, c in global_values.items() if v > 0)
    stats["realized"] = {
        "samples": len(index_rows),
        "values": total_values,
        "bytes": 2 * total_values,
        "max_value": max(global_values) if global_values else None,
        "zero_share": round(global_values.get(0, 0) / max(1, total_values), 6),
        "nonzero_div2_share": round(sum(c for v, c in global_values.items() if v > 0 and v % 2 == 0) / max(1, nonzero), 6),
        "nonzero_div4_share": round(sum(c for v, c in global_values.items() if v > 0 and v % 4 == 0) / max(1, nonzero), 6),
        "nonzero_div12_share": round(sum(c for v, c in global_values.items() if v > 0 and v % 12 == 0) / max(1, nonzero), 6),
        "distinct_values": len(global_values),
        "top_values": global_values.most_common(10),
    }
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as out:
        json.dump(stats, out, indent=2, sort_keys=True)
        out.write("\n")
    print(json.dumps({"realized": stats["realized"]}))


if __name__ == "__main__":
    main()
