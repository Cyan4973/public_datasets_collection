#!/usr/bin/env python3
"""Build AEMO NEM DISPATCHLOAD TOTALCLEARED samples (one DUID-month per sample).

Usage:
  build_totalcleared.py build --recipe-dir DIR --data-root DIR

Reads only local zips listed in scripts/resources.tsv (all FILEnn parts of a
month are merged). For each month:
  * stream each CSV member with csv.reader;
  * key columns on the most recent 'I,DISPATCH,UNIT_SOLUTION,<ver>' header row;
  * keep 'D,DISPATCH,UNIT_SOLUTION' rows with INTERVENTION == "0" whose
    SETTLEMENTDATE lies in (month_start, next_month_start] (5-minute
    interval-ending times) on the 5-minute grid;
  * dedupe on (SETTLEMENTDATE, DUID): the row with the greatest
    (LASTCHANGED, RUNNO) wins (identical and conflicting duplicates counted);
  * blank TOTALCLEARED is treated as a missing interval (counted, never filled);
    malformed or non-finite text is fatal;
  * order by SETTLEMENTDATE (the file order is not chronological), parse
    TOTALCLEARED with float(), pack IEEE-754 binary32 little-endian;
  * drop DUID-months whose kept values are all identical (constant, e.g. all
    zero) and count them; every other DUID-month is emitted.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "aemo_nem_dispatchload_unit_totalcleared_mw_f32"
SERIES_ID = "aemo_nem_dispatch_unit_totalcleared_mw_f32"
STEP_S = 300
TS_FMT = "%Y/%m/%d %H:%M:%S"
DUID_RE = re.compile(r"[!-~]+")  # printable ASCII, no spaces
UNSAFE_RE = re.compile(r"[^A-Za-z0-9_-]")


def file_stem(duid: str) -> str:
    """Filesystem-safe DUID (e.g. TARONG#1 -> TARONG_1); collisions are fatal."""
    return UNSAFE_RE.sub("_", duid)
NAN = float("nan")


def load_resources(recipe_dir: Path) -> dict[str, list[dict]]:
    months: dict[str, list[dict]] = collections.OrderedDict()
    for line in (recipe_dir / "scripts" / "resources.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        month, part, name, size, sha, url = line.split("\t")
        months.setdefault(month, []).append({
            "month": month, "part": int(part), "upstream_name": name, "size_bytes": int(size),
            "sha256": sha, "url": url, "local_name": name.replace("#", "_")})
    return months


def month_window(month: str) -> tuple[dt.datetime, dt.datetime]:
    y, m = int(month[:4]), int(month[4:])
    start = dt.datetime(y, m, 1)
    end = dt.datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return start, end


def f32(v: float) -> float:
    return array.array("f", [v])[0]


class DuidSlots:
    """Fixed per-interval slots for one DUID in one month."""

    __slots__ = ("vals", "rank_lc", "rank_run", "filled")

    def __init__(self, n: int) -> None:
        self.vals = array.array("d", [NAN]) * n
        self.rank_lc = array.array("q", [-1]) * n
        self.rank_run = array.array("q", [-1]) * n
        self.filled = bytearray(n)  # 0 empty, 1 value, 2 blank TOTALCLEARED


def lc_int(text: str) -> int:
    # "YYYY/MM/DD HH:MM:SS" -> YYYYMMDDHHMMSS
    return int(text[0:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16] + text[17:19])


def parse_month(zip_paths: list[Path], month: str) -> tuple[dict[str, DuidSlots], dict, int]:
    start, end = month_window(month)
    n_slots = int((end - start).total_seconds()) // STEP_S
    stats = collections.Counter()
    versions: set[str] = set()
    slots: dict[str, DuidSlots] = {}
    slot_cache: dict[str, int] = {}
    for zip_path in zip_paths:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            if len(infos) != 1:
                raise SystemExit(f"{zip_path}: expected one member")
            header = None
            with archive.open(infos[0]) as raw:
                for row in csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline="")):
                    if not row or row[0] not in ("I", "D") or row[1:3] != ["DISPATCH", "UNIT_SOLUTION"]:
                        continue
                    if row[0] == "I":
                        header = {name: i for i, name in enumerate(row)}
                        versions.add(row[3])
                        i_sd, i_run, i_duid = header["SETTLEMENTDATE"], header["RUNNO"], header["DUID"]
                        i_int, i_tc, i_lc = header["INTERVENTION"], header["TOTALCLEARED"], header["LASTCHANGED"]
                        width = len(row)
                        continue
                    if header is None:
                        raise SystemExit(f"{zip_path}: D row before I header")
                    if len(row) != width:
                        raise SystemExit(f"{zip_path}: row width {len(row)} != header {width}")
                    stats["d_rows"] += 1
                    interv = row[i_int]
                    if interv != "0":
                        if interv != "1":
                            raise SystemExit(f"{zip_path}: unexpected INTERVENTION {interv!r}")
                        stats["intervention_rows"] += 1
                        continue
                    sd = row[i_sd]
                    slot = slot_cache.get(sd)
                    if slot is None:
                        ts = dt.datetime.strptime(sd, TS_FMT)
                        if not (start < ts <= end):
                            slot = -1
                        else:
                            secs = int((ts - start).total_seconds())
                            if secs % STEP_S:
                                raise SystemExit(f"{zip_path}: off-grid SETTLEMENTDATE {sd}")
                            slot = secs // STEP_S - 1
                        slot_cache[sd] = slot
                    if slot < 0:
                        stats["out_of_window_rows"] += 1
                        continue
                    duid = row[i_duid]
                    if not DUID_RE.fullmatch(duid):
                        raise SystemExit(f"{zip_path}: unexpected DUID {duid!r}")
                    text = row[i_tc].strip()
                    if text:
                        value = float(text)  # malformed text is fatal
                        if not math.isfinite(value):
                            raise SystemExit(f"{zip_path}: non-finite TOTALCLEARED {text!r} at {sd} {duid}")
                        state = 1
                    else:
                        value, state = NAN, 2
                    lc, run = lc_int(row[i_lc]), int(row[i_run])
                    s = slots.get(duid)
                    if s is None:
                        s = slots[duid] = DuidSlots(n_slots)
                    if s.filled[slot]:
                        same = (s.filled[slot] == state) and (state == 2 or s.vals[slot] == value)
                        stats["identical_duplicates" if same else "conflicting_duplicates"] += 1
                        if (lc, run) < (s.rank_lc[slot], s.rank_run[slot]):
                            continue
                    s.vals[slot] = value
                    s.rank_lc[slot] = lc
                    s.rank_run[slot] = run
                    s.filled[slot] = state
    out = dict(stats)
    out["header_versions"] = sorted(versions)
    return slots, out, n_slots


def build(recipe_dir: Path, data_root: Path) -> None:
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('f').tobytes()")
    downloads = data_root / "downloads" / DATASET_ID
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_rows, month_stats = [], []
    totals = collections.Counter()
    for month, parts in load_resources(recipe_dir).items():
        zip_paths = []
        for res in parts:
            zp = downloads / res["local_name"]
            if not zp.is_file() or zp.stat().st_size != res["size_bytes"]:
                raise SystemExit(f"missing or wrong-sized local download {zp}; run download.sh")
            zip_paths.append(zp)
        slots, stats, n_slots = parse_month(zip_paths, month)
        start, _end = month_window(month)
        stats.update({"month": month, "sources": [r["upstream_name"] for r in parts],
                      "duids_seen": len(slots), "expected_intervals": n_slots})
        mc = collections.Counter()
        dropped = []
        stems = collections.Counter(file_stem(d) for d in slots)
        if max(stems.values()) > 1:
            raise SystemExit(f"{month}: DUID file-name collision {stems.most_common(1)}")
        for duid in sorted(slots):
            s = slots[duid]
            present = [i for i in range(n_slots) if s.filled[i] == 1]
            blanks = sum(1 for i in range(n_slots) if s.filled[i] == 2)
            values = array.array("f", (s.vals[i] for i in present))
            payload = values.tobytes()
            stored = array.array("f", payload)
            distinct = len(set(stored))
            if distinct < 2:
                const = stored[0] if len(stored) else None
                dropped.append({"duid": duid, "values": len(stored), "constant_value": const})
                mc["dropped_constant"] += 1
                mc["dropped_constant_zero" if const == 0.0 else "dropped_constant_nonzero"] += 1
                continue
            nonrt = sum(1 for i in present if float("%.5f" % f32(s.vals[i])) != s.vals[i])
            zeros = sum(1 for v in stored if v == 0.0)
            rel = Path("samples") / DATASET_ID / SERIES_ID / f"{month}_{file_stem(duid)}.bin"
            (data_root / rel).write_bytes(payload)
            first_ts = start + dt.timedelta(seconds=(present[0] + 1) * STEP_S)
            last_ts = start + dt.timedelta(seconds=(present[-1] + 1) * STEP_S)
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel.as_posix(),
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(payload), "value_count": len(stored),
                "duid": duid, "month": month,
                "first_settlementdate": first_ts.strftime(TS_FMT),
                "last_settlementdate": last_ts.strftime(TS_FMT),
                "expected_intervals": n_slots, "missing_intervals": n_slots - len(stored),
                "blank_totalcleared": blanks,
                "min": min(stored), "max": max(stored), "distinct_values": distinct,
                "zero_count": zeros, "f32_nonroundtrip_5dp": nonrt,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_resources": [r["upstream_name"] for r in parts],
            }
            index_rows.append(row)
            mc["samples"] += 1
            mc["values"] += len(stored)
            mc["bytes"] += len(payload)
            mc["zeros"] += zeros
            mc["f32_nonroundtrip_5dp"] += nonrt
            mc["missing_intervals"] += n_slots - len(stored)
            mc["blank_totalcleared"] += blanks
            mc["short_samples_lt_1000"] += len(stored) < 1000
        stats.update(dict(mc))
        stats["dropped"] = dropped
        month_stats.append(stats)
        totals.update(mc)
        print(f"month={month} d_rows={stats.get('d_rows', 0)} interv={stats.get('intervention_rows', 0)} "
              f"oow={stats.get('out_of_window_rows', 0)} dup={stats.get('identical_duplicates', 0)} "
              f"conflict={stats.get('conflicting_duplicates', 0)} duids={len(slots)} "
              f"samples={mc['samples']} dropped_constant={mc['dropped_constant']} "
              f"versions={stats['header_versions']}", flush=True)
        del slots
    with index_path.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tv = max(totals["values"], 1)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
               "first_month": month_stats[0]["month"], "last_month": month_stats[-1]["month"],
               **dict(totals), "zero_fraction": totals["zeros"] / tv,
               "f32_nonroundtrip_5dp_fraction": totals["f32_nonroundtrip_5dp"] / tv,
               "months": month_stats}
    stats_path.write_text(json.dumps(summary, indent=1) + "\n")
    print(f"samples={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"dropped_constant={totals['dropped_constant']} (zero={totals['dropped_constant_zero']}) "
          f"missing_intervals={totals['missing_intervals']} zero_fraction={summary['zero_fraction']:.4f} "
          f"f32_nonroundtrip_5dp={totals['f32_nonroundtrip_5dp']} "
          f"({summary['f32_nonroundtrip_5dp_fraction']:.5f})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build"])
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    build(args.recipe_dir, args.data_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
