#!/usr/bin/env python3
"""Independent re-derivation and checks for the Madrid URB intensity samples.

Does not import the build code. It re-reads every pinned ZIP member with the
csv module (';' delimiter, quote handling by csv), parses fecha with
datetime.fromisoformat, re-applies the same missing-value / dedup / ordering /
inclusion policy with a separate implementation, and then byte-compares every
sample file, checks the index rows, the ingest tallies, the manifest counts,
the repository floors, non-degeneracy and the absence of a hidden lattice.
Synchronized publisher fill (run starts shared by >= 50 detectors) is found
with a separate run-start scan, and duplicate measurement points with
random-band hashing (not the build's fixed-window hashing); verify also fails
if >= 20 kept detectors still share a fill-run start slot or if any two
emitted samples of one month are >= 95 % slot-aligned equal.
"""
import argparse
import calendar
import collections
import csv
import datetime
import hashlib
import io
import json
import os
import random
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "madrid_urb_traffic_detector_15min_intensity_u16"
SERIES_ID = "urb_detector_15min_intensity_vehph_u16"
HEADER = ["id", "fecha", "tipo_elem", "intensidad", "ocupacion", "carga", "vmed", "error", "periodo_integracion"]
MIN_COVERAGE = 0.90
MAX_FILL = 0.80
STUCK_RUN = 16
DEAD_RUN = 96
SPIKE_ABS = 10000
SPIKE_REL = 3
SPIKE_REL_FLOOR = 2000
SYNC_FILL_RUN = 5
SYNC_FILL_MIN_DETECTORS = 50
SYNC_GUARD_DETECTORS = 20   # post-build guard: fewer than 20 kept detectors may share a fill-run start slot
DUP_EQUAL_SHARE = 0.95
LSH_BANDS = 64              # verify's own duplicate candidate generation: random 6-slot bands
LSH_BAND_SLOTS = 6
LSH_SEED = 20261219


def fallback_date(year):
    """EU DST fall-back: the last Sunday of October."""
    d = datetime.date(year, 10, 31)
    return d - datetime.timedelta(days=(d.weekday() - 6) % 7)


def exclusion_reason(slots, values, anomalous, n_slots):
    """Separate implementation of the detector-month inclusion policy."""
    n = len(values)
    if anomalous:
        return "integration_anomaly"
    if n < MIN_COVERAGE * n_slots:
        return "low_coverage"
    counts = collections.Counter(values)
    if len(counts) < 2:
        return "constant"
    if counts.most_common(1)[0][1] >= MAX_FILL * n:
        return "single_value_fill"
    # run lengths via run-start detection
    longest = {True: 0, False: 0}
    start = 0
    for i in range(1, n + 1):
        if i == n or slots[i] - slots[i - 1] != 1 or values[i] != values[start]:
            key = values[start] != 0
            longest[key] = max(longest[key], i - start)
            start = i
    if longest[True] >= STUCK_RUN:
        return "stuck_run"
    if longest[False] >= DEAD_RUN:
        return "dead_day"
    ranked = sorted(values)
    p99 = ranked[int(0.99 * (n - 1))]
    if ranked[-1] > SPIKE_ABS or (ranked[-1] > SPIKE_REL * p99 and ranked[-1] >= SPIKE_REL_FLOOR):
        return "spike"
    return None


def run_starts(slots, values, min_len):
    """{start_slot: (first_index, length)} for maximal runs of >= min_len consecutive slots of one non-zero value."""
    out = {}
    start = 0
    n = len(values)
    for i in range(1, n + 1):
        if i == n or slots[i] != slots[i - 1] + 1 or values[i] != values[start]:
            if values[start] != 0 and i - start >= min_len:
                out[slots[start]] = (start, i - start)
            start = i
    return out


def lsh_duplicates(series, n_slots, label):
    """Pairs (low, high, share) with >= DUP_EQUAL_SHARE slot-aligned equality, via random-band hashing."""
    rng = random.Random(f"{LSH_SEED}-{label}")
    bands = [sorted(rng.sample(range(n_slots), LSH_BAND_SLOTS)) for _ in range(LSH_BANDS)]
    buckets = collections.defaultdict(set)
    for ident, bucket in series.items():
        for b, band in enumerate(bands):
            key = tuple(bucket.get(slot) for slot in band)
            if None in key or 0 in key:
                continue
            buckets[(b, key)].add(ident)
    candidates = set()
    for members in buckets.values():
        ordered = sorted(members)
        for x in range(len(ordered)):
            for y in range(x + 1, len(ordered)):
                candidates.add((ordered[x], ordered[y]))
    pairs = []
    for low, high in sorted(candidates):
        a, b = series[low], series[high]
        common = a.keys() & b.keys()
        share = sum(1 for slot in common if a[slot] == b[slot]) / len(common) if common else 0.0
        if share >= DUP_EQUAL_SHARE:
            pairs.append((low, high, share))
    return pairs, len(candidates)


def fail(message):
    raise SystemExit(f"FATAL: {message}")


def is_int(text):
    body = text[1:] if text.startswith("-") else text
    return body.isascii() and body.isdigit()


def rederive_month(zip_path, member_name, year, month):
    days = calendar.monthrange(year, month)[1]
    start = datetime.datetime(year, month, 1)
    n_slots = days * 96
    per_detector = collections.defaultdict(dict)  # id -> {slot: value}; first occurrence wins
    tally = collections.Counter()
    gt15_dates = collections.Counter()
    anomalous = set()
    fallback = fallback_date(year) if month == 10 else None
    with zipfile.ZipFile(zip_path) as archive:
        with archive.open(member_name) as raw:
            text = io.TextIOWrapper(io.BufferedReader(raw, buffer_size=1 << 22), encoding="latin-1", newline="")
            reader = csv.reader(text, delimiter=";", quotechar='"')
            if next(reader) != HEADER:
                fail(f"{member_name}: header mismatch")
            for row in reader:
                if not row:
                    continue
                tally["rows"] += 1
                if len(row) != 9:
                    tally["malformed_rows"] += 1
                    continue
                ident, fecha, tipo, intensidad, _ocup, _carga, _vmed, error, periodo = row
                tally[f"tipo:{tipo}"] += 1
                if tipo != "URB":
                    continue
                tally["urb_rows"] += 1
                try:
                    stamp = datetime.datetime.fromisoformat(fecha)
                except ValueError:
                    stamp = None
                if not (ident.isascii() and ident.isdigit()) or not is_int(intensidad) or not (periodo.isascii() and periodo.isdigit()) \
                        or stamp is None or len(fecha) != 19:
                    tally["urb_malformed_rows"] += 1
                    continue
                if error != "N":
                    tally["urb_dropped_error_flag"] += 1
                    continue
                value = int(intensidad)
                if value < 0:
                    tally["urb_dropped_negative_missing"] += 1
                    continue
                if value > 0xFFFF:
                    tally["urb_rows_over_uint16"] += 1
                    value = 0xFFFF
                if int(periodo) == 0:
                    tally["urb_dropped_periodo_zero"] += 1
                    continue
                if (stamp.year, stamp.month) != (year, month):
                    tally["urb_dropped_out_of_month"] += 1
                    continue
                if stamp.second or stamp.microsecond or stamp.minute % 15:
                    tally["urb_dropped_off_grid"] += 1
                    continue
                slot = int((stamp - start).total_seconds()) // 900
                if not 0 <= slot < n_slots:
                    fail(f"slot {slot} outside month")
                tally["urb_rows_accepted"] += 1
                if int(periodo) > 15:
                    tally["urb_accepted_periodo_gt15_rows"] += 1
                    gt15_dates[stamp.date().isoformat()] += 1
                    if stamp.date() == fallback and datetime.time(2, 0) <= stamp.time() <= datetime.time(3, 0):
                        tally["urb_periodo_gt15_dst_rows"] += 1
                    else:
                        tally["urb_periodo_gt15_anomaly_rows"] += 1
                        anomalous.add(int(ident))
                bucket = per_detector[int(ident)]
                if slot in bucket:
                    tally["urb_duplicate_rows_dropped"] += 1
                else:
                    bucket[slot] = value
    return per_detector, n_slots, tally, gt15_dates, anomalous


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--resources", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = args.data_root

    with open(args.resources, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        resources = [dict(zip(header, line.rstrip("\n").split("\t"))) for line in handle if line.strip()]
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as handle:
        index_rows = [json.loads(line) for line in handle if line.strip()]
    index_by_path = {row["sample_path"]: row for row in index_rows}
    if len(index_by_path) != len(index_rows):
        fail("duplicate sample_path in index")
    with open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="utf-8") as handle:
        stats = json.load(handle)

    expected_paths = []
    all_counts = collections.Counter()
    for resource in resources:
        label = resource["month"]
        mm, yyyy = label.split("-")
        zip_path = os.path.join(root, "downloads", DATASET_ID, f"{label}.zip")
        if not os.path.isfile(zip_path) or os.path.getsize(zip_path) != int(resource["size_bytes"]):
            fail(f"{zip_path} missing or wrong size")
        print(f"verify {label}", flush=True)
        per_detector, n_slots, tally, gt15_dates, anomalous = rederive_month(zip_path, resource["member"], int(yyyy), int(mm))
        recorded = stats["months"][label]
        checks = {
            "rows": tally["rows"],
            "urb_rows": tally["urb_rows"],
            "urb_rows_accepted": tally["urb_rows_accepted"],
            "urb_duplicate_rows_dropped": tally["urb_duplicate_rows_dropped"],
            "urb_malformed_rows": tally["urb_malformed_rows"],
            "urb_dropped_error_flag": tally["urb_dropped_error_flag"],
            "urb_dropped_negative_missing": tally["urb_dropped_negative_missing"],
            "urb_dropped_periodo_zero": tally["urb_dropped_periodo_zero"],
            "urb_accepted_periodo_gt15_rows": tally["urb_accepted_periodo_gt15_rows"],
            "urb_periodo_gt15_dst_rows": tally["urb_periodo_gt15_dst_rows"],
            "urb_periodo_gt15_anomaly_rows": tally["urb_periodo_gt15_anomaly_rows"],
            "urb_rows_over_uint16": tally["urb_rows_over_uint16"],
            "urb_dropped_out_of_month": tally["urb_dropped_out_of_month"],
            "urb_dropped_off_grid": tally["urb_dropped_off_grid"],
            "urb_detectors_seen": len(per_detector),
            "slots_in_month": n_slots,
        }
        for key, value in checks.items():
            if recorded.get(key) != value:
                fail(f"{label}: tally {key} build={recorded.get(key)} verify={value}")
        tipo = {k[5:]: v for k, v in tally.items() if k.startswith("tipo:")}
        if recorded["rows_by_tipo_elem"] != dict(sorted(tipo.items())):
            fail(f"{label}: tipo_elem tallies differ {recorded['rows_by_tipo_elem']} vs {tipo}")
        kept = 0
        excluded = collections.Counter()
        # synchronized publisher constant fill: run starts shared by >= 50 detectors (all detectors seen)
        start_count = collections.Counter()
        detector_runs = {}
        for ident, bucket in per_detector.items():
            slots = sorted(bucket)
            starts = run_starts(slots, [bucket[slot] for slot in slots], SYNC_FILL_RUN)
            if starts:
                detector_runs[ident] = (slots, starts)
                start_count.update(starts.keys())
        flagged = {slot for slot, count in start_count.items() if count >= SYNC_FILL_MIN_DETECTORS}
        sync_rows = {}
        slot_rows = collections.Counter()
        for ident, (slots, starts) in detector_runs.items():
            removed = 0
            for slot0, (first, length) in starts.items():
                if slot0 in flagged:
                    slot_rows[str(slot0)] += length
                    for slot in slots[first:first + length]:
                        del per_detector[ident][slot]
                    removed += length
            if removed:
                sync_rows[ident] = removed
        recorded_flagged = {int(key.split()[0]): value for key, value in recorded["sync_fill_flagged_slots"].items()}
        if recorded_flagged != {slot: start_count[slot] for slot in flagged}:
            fail(f"{label}: sync-fill flagged slots build={recorded_flagged} verify={ {s_: start_count[s_] for s_ in flagged} }")
        if recorded["urb_dropped_sync_fill_rows"] != sum(sync_rows.values()) or recorded["sync_fill_detectors"] != len(sync_rows):
            fail(f"{label}: sync-fill rows/detectors build={recorded['urb_dropped_sync_fill_rows']}/{recorded['sync_fill_detectors']} "
                 f"verify={sum(sync_rows.values())}/{len(sync_rows)}")
        if recorded["sync_fill_rows_by_flagged_slot"] != dict(slot_rows):
            fail(f"{label}: sync-fill rows by slot build={recorded['sync_fill_rows_by_flagged_slot']} verify={dict(slot_rows)}")
        passing = {}
        for ident, bucket in sorted(per_detector.items()):
            slots = sorted(bucket)
            values = [bucket[slot] for slot in slots]
            reason = exclusion_reason(slots, values, ident in anomalous, n_slots)
            if reason:
                excluded[reason] += 1
            else:
                passing[ident] = bucket
        dup_pairs, dup_candidates = lsh_duplicates(passing, n_slots, label)
        recorded_pairs = [(low, high) for low, high, _ in recorded["duplicate_pairs"]]
        if recorded_pairs != [(low, high) for low, high, _ in dup_pairs]:
            fail(f"{label}: duplicate pairs build={recorded_pairs} verify={[(lo, hi, round(sh, 4)) for lo, hi, sh in dup_pairs]} "
                 f"({dup_candidates} LSH candidates)")
        dup_excluded = {high for _, high, _ in dup_pairs}
        if dup_excluded:
            excluded["duplicate"] = len(dup_excluded)
        kept_series = {ident: bucket for ident, bucket in passing.items() if ident not in dup_excluded}
        guard_starts = collections.Counter()
        for ident, bucket in sorted(kept_series.items()):
            slots = sorted(bucket)
            values = [bucket[slot] for slot in slots]
            guard_starts.update(run_starts(slots, values, SYNC_FILL_RUN).keys())
            n = len(values)
            counts = collections.Counter(values)
            kept += 1
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{yyyy}-{mm}_{ident:06d}.bin"
            expected_paths.append(rel)
            payload = struct.pack(f"<{n}H", *values)
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                fail(f"missing sample {rel}")
            with open(path, "rb") as handle:
                actual = handle.read()
            if actual != payload:
                fail(f"byte mismatch {rel} (sha256 actual {hashlib.sha256(actual).hexdigest()[:16]} expected {hashlib.sha256(payload).hexdigest()[:16]})")
            row = index_by_path.get(rel)
            if row is None:
                fail(f"sample {rel} not indexed")
            want = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
                "month": f"{yyyy}-{mm}", "detector_id": ident, "slots_in_month": n_slots,
                "min": min(values), "max": max(values),
            }
            for key, value in want.items():
                if row.get(key) != value:
                    fail(f"index {rel}: {key}={row.get(key)!r} expected {value!r}")
            all_counts.update(counts)
        if recorded["detector_months_kept"] != kept or recorded["detector_months_excluded"] != dict(sorted(excluded.items())):
            fail(f"{label}: kept/excluded build={recorded['detector_months_kept']}/{recorded['detector_months_excluded']} verify={kept}/{dict(excluded)}")
        if guard_starts and max(guard_starts.values()) >= SYNC_GUARD_DETECTORS:
            slot, count = guard_starts.most_common(1)[0]
            fail(f"{label}: {count} kept detectors start a >= {SYNC_FILL_RUN}-slot constant run at slot {slot} (synchronized fill survived)")
        survivors = lsh_duplicates(kept_series, n_slots, label + "-kept")[0]  # fresh band draw
        if survivors:
            fail(f"{survivors[:5]}: {label}: two emitted samples are >= {DUP_EQUAL_SHARE:.0%} slot-aligned equal")
        print(f"{label}: sync-fill slots {sorted(flagged)} rows dropped {sum(sync_rows.values())} on {len(sync_rows)} detectors; "
              f"duplicate pairs {[(lo, hi, round(sh, 4)) for lo, hi, sh in dup_pairs]} of {dup_candidates} LSH candidates; "
              f"largest kept run-start cluster {max(guard_starts.values()) if guard_starts else 0}")
        if gt15_dates:
            print(f"{label}: accepted rows with periodo_integracion > 15 by date: {dict(sorted(gt15_dates.items()))}; "
                  f"DST fall-back hour {tally['urb_periodo_gt15_dst_rows']}, anomaly {tally['urb_periodo_gt15_anomaly_rows']} rows on {len(anomalous)} detectors (excluded)")
        print(f"{label}: rows={tally['rows']} urb_rows={tally['urb_rows']} accepted={tally['urb_rows_accepted']} detectors={len(per_detector)} kept={kept} excluded={dict(excluded)}", flush=True)
        del per_detector

    if sorted(expected_paths) != sorted(index_by_path):
        extra = set(index_by_path) - set(expected_paths)
        fail(f"index/sample set mismatch; {len(extra)} unexpected index rows")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{name}" for name in os.listdir(sample_dir)}
    if on_disk != set(expected_paths):
        fail(f"sample directory holds {len(on_disk)} files, expected {len(expected_paths)}")
    if any(entry != SERIES_ID for entry in os.listdir(os.path.join(root, "samples", DATASET_ID))):
        fail("unexpected entries in the sample root")

    total_values = sum(all_counts.values())
    total_bytes = 2 * total_values
    counts_sorted = sorted(row["value_count"] for row in index_rows)
    median = counts_sorted[len(counts_sorted) // 2] if len(counts_sorted) % 2 else (counts_sorted[len(counts_sorted) // 2 - 1] + counts_sorted[len(counts_sorted) // 2]) / 2
    if not (total_values >= 10000 or total_bytes >= 100000) or median < 1000:
        fail(f"floor not met: values={total_values} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB")
    nonzero = sum(c for v, c in all_counts.items() if v > 0)
    div2 = sum(c for v, c in all_counts.items() if v > 0 and v % 2 == 0) / nonzero
    div4 = sum(c for v, c in all_counts.items() if v > 0 and v % 4 == 0) / nonzero
    div12 = sum(c for v, c in all_counts.items() if v > 0 and v % 12 == 0) / nonzero
    if div2 > 0.9 or div4 > 0.5 or div12 > 0.3:
        fail(f"hidden lattice suspected: nonzero div2={div2:.3f} div4={div4:.3f} div12={div12:.3f}")
    if max(all_counts) > SPIKE_ABS:
        fail(f"stored value {max(all_counts)} above the spike ceiling")
    if len(all_counts) < 100:
        fail(f"only {len(all_counts)} distinct values overall")

    with open(args.manifest, "rb") as handle:
        manifest = tomllib.load(handle)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    if series[0]["sample_count"] != len(index_rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(index_rows)}/{total_bytes}")
    realized = stats["realized"]
    if realized["samples"] != len(index_rows) or realized["values"] != total_values or realized["max_value"] != max(all_counts):
        fail("ingest_stats realized block disagrees with verify")
    print(json.dumps({
        "verify": "ok", "samples": len(index_rows), "values": total_values, "bytes": total_bytes, "median_values": median,
        "max": max(all_counts), "zero_share": round(all_counts.get(0, 0) / total_values, 6),
        "nonzero_div2": round(div2, 4), "nonzero_div4": round(div4, 4), "nonzero_div12": round(div12, 4),
        "distinct_values": len(all_counts),
    }))


if __name__ == "__main__":
    sys.exit(main())
