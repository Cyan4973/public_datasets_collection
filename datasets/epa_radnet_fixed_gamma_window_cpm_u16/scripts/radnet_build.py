#!/usr/bin/env python3
"""Build EPA RadNet fixed-monitor gamma window count-rate samples (R02, R05) as uint16.

One sample per station-year CSV member per channel. Pure standard library.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime
import io
import json
import math
import re
import statistics
import sys
import zipfile
from pathlib import Path

DATASET_ID = "epa_radnet_fixed_gamma_window_cpm_u16"
MIN_YEAR = 2012
MIN_VALUES = 2000
SHAPE_TOL = 1.25      # |ln(q / Q_network)| <= ln(1.25), q = median(R05)/median(R02)
STATION_TOL = 1.5     # per-channel median vs station's other-year reference
MIN_DISTINCT = 20
CHANNELS = {
    "R02": ("radnet_gamma_r02_cpm_u16", "GAMMA COUNT RATE R02 (CPM)"),
    "R05": ("radnet_gamma_r05_cpm_u16", "GAMMA COUNT RATE R05 (CPM)"),
}
TIME_COL = "SAMPLE COLLECTION TIME"
STATUS_COL = "STATUS"
# Member basenames are <STATION>_<YYYY>.csv; station names may contain '.',
# "'" or spaces (e.g. MN_ST._PAUL_2006.csv), so the station part is sanitized
# to [A-Z0-9_] for output file stems (MN_ST._PAUL -> MN_ST_PAUL).
# A browser-style copy suffix ' (N)' may precede '.csv' (NY_ALBANY_2024 (1).csv).
# Member selection per zip (documented in README):
#   * members whose sanitized station differs from the zip's sanitized
#     station_key are misfiled copies of another station's file (that station's
#     own zip carries it too) -> skipped;
#   * if a station-year appears both plain and with a copy suffix, the plain
#     member wins; a copy-suffixed member is used only when it is the sole one.
MEMBER_RE = re.compile(r"([A-Za-z0-9][\x20-\x7e]*?)_(\d{4})(?: \((\d+)\))?\.csv")


def stem_name(station_part: str) -> str:
    s = re.sub(r"[^A-Z0-9]+", "_", station_part.upper()).strip("_")
    if not s:
        raise SystemExit(f"empty station stem from {station_part!r}")
    return s


def norm(name: str) -> str:
    return " ".join(name.replace("﻿", "").split()).upper()


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows.append(row)
    return rows


def parse_member(raw: bytes, year: int, counters: collections.Counter) -> tuple[dict, dict]:
    """Return (kept values per channel, per-file diagnostics)."""
    text = raw.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    header = [norm(h) for h in next(reader)]
    need = [TIME_COL, STATUS_COL] + [col for _, col in CHANNELS.values()]
    missing = [c for c in need if c not in header]
    if missing:
        raise SystemExit(f"header lacks {missing}: {header}")
    pos = {c: header.index(c) for c in need}
    kept = {ch: array.array("H") for ch in CHANNELS}
    statuses = collections.Counter()
    rows = 0
    backward = 0
    prev_t = None
    for rec in reader:
        if not rec or all(not f.strip() for f in rec):
            continue
        rows += 1
        if len(rec) < len(header):
            counters["drop_short_row"] += 1
            continue
        status = rec[pos[STATUS_COL]].strip().upper()
        statuses[status] += 1
        if status != "APPROVED":
            counters["drop_status_" + (status or "BLANK")] += 1
            continue
        try:
            t = datetime.datetime.strptime(rec[pos[TIME_COL]].strip(), "%m/%d/%Y %H:%M:%S")
        except ValueError:
            counters["drop_bad_time"] += 1
            continue
        if t.year != year:
            counters["drop_other_year"] += 1
            continue
        values = {}
        reason = None
        for ch, (_, col) in CHANNELS.items():
            field = rec[pos[col]].strip()
            if not field:
                reason = "drop_blank"
                break
            try:
                v = float(field)
            except ValueError:
                reason = "drop_unparseable"
                break
            if not math.isfinite(v) or v != int(v):
                reason = "drop_nonintegral"
                break
            v = int(v)
            if v == 0:
                reason = "drop_zero_fault"
                break
            if v < 0 or v > 65535:
                reason = "drop_out_of_range"
                break
            values[ch] = v
        if reason:
            counters[reason] += 1
            continue
        if prev_t is not None and t < prev_t:
            backward += 1
        prev_t = t
        for ch, v in values.items():
            kept[ch].append(v)
        counters["kept_rows"] += 1
    return kept, {"rows": rows, "statuses": dict(statuses), "backward_time_steps": backward}


def build(args) -> int:
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID / "zips"
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    filtered = data_root / "filtered" / DATASET_ID
    sources = read_sources(Path(args.sources))
    if len(sources) != args.expect_sources:
        raise SystemExit(f"expected {args.expect_sources} sources, got {len(sources)}")
    if sys.byteorder != "little":
        raise SystemExit("this build writes array('H') natively; run on a little-endian host")

    counters: collections.Counter = collections.Counter()
    candidates = {}   # stem -> record
    decisions = []    # (stem, station, year, decision, detail)
    seen_stems = set()
    skipped_members = []  # (zip, member, reason, detail)
    for src in sources:
        zpath = downloads / src["filename"]
        if not zpath.is_file() or zpath.stat().st_size != int(src["size_bytes"]):
            raise SystemExit(f"missing or wrong-sized download: {zpath}")
        zip_station = stem_name(src["station_key"])
        with zipfile.ZipFile(zpath) as zf:
            # Pass 1: classify members, resolve misfiles and copy duplicates.
            by_stem = collections.defaultdict(list)  # stem -> [(copy_idx or -1, info)]
            for info in sorted(zf.infolist(), key=lambda i: i.filename):
                base = info.filename.rsplit("/", 1)[-1]
                if info.is_dir() or info.filename.startswith("__MACOSX/") or base.startswith("._"):
                    continue
                if not base.lower().endswith(".csv"):
                    continue
                m = MEMBER_RE.fullmatch(base)
                if not m:
                    raise SystemExit(f"unexpected member {info.filename} in {zpath.name}")
                station = stem_name(m.group(1))
                if station != zip_station:
                    skipped_members.append((src["filename"], info.filename, "skip_misfiled",
                                            f"member station {station} != zip station {zip_station}"))
                    counters["members_skipped_misfiled"] += 1
                    continue
                copy_idx = int(m.group(3)) if m.group(3) is not None else -1
                by_stem[f"{station}_{m.group(2)}"].append((copy_idx, info))
            chosen = []
            for stem, items in sorted(by_stem.items()):
                items.sort(key=lambda t: t[0])
                if len(items) > 1 and items[0][0] == items[1][0]:
                    raise SystemExit(f"ambiguous members for {stem} in {zpath.name}")
                keep = items[0][1]
                keep_bytes = zf.read(keep) if len(items) > 1 else None
                for _, other in items[1:]:
                    same = zf.read(other) == keep_bytes
                    skipped_members.append((src["filename"], other.filename, "skip_duplicate_copy",
                                            f"kept {keep.filename}; byte_identical={same}"))
                    counters["members_skipped_duplicate_copy"] += 1
                chosen.append((stem, keep))
            # Pass 2: parse the chosen members.
            for stem, info in chosen:
                year = int(stem.rsplit("_", 1)[1])
                if stem in seen_stems:
                    raise SystemExit(f"duplicate station-year {stem} (second in {zpath.name})")
                seen_stems.add(stem)
                counters["members_total"] += 1
                if year < MIN_YEAR:
                    counters["members_pre_2012"] += 1
                    continue
                local = collections.Counter()
                kept, diag = parse_member(zf.read(info), year, local)
                counters.update(local)
                n = len(kept["R02"])
                rec = {
                    "stem": stem, "station": src["station_key"], "year": year,
                    "zip": src["filename"], "member": info.filename, "url": src["url"],
                    "values": kept, "n": n, "diag": diag, "drops": dict(local),
                }
                if n < MIN_VALUES:
                    decisions.append((stem, src["station_key"], year, "drop_short", f"kept_values={n} < {MIN_VALUES}"))
                    continue
                rec["med"] = {ch: statistics.median(kept[ch]) for ch in CHANNELS}
                candidates[stem] = rec

    # (a) spectral-shape check against the network: q = med(R05)/med(R02).
    qs = {s: r["med"]["R05"] / r["med"]["R02"] for s, r in candidates.items()}
    q_net = statistics.median(qs.values())
    survivors = {}
    for stem, rec in sorted(candidates.items()):
        if abs(math.log(qs[stem] / q_net)) > math.log(SHAPE_TOL):
            decisions.append((stem, rec["station"], rec["year"], "drop_window_shape",
                              f"q={qs[stem]:.4f} network_q={q_net:.4f} tol={SHAPE_TOL}"))
        else:
            survivors[stem] = rec

    # (b) per-station regime check: each channel median vs median of the
    # station's other surviving years' medians.
    by_station = collections.defaultdict(list)
    for stem, rec in survivors.items():
        by_station[rec["station"]].append(stem)
    final = {}
    for station, stems in sorted(by_station.items()):
        for stem in sorted(stems):
            rec = survivors[stem]
            others = [survivors[o] for o in stems if o != stem]
            if not others:
                rec["regime_check"] = "no_other_years"
                final[stem] = rec
                continue
            bad = []
            for ch in CHANNELS:
                ref = statistics.median(o["med"][ch] for o in others)
                ratio = rec["med"][ch] / ref
                if ratio > STATION_TOL or ratio < 1 / STATION_TOL:
                    bad.append(f"{ch} med={rec['med'][ch]} ref={ref} ratio={ratio:.3f}")
            if bad:
                decisions.append((stem, station, rec["year"], "drop_station_regime", "; ".join(bad)))
            else:
                rec["regime_check"] = "ok"
                final[stem] = rec

    # (c) degenerate guard.
    for stem in sorted(final):
        rec = final[stem]
        for ch in CHANNELS:
            if len(set(rec["values"][ch])) < MIN_DISTINCT:
                decisions.append((stem, rec["station"], rec["year"], "drop_degenerate", f"{ch} distinct<{MIN_DISTINCT}"))
                del final[stem]
                break

    # Write outputs.
    for ch, (series_id, _) in CHANNELS.items():
        d = samples_root / series_id
        if d.exists():
            for old in d.glob("*.bin"):
                old.unlink()
        d.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)
    index_rows = []
    per_series = collections.defaultdict(lambda: [0, 0, 0])
    for ch, (series_id, col) in CHANNELS.items():
        for stem in sorted(final):
            rec = final[stem]
            vals = rec["values"][ch]
            out = samples_root / series_id / f"{stem}.bin"
            out.write_bytes(vals.tobytes())
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(vals) * 2,
                "value_count": len(vals),
                "station": rec["station"],
                "year": rec["year"],
                "source_url": rec["url"],
                "source_member": rec["member"],
                "source_field": col,
                "min": min(vals),
                "max": max(vals),
                "median": rec["med"][ch],
            })
            per_series[series_id][0] += 1
            per_series[series_id][1] += len(vals)
            per_series[series_id][2] += len(vals) * 2
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    with (filtered / "skipped_members.tsv").open("w", encoding="utf-8") as fh:
        fh.write("zip\tmember\treason\tdetail\n")
        for s in skipped_members:
            fh.write("\t".join(s) + "\n")
    decisions.sort()
    with (filtered / "dropped_station_years.tsv").open("w", encoding="utf-8") as fh:
        fh.write("stem\tstation\tyear\tdecision\tdetail\n")
        for d in decisions:
            fh.write("\t".join(str(x) for x in d) + "\n")
    with (filtered / "station_years.tsv").open("w", encoding="utf-8") as fh:
        fh.write("stem\tstation\tyear\tkept_values\tsource_rows\tmed_R02\tmed_R05\tq\tbackward_time_steps\tregime_check\tdrops\n")
        for stem in sorted(final):
            r = final[stem]
            fh.write("\t".join(str(x) for x in (
                stem, r["station"], r["year"], r["n"], r["diag"]["rows"], r["med"]["R02"], r["med"]["R05"],
                f"{qs[stem]:.4f}", r["diag"]["backward_time_steps"], r["regime_check"],
                json.dumps(r["drops"], sort_keys=True))) + "\n")
    decision_counts = collections.Counter(d[3] for d in decisions)
    stats = {
        "dataset_id": DATASET_ID,
        "network_q_median": q_net,
        "parameters": {"min_year": MIN_YEAR, "min_values": MIN_VALUES, "shape_tol": SHAPE_TOL,
                       "station_tol": STATION_TOL, "min_distinct": MIN_DISTINCT},
        "row_counters": dict(sorted(counters.items())),
        "station_year_candidates": len(candidates),
        "station_year_decisions": dict(sorted(decision_counts.items())),
        "station_years_kept": len(final),
        "stations_kept": len({r["station"] for r in final.values()}),
        "years_kept": sorted({r["year"] for r in final.values()}),
        "series": {sid: {"sample_count": c, "value_count": v, "total_size_bytes": b}
                   for sid, (c, v, b) in sorted(per_series.items())},
    }
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps(stats, indent=1, sort_keys=True))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--expect-sources", type=int, default=140, help="self-test only")
    return build(ap.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
