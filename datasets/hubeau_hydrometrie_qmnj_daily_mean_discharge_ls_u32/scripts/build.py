#!/usr/bin/env python3
"""Build one little-endian uint32 sample of validated daily mean discharge
(QmnJ, integer L/s) per Hub'Eau hydrometric station from the local pages.

Row rules: keep rows whose resultat_obs_elab is non-empty and whose
code_statut is 16 ('Donnée validée'); every other row is dropped (gap, never
filled). Station rules (whole station rejected, never rounded or clipped):
type_station FICTIVE; any retained value non-integral, negative or >= 2^32;
fewer than 3,650 retained values; maximum below 65,536 L/s (would never leave
the uint16 range); fewer than 100 distinct values.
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
import struct
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32"
SERIES_ID = "qmnj_daily_mean_discharge_ls_u32"
BATCH_SIZE = 100
MIN_VALUES = 3650
MIN_MAX = 65536
MIN_DISTINCT = 100
COPY_FRACTION_NUM, COPY_FRACTION_DEN = 1, 2
REPORT_FRACTION = 0.05
VALIDATED = "16"
U32 = 1 << 32
HEADER = ["code_station", "date_obs_elab", "resultat_obs_elab", "code_statut", "code_qualification"]


def load_stations(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def read_page(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8")
    if not text.strip():
        return []
    reader = csv.reader(io.StringIO(text), delimiter=";", quotechar='"')
    header = next(reader)
    if header != HEADER:
        raise SystemExit(f"{path}: unexpected header {header}")
    rows = []
    for row in reader:
        if len(row) != 5:
            raise SystemExit(f"{path}: row with {len(row)} fields: {row}")
        rows.append(row)
    return rows


def decide(meta: dict, rows: list[list[str]]) -> tuple[dict, list[int] | None, list[tuple[str, int]]]:
    info = {"code_station": meta["code_station"], "rows_total": len(rows), "rows_empty": 0,
            "rows_not_validated": 0, "qualification_counts": {}}
    dates: list[dt.date] = []
    values: list[int] = []
    bad = {"non_integral": 0, "negative": 0, "too_large": 0}
    prev = None
    for code, date_text, value_text, statut, qual in rows:
        day = dt.date.fromisoformat(date_text)
        if prev is not None and day <= prev:
            raise SystemExit(f"{code}: dates not strictly increasing at {date_text}")
        prev = day
        if value_text == "":
            info["rows_empty"] += 1
            continue
        if statut != VALIDATED:
            info["rows_not_validated"] += 1
            continue
        try:
            number = Decimal(value_text)
        except InvalidOperation:
            raise SystemExit(f"{code} {date_text}: unparsable result {value_text!r}")
        if number != number.to_integral_value():
            bad["non_integral"] += 1
            continue
        integer = int(number)
        if integer < 0:
            bad["negative"] += 1
            continue
        if integer >= U32:
            bad["too_large"] += 1
            continue
        dates.append(day)
        values.append(integer)
        info["qualification_counts"][qual] = info["qualification_counts"].get(qual, 0) + 1
    info.update(bad)
    info["retained"] = len(values)
    reason = ""
    if not rows:
        reason = "no_qmnj_rows"
    elif meta["type_station"] == "FICTIVE":
        reason = "fictive_station"
    elif bad["non_integral"]:
        reason = "non_integral_value"
    elif bad["negative"]:
        reason = "negative_value"
    elif bad["too_large"]:
        reason = "value_ge_2^32"
    elif len(values) < MIN_VALUES:
        reason = "fewer_than_3650_validated_values"
    elif max(values) < MIN_MAX:
        reason = "max_below_65536"
    elif len(set(values)) < MIN_DISTINCT:
        reason = "fewer_than_100_distinct_values"
    info["decision"] = "rejected" if reason else "kept"
    info["reason"] = reason
    gaps: list[tuple[str, int]] = []
    if values:
        info["first_date"] = dates[0].isoformat()
        info["last_date"] = dates[-1].isoformat()
        span = (dates[-1] - dates[0]).days + 1
        info["span_days"] = span
        info["missing_days"] = span - len(values)
        for a, b in zip(dates, dates[1:]):
            step = (b - a).days
            if step > 1:
                gaps.append(((a + dt.timedelta(days=1)).isoformat(), step - 1))
        info["gap_runs"] = len(gaps)
        info["min"] = min(values)
        info["max"] = max(values)
        info["distinct"] = len(set(values))
    return info, (None if reason else (dates, values)), gaps


def identical_counts(series: list[tuple[array.array, array.array]]) -> dict[tuple[int, int], int]:
    """Exact number of identical non-zero (date, value) pairs for every station pair, year by year."""
    if not series:
        return {}
    first_year = min(dt.date.fromordinal(o[0]).year for o, _ in series)
    last_year = max(dt.date.fromordinal(o[-1]).year for o, _ in series)
    pos = [0] * len(series)
    counts: dict[tuple[int, int], int] = {}
    for year in range(first_year, last_year + 1):
        end = dt.date(year + 1, 1, 1).toordinal()
        buckets: dict[tuple[int, int], list[int]] = {}
        for i, (ords, vals) in enumerate(series):
            j = pos[i]
            n = len(ords)
            while j < n and ords[j] < end:
                v = vals[j]
                if v:
                    key = (ords[j], v)
                    lst = buckets.get(key)
                    if lst is None:
                        buckets[key] = [i]
                    else:
                        lst.append(i)
                j += 1
            pos[i] = j
        for lst in buckets.values():
            if len(lst) > 1:
                for a in range(len(lst)):
                    for b in range(a + 1, len(lst)):
                        key = (lst[a], lst[b])
                        counts[key] = counts.get(key, 0) + 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_dir / "downloads" / DATASET_ID
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filtered_dir = data_dir / "filtered" / DATASET_ID
    stations = load_stations(recipe_dir / "stations.tsv")

    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    decisions = []
    kept_series: list[tuple[array.array, array.array]] = []
    kept_codes: list[str] = []
    gap_lines = []
    n_batches = (len(stations) + BATCH_SIZE - 1) // BATCH_SIZE
    for batch in range(n_batches):
        bdir = download_dir / "batches" / f"b{batch:03d}"
        done = bdir / "DONE"
        if not done.is_file():
            raise SystemExit(f"missing {done}: run download.sh first")
        meta_done = json.loads(done.read_text(encoding="utf-8"))
        by_station: dict[str, list[list[str]]] = {}
        for page in meta_done["pages"]:
            for row in read_page(bdir / page["file"]):
                by_station.setdefault(row[0], []).append(row)
        chunk = stations[batch * BATCH_SIZE:(batch + 1) * BATCH_SIZE]
        unknown = set(by_station) - {s["code_station"] for s in chunk}
        if unknown:
            raise SystemExit(f"batch {batch}: rows for unrequested stations {sorted(unknown)[:5]}")
        for meta in chunk:
            code = meta["code_station"]
            info, values, gaps = decide(meta, by_station.get(code, []))
            info.update({"code_site": meta["code_site"], "en_service": meta["en_service"] == "true",
                         "type_station": meta["type_station"], "code_departement": meta["code_departement"]})
            decisions.append(info)
            if values is None:
                continue
            day_list, values = values
            kept_series.append((array.array("i", (d.toordinal() for d in day_list)), array.array("I", values)))
            kept_codes.append(code)
            payload = struct.pack(f"<{len(values)}I", *values)
            path = sample_dir / f"{code}.bin"
            path.write_bytes(payload)
            for start, length in gaps:
                gap_lines.append((code, f"{code}\t{start}\t{length}"))
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_dir)),
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "code_station": code,
                "code_site": meta["code_site"],
                "en_service": meta["en_service"] == "true",
                "type_station": meta["type_station"],
                "code_departement": meta["code_departement"],
                "first_date": info["first_date"],
                "last_date": info["last_date"],
                "span_days": info["span_days"],
                "missing_days": info["missing_days"],
                "gap_runs": info["gap_runs"],
                "min": info["min"],
                "max": info["max"],
                "distinct": info["distinct"],
                "rows_total": info["rows_total"],
                "rows_empty": info["rows_empty"],
                "rows_not_validated": info["rows_not_validated"],
                "qualification_counts": dict(sorted(info["qualification_counts"].items())),
            })
        print(f"batch {batch}: kept={sum(1 for r in index_rows)} total_decided={len(decisions)}", flush=True)

    # Copy rule: drop stations whose values mostly duplicate a longer retained station.
    counts = identical_counts(kept_series)
    lengths = [len(v) for _, v in kept_series]
    order = sorted(range(len(kept_codes)), key=lambda i: (-lengths[i], i))
    retained: list[int] = []
    copy_of: dict[int, tuple[int, int]] = {}
    for i in order:
        best = None
        for t in retained:
            eq = counts.get((min(i, t), max(i, t)), 0)
            if eq * COPY_FRACTION_DEN >= lengths[i] * COPY_FRACTION_NUM and (best is None or eq > best[1]):
                best = (t, eq)
        if best is None:
            retained.append(i)
        else:
            copy_of[i] = best
    dup_lines = []
    for (a, b), eq in sorted(counts.items()):
        small = a if (lengths[a], -a) < (lengths[b], -b) else b
        frac = eq / lengths[small]
        if frac >= REPORT_FRACTION:
            dup_lines.append((kept_codes[a], kept_codes[b], lengths[a], lengths[b], eq, f"{frac:.4f}"))
    dropped = {kept_codes[i]: (kept_codes[t], eq) for i, (t, eq) in copy_of.items()}
    info_by_code = {info["code_station"]: info for info in decisions}
    for code, (src, eq) in dropped.items():
        info = info_by_code[code]
        info["decision"] = "rejected"
        info["reason"] = "copy_of_longer_station"
        info["copy_of"] = src
        info["identical_values"] = eq
        (sample_dir / f"{code}.bin").unlink()
        print(f"copy rule: dropped {code} ({info['retained']} values, {eq} identical to {src})")
    index_rows = [r for r in index_rows if r["code_station"] not in dropped]
    gap_lines = [line for code, line in gap_lines if code not in dropped]
    with (filtered_dir / "duplicates.tsv").open("w", encoding="utf-8") as out:
        out.write("code_station_a\tcode_station_b\tvalues_a\tvalues_b\tidentical_nonzero_same_date\tfraction_of_shorter\n")
        for row in dup_lines:
            out.write("\t".join(str(x) for x in row) + "\n")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row) + "\n")
    cols = ["code_station", "code_site", "en_service", "type_station", "code_departement", "decision", "reason",
            "rows_total", "rows_empty", "rows_not_validated", "non_integral", "negative", "too_large", "retained",
            "first_date", "last_date", "min", "max", "distinct", "copy_of", "identical_values"]
    with (filtered_dir / "station_decisions.tsv").open("w", encoding="utf-8") as out:
        out.write("\t".join(cols) + "\n")
        for info in decisions:
            out.write("\t".join(str(info.get(c, "")) for c in cols) + "\n")
    with (filtered_dir / "gaps.tsv").open("w", encoding="utf-8") as out:
        out.write("code_station\tgap_start\tgap_days\n")
        for line in gap_lines:
            out.write(line + "\n")

    reasons: dict[str, int] = {}
    for info in decisions:
        key = info["reason"] or "kept"
        reasons[key] = reasons.get(key, 0) + 1
    counts = sorted(r["value_count"] for r in index_rows)
    qual: dict[str, int] = {}
    for r in index_rows:
        for k, v in r["qualification_counts"].items():
            qual[k] = qual.get(k, 0) + v
    summary = {
        "stations_pinned": len(stations),
        "decisions": dict(sorted(reasons.items())),
        "samples": len(index_rows),
        "values": sum(counts),
        "bytes": 4 * sum(counts),
        "median_values": (counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2) if counts else 0,
        "kept_closed_stations": sum(1 for r in index_rows if not r["en_service"]),
        "kept_qualification_counts": dict(sorted(qual.items())),
        "kept_missing_days": sum(r["missing_days"] for r in index_rows),
        "max_value": max((r["max"] for r in index_rows), default=0),
        "earliest_date": min((r["first_date"] for r in index_rows), default=""),
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if not index_rows:
        raise SystemExit("no samples kept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
