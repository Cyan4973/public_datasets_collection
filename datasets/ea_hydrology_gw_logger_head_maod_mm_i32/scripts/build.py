#!/usr/bin/env python3
"""Build one little-endian int32 sample of hourly groundwater head (integer
millimetres above Ordnance Datum Newlyn) per kept EA logged groundwater
measure, from the locally stored readings.csv bodies.

Row rules (a dropped row is a gap, never filled):
  * value empty                                   -> dropped (count: empty)
  * quality not in {Good, Estimated, Unchecked}   -> dropped (Suspect, Missing,
                                                     anything else; counted)
  * dateTime not on the hour (HH:00:00)           -> dropped (off_hour); this
    keeps the hourly instants of 15-minute eras and drops readings of loggers
    clocked off the hour, so every sample sits on one hourly lattice
  * value -> exact integer mm via Decimal(value) * 1000; a value with
    sub-millimetre digits rejects the whole measure (never rounded)
Measure rules (whole measure rejected, never clipped):
  no body / no kept row; duplicate kept dateTime; any non-exact value;
  fewer than 10,000 kept values; any kept value < 65,536 mm or > 2^31-1;
  fewer than 100 distinct values; one value holding more than half the sample;
  coarse_lattice_segment: any index-aligned block of 168 kept values
    (values[168*i:168*(i+1)], trailing partial block ignored) consisting only
    of multiples of 5 mm (a 10 mm / 5 mm logger-resolution era);
  non_hourly_cadence: fewer than half of the consecutive kept steps are
    exactly 3600 s.
Copy rule: among measures passing the rules, by decreasing kept count (ties:
notation), a measure is dropped when at least half of its kept midnight
(T00:00:00) readings are identical (same dateTime, same mm) to those of an
already retained measure.
"""
import argparse
import array
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import shutil
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

DATASET_ID = "ea_hydrology_gw_logger_head_maod_mm_i32"
SERIES_ID = "gw_logged_hourly_head_maod_mm_i32"
HEADER = ["dateTime", "value", "quality"]
KEEP_QUALITY = {"Good", "Estimated", "Unchecked"}
MIN_VALUES = 10_000
MIN_VALUE = 65_536
MAX_VALUE = (1 << 31) - 1
MIN_DISTINCT = 100
MAX_MODE_SHARE = 0.5
COPY_NUM, COPY_DEN = 1, 2
REPORT_FRACTION = 0.05
BLOCK = 168                    # one week of hourly values
COARSE_STEP = 5                # mm; blocks entirely on this lattice are coarse eras
MIN_HOURLY_SHARE = 0.5


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]


def read_rows(mdir: Path) -> tuple[list[list[str]], dict]:
    """Rows of every stored window body, in window (= dateTime) order."""
    done = json.loads((mdir / "DONE.json").read_text(encoding="utf-8"))
    rows: list[list[str]] = []
    for w in sorted(done["windows"], key=lambda w: w["lo"]):
        raw = (mdir / w["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != w["sha256"]:
            raise SystemExit(f"{mdir.name}/{w['file']}: sha256 differs from DONE.json")
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        text = raw.decode("utf-8")
        if not text.strip():
            continue
        reader = csv.reader(io.StringIO(text))
        if next(reader) != HEADER:
            raise SystemExit(f"{mdir.name}/{w['file']}: unexpected header")
        part = list(reader)
        if len(part) != w["rows"]:
            raise SystemExit(f"{mdir.name}/{w['file']}: row count differs from DONE.json")
        rows.extend(part)
    return rows, done


def process(meta: dict, mdir: Path) -> dict:
    rec = {"notation": meta["notation"], "decision": "", "reason": ""}
    rows, done = read_rows(mdir)
    rec["windows"] = len(done["windows"])
    drops = Counter()
    kept_quality = Counter()
    decimals = Counter()
    times: list[str] = []
    values: list[int] = []
    bad_value = ""
    for row in rows:
        t, v, q = row
        if not v:
            drops["empty"] += 1
            continue
        if q not in KEEP_QUALITY:
            drops["quality_" + (q or "blank")] += 1
            continue
        if not t.endswith(":00:00"):
            drops["off_hour"] += 1
            continue
        mm = Decimal(v) * 1000
        if mm != mm.to_integral_value():
            bad_value = v
            break
        values.append(int(mm))
        times.append(t)
        kept_quality[q] += 1
        decimals[len(v.split(".")[1]) if "." in v else 0] += 1
    rec.update(rows=len(rows), kept=len(values), drops=dict(sorted(drops.items())),
               kept_quality=dict(sorted(kept_quality.items())),
               value_decimals={str(k): c for k, c in sorted(decimals.items())})
    if bad_value:
        rec.update(decision="rejected", reason=f"sub_mm_value:{bad_value}")
        return rec
    if not values:
        rec.update(decision="rejected", reason="no_kept_values")
        return rec
    if any(b <= a for a, b in zip(times, times[1:])):
        rec.update(decision="rejected", reason="duplicate_or_unordered_datetime")
        return rec
    vmin, vmax = min(values), max(values)
    counts = Counter(values)
    mode_value, mode_count = counts.most_common(1)[0]
    rec.update(first=times[0], last=times[-1], min=vmin, max=vmax, distinct=len(counts),
               mode_share=round(mode_count / len(values), 6))
    if len(values) < MIN_VALUES:
        reason = f"too_few_values:{len(values)}"
    elif vmin < MIN_VALUE:
        reason = f"min_below_65536:{vmin}"
    elif vmax > MAX_VALUE:
        reason = f"max_above_int32:{vmax}"
    elif len(counts) < MIN_DISTINCT:
        reason = f"too_few_distinct:{len(counts)}"
    elif mode_count / len(values) > MAX_MODE_SHARE:
        reason = f"mode_share:{mode_count / len(values):.3f}"
    else:
        reason = ""
    if reason:
        rec.update(decision="rejected", reason=reason)
        return rec
    t0 = [dt.datetime.fromisoformat(t) for t in times]
    steps = [int((b - a).total_seconds()) for a, b in zip(t0, t0[1:])]
    deltas = [b - a for a, b in zip(values, values[1:])]
    hourly = sum(1 for s in steps if s == 3600)
    rec.update(
        multiple_of_10_share=round(sum(1 for v in values if v % 10 == 0) / len(values), 6),
        multiple_of_5_share=round(sum(1 for v in values if v % 5 == 0) / len(values), 6),
        hourly_share=round(hourly / max(1, len(steps)), 6),
    )
    coarse = [i for i in range(len(values) // BLOCK)
              if all(v % COARSE_STEP == 0 for v in values[BLOCK * i:BLOCK * (i + 1)])]
    if coarse:
        rec.update(decision="rejected", reason=f"coarse_lattice_segment:{len(coarse)}_blocks_first@{times[BLOCK * coarse[0]]}")
        return rec
    if hourly * 2 < len(steps):
        rec.update(decision="rejected", reason=f"non_hourly_cadence:{hourly / len(steps):.3f}")
        return rec
    rec.update(
        decision="candidate",
        hourly_steps=hourly,
        gap_runs=sum(1 for s in steps if s != 3600),
        missing_hours=sum(s // 3600 - 1 for s in steps if s != 3600),
        zero_delta_fraction=round(sum(1 for d in deltas if d == 0) / max(1, len(deltas)), 6),
        max_abs_delta=max((abs(d) for d in deltas), default=0),
    )
    rec["_values"] = values
    rec["_midnight"] = {t[:10]: v for t, v in zip(times, values) if t.endswith("T00:00:00")}
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    dl = data / "downloads" / DATASET_ID / "readings"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    flt_dir = data / "filtered" / DATASET_ID
    measures = read_tsv(recipe / "measures.tsv")

    recs = []
    for i, meta in enumerate(measures):
        mdir = dl / meta["notation"]
        if not (mdir / "DONE.json").exists():
            raise SystemExit(f"missing download for {meta['notation']} (run download.sh)")
        rec = process(meta, mdir)
        recs.append(rec)
        if (i + 1) % 25 == 0:
            print(f"  processed {i + 1}/{len(measures)}", flush=True)

    # Copy rule on midnight readings.
    cands = sorted((r for r in recs if r["decision"] == "candidate"), key=lambda r: (-r["kept"], r["notation"]))
    inverted: dict[tuple, list[int]] = defaultdict(list)
    retained: list[dict] = []
    dup_lines = []
    for r in cands:
        mid = r["_midnight"]
        hits = Counter()
        for key in mid.items():
            for j in inverted.get(key, ()):
                hits[j] += 1
        n = len(mid)
        copy_of = ""
        for j, c in sorted(hits.items(), key=lambda kv: (-kv[1], kv[0])):
            if n and c / n >= REPORT_FRACTION:
                dup_lines.append(f"{r['notation']}\t{retained[j]['notation']}\t{n}\t{c}\t{c / n:.4f}")
            if not copy_of and n and c * COPY_DEN >= n * COPY_NUM:
                copy_of = retained[j]["notation"]
        if copy_of:
            r.update(decision="rejected", reason=f"copy_of:{copy_of}")
            continue
        r["decision"] = "kept"
        k = len(retained)
        retained.append(r)
        for key in mid.items():
            inverted[key].append(k)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    flt_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = total_values = 0
    kept = 0
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as idx:
        for meta, r in zip(measures, recs):
            if r["decision"] != "kept":
                continue
            arr = array.array("i", r["_values"])
            if sys.byteorder != "little":
                arr.byteswap()
            payload = arr.tobytes()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{meta['sample_name']}.bin"
            (data / rel).write_bytes(payload)
            done = json.loads((dl / meta["notation"] / "DONE.json").read_text(encoding="utf-8"))
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(arr),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "measure": meta["notation"],
                "station_label": meta["label"],
                "wiski_id": meta["wiski_id"],
                "datum_m": float(meta["datum_m"]),
                "aquifer": meta["aquifer"],
                "first_datetime": r["first"],
                "last_datetime": r["last"],
                "min": r["min"],
                "max": r["max"],
                "distinct_values": r["distinct"],
                "mode_share": r["mode_share"],
                "multiple_of_10_share": r["multiple_of_10_share"],
                "multiple_of_5_share": r["multiple_of_5_share"],
                "hourly_share": r["hourly_share"],
                "zero_delta_fraction": r["zero_delta_fraction"],
                "max_abs_delta": r["max_abs_delta"],
                "hourly_steps": r["hourly_steps"],
                "gap_runs": r["gap_runs"],
                "missing_hours": r["missing_hours"],
                "source_rows": r["rows"],
                "dropped_rows": r["drops"],
                "kept_quality": r["kept_quality"],
                "value_decimals": r["value_decimals"],
                "source_windows": [[w["lo"], w["hi"], w["rows"], w["sha256"]] for w in sorted(done["windows"], key=lambda w: w["lo"])],
                "source_body_bytes": done["body_bytes"],
            }
            idx.write(json.dumps(row, ensure_ascii=False) + "\n")
            total_bytes += len(payload)
            total_values += len(arr)
            kept += 1
    with (flt_dir / "measure_decisions.tsv").open("w", encoding="utf-8") as f:
        f.write("notation\tdecision\treason\tsource_rows\tkept_rows\tmin\tmax\n")
        for r in recs:
            f.write(f"{r['notation']}\t{r['decision']}\t{r['reason']}\t{r.get('rows', 0)}\t{r.get('kept', 0)}\t"
                    f"{r.get('min', '')}\t{r.get('max', '')}\n")
    with (flt_dir / "duplicates.tsv").open("w", encoding="utf-8") as f:
        f.write("measure\tretained_measure\tmidnight_readings\tidentical\tfraction\n")
        for line in dup_lines:
            f.write(line + "\n")
    reasons = Counter(r["reason"].split(":")[0] or r["decision"] for r in recs)
    print(f"decisions: {dict(sorted(reasons.items()))}")
    print(f"kept_samples={kept} total_values={total_values} total_bytes={total_bytes}")
    if kept == 0:
        raise SystemExit("no sample kept")


if __name__ == "__main__":
    main()
