#!/usr/bin/env python3
"""Parse BKG/IGS merged Galileo RINEX 3.05 navigation files into per-parameter float64 samples.

Subcommands:
  check-downloads  full parse of every downloaded daily file, no output written
  build            parse, select I/NAV records, dedup exact repeats, sort, emit
                   one little-endian float64 sample per (parameter, day)
  selftest         parse a synthetic NAV file (run-together negative fields,
                   I/NAV + F/NAV, exact repeats, blank fields, malformed tokens)

Pure standard library. The verifier (verify_galnav.py) is an independent
re-implementation and does not import this module.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import struct
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

DATASET_ID = "bkg_igs_galileo_broadcast_ephemeris_f64"
YEAR = 2024
TOKEN_RE = re.compile(r"^[ -]\d\.\d{12}[eEdD][+-]\d\d$")
EPOCH_RE = re.compile(r"^E(\d\d) (\d{4}) (\d\d) (\d\d) (\d\d) (\d\d) (\d\d)$")
FIELD_WIDTH = 19
INAV_CLOCK_BIT = 1 << 9  # data sources bit 9: af0-af2, Toc, SISA for E5b,E1 (I/NAV)
FNAV_CLOCK_BIT = 1 << 8  # data sources bit 8: af0-af2, Toc, SISA for E5a,E1 (F/NAV)
INAV_SIGNAL_BITS = (1 << 0) | (1 << 2)  # I/NAV E1-B, I/NAV E5b-I

# Flat field index within one RINEX 3.05 Galileo record: line 0 holds fields
# 0-2 (after the 23-character SV/epoch prefix), lines 1-7 hold 4 fields each.
FIELD_NAMES = [
    "af0", "af1", "af2",
    "iodnav", "crs", "delta_n", "m0",
    "cuc", "e", "cus", "sqrt_a",
    "toe", "cic", "omega0", "cis",
    "i0", "crc", "omega", "omega_dot",
    "idot", "data_sources", "gal_week", "spare1",
    "sisa", "sv_health", "bgd_e5a_e1", "bgd_e5b_e1",
    "transmission_time", "spare2", "spare3", "spare4",
]
FIELD = {name: index for index, name in enumerate(FIELD_NAMES)}

# Emitted primary parameters: (series id, field name).
# Dropped on purpose: af2 (about 96% exact zeros), Crs and Crc (2^-5 m scaled
# 16-bit integers whose decimal rendering is exactly representable in float32),
# and every bookkeeping field (IODnav, data sources, GAL week, SISA, health,
# Toe, transmission time, spares).
SERIES = [
    ("galileo_inav_af0_clock_bias_s_f64", "af0"),
    ("galileo_inav_af1_clock_drift_s_per_s_f64", "af1"),
    ("galileo_inav_delta_n_rad_per_s_f64", "delta_n"),
    ("galileo_inav_m0_mean_anomaly_rad_f64", "m0"),
    ("galileo_inav_cuc_rad_f64", "cuc"),
    ("galileo_inav_eccentricity_f64", "e"),
    ("galileo_inav_cus_rad_f64", "cus"),
    ("galileo_inav_sqrt_a_sqrt_m_f64", "sqrt_a"),
    ("galileo_inav_cic_rad_f64", "cic"),
    ("galileo_inav_omega0_rad_f64", "omega0"),
    ("galileo_inav_cis_rad_f64", "cis"),
    ("galileo_inav_i0_inclination_rad_f64", "i0"),
    ("galileo_inav_omega_arg_perigee_rad_f64", "omega"),
    ("galileo_inav_omega_dot_rad_per_s_f64", "omega_dot"),
    ("galileo_inav_idot_rad_per_s_f64", "idot"),
    ("galileo_inav_bgd_e5a_e1_s_f64", "bgd_e5a_e1"),
    ("galileo_inav_bgd_e5b_e1_s_f64", "bgd_e5b_e1"),
]
PRIMARY_FIELDS = [field for _, field in SERIES]
REQUIRED_FIELDS = ["iodnav", "toe", "data_sources"]


class NavError(ValueError):
    pass


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").rstrip("\n").split("\n")
    header = lines[0].split("\t")
    if header != ["doy", "filename", "size_bytes", "last_modified", "etag", "sha256", "url"]:
        raise NavError(f"unexpected sources.tsv header {header}")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:]]
    seen = set()
    for row in rows:
        doy = int(row["doy"])
        if not 1 <= doy <= 366 or doy in seen:
            raise NavError(f"bad or duplicate doy {row['doy']}")
        seen.add(doy)
        expected = f"BRDC00WRD_R_{YEAR}{doy:03d}0000_01D_EN.rnx.gz"
        if row["filename"] != expected:
            raise NavError(f"sources.tsv doy {doy} names {row['filename']}")
        if not row["url"].endswith(f"/IGS/BRDC/{YEAR}/{doy:03d}/{expected}"):
            raise NavError(f"sources.tsv doy {doy} url {row['url']}")
    return rows


def parse_token(token: str, where: str) -> float | None:
    """Return the float for a 19-character D19.12 field, None if blank."""
    if not token.strip():
        return None
    if not TOKEN_RE.match(token):
        raise NavError(f"{where}: malformed field {token!r}")
    value = float(token.replace("D", "E").replace("d", "e"))
    if not math.isfinite(value):
        raise NavError(f"{where}: non-finite field {token!r}")
    return value


def norm_token(token: str) -> str:
    return token.strip().replace("D", "E").replace("d", "e")


def parse_header(lines: list[str]) -> int:
    if not lines:
        raise NavError("empty file")
    first = lines[0].ljust(80)
    version = first[0:9].strip()
    if version not in ("3.04", "3.05"):
        raise NavError(f"unexpected RINEX version {version!r}")
    if first[20] != "N" or first[40] != "E" or "RINEX VERSION / TYPE" not in first[60:]:
        raise NavError(f"not a Galileo navigation file: {lines[0]!r}")
    for number, line in enumerate(lines[:200]):
        if line[60:].strip() == "END OF HEADER":
            return number + 1
    raise NavError("no END OF HEADER within 200 lines")


def parse_nav(text: str, doy: int) -> tuple[list[dict], dict]:
    """Parse one daily file. Returns (records in file order, file stats)."""
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    start = parse_header(lines)
    body = lines[start:]
    if len(body) % 8:
        raise NavError(f"body has {len(body)} lines, not a multiple of 8")
    file_day = date(YEAR, 1, 1) + timedelta(days=doy - 1)
    records = []
    stats = Counter()
    for base in range(0, len(body), 8):
        chunk = body[base:base + 8]
        where = f"doy {doy:03d} line {start + base + 1}"
        head = chunk[0].ljust(80)
        match = EPOCH_RE.match(head[:23])
        if not match:
            raise NavError(f"{where}: bad record start {chunk[0][:23]!r}")
        prn = int(match.group(1))
        toc = tuple(int(match.group(k)) for k in range(2, 8))
        try:
            toc_day = date(toc[0], toc[1], toc[2])
        except ValueError as exc:
            raise NavError(f"{where}: bad epoch {toc}") from exc
        if abs((toc_day - file_day).days) > 1 or not (0 <= toc[3] < 24 and 0 <= toc[4] < 60 and 0 <= toc[5] < 60):
            raise NavError(f"{where}: epoch {toc} outside file day {file_day}")
        if toc_day != file_day:
            stats["toc_outside_file_day"] += 1
        tokens = [head[23 + FIELD_WIDTH * k:23 + FIELD_WIDTH * (k + 1)] for k in range(3)]
        for offset, line in enumerate(chunk[1:], 1):
            if not line.startswith("    ") or line[:1] == "E":
                raise NavError(f"{where}: continuation line {offset} malformed {line[:8]!r}")
            padded = line.ljust(80)
            if padded[80:].strip():
                raise NavError(f"{where}: continuation line {offset} longer than 80 columns")
            tokens += [padded[4 + FIELD_WIDTH * k:4 + FIELD_WIDTH * (k + 1)] for k in range(4)]
        values = [parse_token(tok, f"{where} {FIELD_NAMES[i]}") for i, tok in enumerate(tokens)]
        for name in REQUIRED_FIELDS:
            if values[FIELD[name]] is None:
                raise NavError(f"{where}: required field {name} blank")
        ds_value = values[FIELD["data_sources"]]
        if ds_value != int(ds_value) or ds_value < 0:
            raise NavError(f"{where}: non-integer data sources {ds_value}")
        if values[FIELD["iodnav"]] != int(values[FIELD["iodnav"]]):
            raise NavError(f"{where}: non-integer IODnav")
        records.append({
            "prn": prn,
            "toc": toc,
            "iodnav": int(values[FIELD["iodnav"]]),
            "data_sources": int(ds_value),
            "values": values,
            "tokens": [norm_token(tok) for tok in tokens],
            "pos": len(records),
        })
    stats["records"] = len(records)
    return records, dict(stats)


def is_inav(data_sources: int) -> bool:
    return bool(data_sources & INAV_CLOCK_BIT) and not data_sources & FNAV_CLOCK_BIT \
        and bool(data_sources & INAV_SIGNAL_BITS)


def select_records(records: list[dict]) -> tuple[list[dict], dict]:
    """I/NAV selection, blank-primary drop, exact-repeat dedup, (PRN, Toc, IODnav, file position) sort."""
    stats = Counter()
    ds_hist = Counter(rec["data_sources"] for rec in records)
    kept: list[dict] = []
    seen: dict[tuple, list[tuple]] = {}
    for rec in records:
        if not is_inav(rec["data_sources"]):
            stats["dropped_not_inav"] += 1
            continue
        if any(rec["values"][FIELD[name]] is None for name in PRIMARY_FIELDS):
            stats["dropped_blank_primary"] += 1
            continue
        key = (rec["prn"], rec["toc"], rec["iodnav"])
        content = tuple(rec["tokens"][FIELD[name]] for name in PRIMARY_FIELDS)
        variants = seen.setdefault(key, [])
        if content in variants:
            stats["dropped_exact_repeat"] += 1
            continue
        if variants:
            stats["kept_conflicting_variant"] += 1
        variants.append(content)
        kept.append(rec)
    kept.sort(key=lambda rec: (rec["prn"], rec["toc"], rec["iodnav"], rec["pos"]))
    stats["kept"] = len(kept)
    stats["satellites"] = len({rec["prn"] for rec in kept})
    return kept, {"counts": dict(stats), "data_sources_histogram": {str(k): v for k, v in sorted(ds_hist.items())}}


def resolve_data_root(repo_root: Path, data_dir: str) -> Path:
    path = Path(data_dir)
    return path if path.is_absolute() else repo_root / path


def load_source(data_root: Path, row: dict) -> tuple[str, str]:
    path = data_root / "downloads" / DATASET_ID / "nav" / row["filename"]
    raw = path.read_bytes()
    if len(raw) != int(row["size_bytes"]):
        raise NavError(f"{path}: size {len(raw)} != pinned {row['size_bytes']}")
    sha = hashlib.sha256(raw).hexdigest()
    if row["sha256"] and sha != row["sha256"]:
        raise NavError(f"{path}: sha256 {sha} != pinned {row['sha256']}")
    return gzip.decompress(raw).decode("ascii"), sha


def process_day(data_root: Path, row: dict) -> tuple[list[dict], dict, str]:
    doy = int(row["doy"])
    text, sha = load_source(data_root, row)
    records, file_stats = parse_nav(text, doy)
    kept, select_stats = select_records(records)
    if not kept:
        raise NavError(f"doy {doy:03d}: no I/NAV records")
    return kept, {"doy": doy, "file": file_stats, **select_stats}, sha


def command_check_downloads(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    data_root = resolve_data_root(repo_root, args.data_dir)
    rows = read_sources(Path(args.sources))
    total = 0
    for row in rows:
        kept, stats, _ = process_day(data_root, row)
        total += len(kept)
        print(f"check doy={row['doy']} records={stats['file']['records']} inav_kept={len(kept)}")
    print(f"check_downloads ok files={len(rows)} inav_records={total}")
    return 0


def command_build(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    data_root = resolve_data_root(repo_root, args.data_dir)
    rows = read_sources(Path(args.sources))
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for directory in (index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for series_id, _ in SERIES:
        series_dir = samples_root / series_id
        series_dir.mkdir(parents=True, exist_ok=True)
        for stale in series_dir.glob("*.bin"):
            stale.unlink()
    index_rows: list[dict] = []
    day_stats = []
    for row in rows:
        kept, stats, sha = process_day(data_root, row)
        doy = int(row["doy"])
        day_stats.append(stats)
        for series_id, field in SERIES:
            values = [rec["values"][FIELD[field]] for rec in kept]
            payload = struct.pack(f"<{len(values)}d", *values)
            rel = f"samples/{DATASET_ID}/{series_id}/{YEAR}_{doy:03d}.bin"
            (data_root / rel).write_bytes(payload)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "source_field": field,
                "doy": doy,
                "satellites": stats["counts"]["satellites"],
                "source_file": row["filename"],
                "source_sha256": sha,
                "min": min(values),
                "max": max(values),
                "distinct_values": len(set(values)),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        print(f"day doy={doy:03d} records={stats['file']['records']} kept={len(kept)} "
              f"sats={stats['counts']['satellites']} ds={stats['data_sources_histogram']}")
    index_rows.sort(key=lambda entry: (entry["series_id"], entry["doy"]))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for entry in index_rows:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    per_series = {}
    for series_id, _ in SERIES:
        entries = [e for e in index_rows if e["series_id"] == series_id]
        counts = sorted(e["value_count"] for e in entries)
        per_series[series_id] = {
            "samples": len(entries),
            "values": sum(counts),
            "bytes": 8 * sum(counts),
            "median_values": counts[len(counts) // 2],
            "min_values": counts[0],
            "max_values": counts[-1],
        }
    totals = Counter()
    for stats in day_stats:
        totals.update(stats["counts"])
        totals["records"] += stats["file"]["records"]
        totals["toc_outside_file_day"] += stats["file"].get("toc_outside_file_day", 0)
    totals.pop("satellites", None)
    present = {int(row["doy"]) for row in rows}
    summary = {
        "dataset_id": DATASET_ID,
        "files": len(rows),
        "absent_days": [d for d in range(1, 367) if d not in present],
        "totals": dict(totals),
        "per_series": per_series,
        "samples": len(index_rows),
        "values": sum(e["value_count"] for e in index_rows),
        "bytes": sum(e["sample_size_bytes"] for e in index_rows),
        "days": day_stats,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    first = per_series[SERIES[0][0]]
    print(f"build_summary files={len(rows)} samples={len(index_rows)} values={summary['values']} "
          f"bytes={summary['bytes']} per_series_samples={first['samples']} "
          f"median_values={first['median_values']} min_values={first['min_values']} "
          f"max_values={first['max_values']} totals={dict(totals)}")
    return 0


def fmt(value: float | None) -> str:
    if value is None:
        return " " * FIELD_WIDTH
    return f"{value: .12e}"


def synthetic_record(prn: int, hour: int, minute: int, values: list[float | None]) -> list[str]:
    head = f"E{prn:02d} 2024 01 01 {hour:02d} {minute:02d} 00" + "".join(fmt(v) for v in values[0:3])
    lines = [head]
    for line_no in range(7):
        lines.append(("    " + "".join(fmt(v) for v in values[3 + 4 * line_no:7 + 4 * line_no])).rstrip())
    return lines


def command_selftest(_: argparse.Namespace) -> int:
    header = [
        "     3.05           N: GNSS NAV DATA    E: Galileo          RINEX VERSION / TYPE",
        "BNC 2.13.0          BKG Frankfurt       20240102 091622 UTC PGM / RUN BY / DATE",
        "                                                            END OF HEADER",
    ]

    def make(seed: float, ds: int, iod: int) -> list[float | None]:
        vals: list[float | None] = [seed * 1e-4 + 1e-6 * k - 3e-5 for k in range(31)]
        vals[FIELD["iodnav"]] = float(iod)
        vals[FIELD["crs"]] = -137.0625  # negative fields run together with the previous one
        vals[FIELD["data_sources"]] = float(ds)
        vals[FIELD["toe"]] = 86400.0
        vals[FIELD["sqrt_a"]] = 5440.614271160 + seed
        vals[FIELD["delta_n"]] = -2.98e-9
        vals[FIELD["spare2"]] = vals[FIELD["spare3"]] = vals[FIELD["spare4"]] = None
        return vals

    body: list[str] = []
    body += synthetic_record(9, 0, 10, make(2.0, 517, 5))
    body += synthetic_record(5, 0, 10, make(1.0, 517, 7))
    body += synthetic_record(5, 0, 10, make(1.0, 258, 7))   # F/NAV twin: dropped
    body += synthetic_record(5, 0, 0, make(0.5, 513, 6))    # I/NAV E1-B only: kept
    body += synthetic_record(5, 0, 10, make(1.0, 517, 7))   # exact repeat: dropped
    blank = make(3.0, 517, 8)
    blank[FIELD["bgd_e5b_e1"]] = None
    body += synthetic_record(12, 0, 20, blank)              # blank primary: dropped
    text = "\n".join(header + body) + "\n"
    if "e+00-1.370625" not in text:
        raise NavError("selftest did not produce run-together negative fields")
    records, file_stats = parse_nav(text, 1)
    assert file_stats["records"] == 6, file_stats
    kept, stats = select_records(records)
    counts = stats["counts"]
    assert counts["kept"] == 3 and counts["dropped_not_inav"] == 1, counts
    assert counts["dropped_exact_repeat"] == 1 and counts["dropped_blank_primary"] == 1, counts
    assert [(r["prn"], r["toc"][4]) for r in kept] == [(5, 0), (5, 10), (9, 10)], kept
    assert kept[0]["values"][FIELD["crs"]] == -137.0625
    assert kept[1]["values"][FIELD["sqrt_a"]] == float(f"{5440.614271160 + 1.0:.12e}")
    for bad, message in (
        (text.replace("-1.370625000000e+02", "-1.37062500000e+002", 1), "malformed"),
        (text.replace("END OF HEADER", "END OF HEADEX"), "END OF HEADER"),
        ("\n".join(header + body[:-1]) + "\n", "multiple of 8"),
        (text.replace("E: Galileo", "G: GPS    ", 1), "Galileo"),
    ):
        try:
            parse_nav(bad, 1)
        except NavError as exc:
            assert message in str(exc), (message, exc)
        else:
            raise AssertionError(f"selftest expected failure: {message}")
    assert is_inav(517) and is_inav(513) and is_inav(516) and not is_inav(258) and not is_inav(0)
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check-downloads", "build"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    handler = {"check-downloads": command_check_downloads, "build": command_build,
               "selftest": command_selftest}[args.command]
    try:
        return handler(args)
    except NavError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
