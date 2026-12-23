#!/usr/bin/env python3
"""Build int8 pack-maximum cell temperature samples from the 20 BatICM RAR5 archives.

For each vehicle pack k (1..20): extract '#k.rar' with `bsdtar -xf` into a fresh
empty work directory (never -xOf to stdout; that path gave wrong bytes in the
libarchive 3.5.3 build used here), check the extracted '#k.csv' against the
pinned unpacked size and RAR5 CRC32, parse it with the csv module, locate
'max_temperature (℃)' by header name, and write one int8 per kept row in stored
row order to samples/<id>/max_cell_temperature_i8/pack_KK.bin. The work
directory is deleted after each pack, so at most one CSV (~62 MB) is on disk.

Missing-value policy (mirrored independently in verify.py):
  * empty / 'nan' / 'NaN' max_temperature cell -> row dropped, counted;
  * max_temperature == 0 and min_temperature == 0 on the same row -> BMS
    dropout placeholder (both extremes zeroed at once, observed 2x per pack in
    the probed packs while neighbours read 30-40 degC), row dropped, counted;
    more than 0.1 % such rows in a pack is fatal;
  * any other non-integer token or a value outside -128..127 is fatal.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rar5  # noqa: E402

DATASET_ID = "batic_baic_eu500_charging_max_cell_temperature_i8"
SERIES_ID = "max_cell_temperature_i8"
EXPECTED_HEADER = [
    "", "record_time", "soc", "pack_voltage (V)", "charge_current (A)",
    "max_cell_voltage (V)", "min_cell_voltage (V)", "max_temperature (\u2103)",
    "min_temperature (\u2103)", "available_energy (kw)", "available_capacity (Ah)",
]
MAX_FIELD = "max_temperature (\u2103)"
MIN_FIELD = "min_temperature (\u2103)"
MISSING_TOKENS = {"", "nan", "NaN", "NAN"}
DROPOUT_FRACTION_MAX = 0.001
MIN_VALUES_PER_PACK = 1000


def load_members(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        pack, archive, abytes, sha1, sha256, member, mbytes, mcrc = line.split("\t")
        rows.append({"pack": int(pack), "archive": archive, "member": member,
                     "member_bytes": int(mbytes), "member_crc32": int(mcrc, 16)})
    if [r["pack"] for r in rows] != list(range(1, 21)):
        raise SystemExit("FATAL: members.tsv must list packs 1..20 in order")
    return rows


def parse_int(token: str, where: str) -> int:
    t = token.strip()
    neg = t.startswith("-")
    digits = t[1:] if neg else t
    if not digits.isdigit() or not digits.isascii():
        raise SystemExit(f"FATAL: non-integer temperature {token!r} at {where}")
    return -int(digits) if neg else int(digits)


def process_pack(m: dict, download_dir: Path, work_root: Path, out_dir: Path) -> dict:
    archive = download_dir / m["archive"]
    rar5.expect_single(str(archive), m["member"], m["member_bytes"], m["member_crc32"])
    work = work_root / f"pack_{m['pack']:02d}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        subprocess.run(["bsdtar", "-xf", str(archive), "-C", str(work)], check=True)
        listing = sorted(os.listdir(work))
        if listing != [m["member"]]:
            raise SystemExit(f"FATAL: {archive.name} extracted {listing}, want [{m['member']!r}]")
        csv_path = work / m["member"]
        crc, size = rar5.file_crc32(str(csv_path))
        if size != m["member_bytes"] or crc != m["member_crc32"]:
            raise SystemExit(f"FATAL: {csv_path} size={size} crc={crc:08x}, want {m['member_bytes']} {m['member_crc32']:08x}")

        values = array.array("b")
        missing = dropout = 0
        rows = 0
        seq_ok = True
        t_first = t_last = None
        t_nondecreasing = True
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            header = next(reader)
            if header != EXPECTED_HEADER:
                raise SystemExit(f"FATAL: {m['member']} header {header} != {EXPECTED_HEADER}")
            imax = header.index(MAX_FIELD)
            imin = header.index(MIN_FIELD)
            itime = header.index("record_time")
            for row in reader:
                if len(row) != len(header):
                    raise SystemExit(f"FATAL: {m['member']} row {rows + 1} has {len(row)} fields")
                if row == header:
                    raise SystemExit(f"FATAL: {m['member']} repeated header at row {rows + 1}")
                if seq_ok and row[0] != str(rows):
                    seq_ok = False
                rows += 1
                t = row[itime]
                if t_last is not None and t < t_last:
                    t_nondecreasing = False
                if t_first is None:
                    t_first = t
                t_last = t
                tok = row[imax]
                if tok.strip() in MISSING_TOKENS:
                    missing += 1
                    continue
                where = f"{m['member']} row {rows}"
                v = parse_int(tok, where)
                tmin = row[imin].strip()
                if v == 0 and tmin not in MISSING_TOKENS and parse_int(tmin, where) == 0:
                    dropout += 1
                    continue
                if not -128 <= v <= 127:
                    raise SystemExit(f"FATAL: {where}: max_temperature {v} outside int8")
                values.append(v)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if dropout > DROPOUT_FRACTION_MAX * rows:
        raise SystemExit(f"FATAL: pack {m['pack']}: {dropout} zero/zero dropout rows of {rows} (> 0.1 %)")
    if len(values) < MIN_VALUES_PER_PACK:
        raise SystemExit(f"FATAL: pack {m['pack']}: only {len(values)} values")
    counts = collections.Counter(values)
    if len(counts) < 2:
        raise SystemExit(f"FATAL: pack {m['pack']}: constant series")
    out = out_dir / f"pack_{m['pack']:02d}.bin"
    tmp = out.with_suffix(".bin.tmp")
    tmp.write_bytes(values.tobytes())
    tmp.replace(out)
    changes = sum(1 for a, b in zip(values, values[1:]) if a != b)
    return {
        "pack": m["pack"], "member": m["member"], "rows": rows, "kept": len(values),
        "dropped_missing": missing, "dropped_zero_zero_dropout": dropout,
        "min": min(values), "max": max(values), "distinct": len(counts),
        "negative_values": sum(c for k, c in counts.items() if k < 0),
        "value_changes": changes, "index_column_sequential": seq_ok,
        "record_time_first": t_first, "record_time_last": t_last,
        "record_time_nondecreasing": t_nondecreasing,
        "sample": out,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    recipe = Path(__file__).resolve().parent.parent
    download_dir = data_root / "downloads" / DATASET_ID
    work_root = data_root / "extracted" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    stats_dir = data_root / "filtered" / DATASET_ID
    if shutil.which("bsdtar") is None:
        raise SystemExit("FATAL: bsdtar is required")
    members = load_members(recipe / "scripts" / "members.tsv")
    for m in members:
        if not (download_dir / m["archive"]).is_file():
            raise SystemExit(f"FATAL: missing {download_dir / m['archive']}; run download.sh first")

    if out_dir.parent.exists():
        shutil.rmtree(out_dir.parent)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    stats_dir.mkdir(parents=True, exist_ok=True)

    stats = []
    index_rows = []
    for m in members:
        s = process_pack(m, download_dir, work_root, out_dir)
        sample = s.pop("sample")
        stats.append(s)
        print(f"pack {s['pack']:2d}: rows={s['rows']} kept={s['kept']} missing={s['dropped_missing']} "
              f"dropout={s['dropped_zero_zero_dropout']} range={s['min']}..{s['max']} distinct={s['distinct']} "
              f"neg={s['negative_values']} changes={s['value_changes']} seq={s['index_column_sequential']} "
              f"time={s['record_time_first']}..{s['record_time_last']} monotone={s['record_time_nondecreasing']}", flush=True)
        size = sample.stat().st_size
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "int", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": size, "value_count": s["kept"],
            "source_resource": m["archive"], "source_member": m["member"],
            "source_rows": s["rows"], "min": s["min"], "max": s["max"], "distinct_values": s["distinct"],
        })
    shutil.rmtree(work_root, ignore_errors=True)

    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    total_values = sum(s["kept"] for s in stats)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(stats),
        "total_values": total_values, "total_bytes": total_values,
        "source_rows": sum(s["rows"] for s in stats),
        "dropped_missing": sum(s["dropped_missing"] for s in stats),
        "dropped_zero_zero_dropout": sum(s["dropped_zero_zero_dropout"] for s in stats),
        "min": min(s["min"] for s in stats), "max": max(s["max"] for s in stats),
        "negative_values": sum(s["negative_values"] for s in stats),
        "packs": stats,
    }
    (stats_dir / "build_stats.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"total samples={len(stats)} values={total_values} bytes={total_values} "
          f"dropped_missing={summary['dropped_missing']} dropped_dropout={summary['dropped_zero_zero_dropout']} "
          f"range={summary['min']}..{summary['max']} negative_values={summary['negative_values']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
