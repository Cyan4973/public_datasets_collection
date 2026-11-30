#!/usr/bin/env python3
"""ILRS CRD full-rate (LAGEOS-1) parser, download validator and sample builder.

Pure standard library.  Subcommands:

  listing-check   compare the pinned sources.tsv against a fetched EDC listing
  plan            write a curl config for pinned files that are not yet present
  accept          move completed .part files whose size and gzip magic match
  check-downloads full semantic validation of every pinned daily file
  build           emit one little-endian float64 sample per daily file

CRD (Consolidated Laser Ranging Data format, ILRS) v1 and v2 share the
record-10 layout used here:

  10 sec_of_day time_of_flight sysconfig_id epoch_event filter_flag
     detector_channel stop_number receive_amplitude [transmit_amplitude]

Only field 3 (time_of_flight, seconds) is emitted.  Header records are matched
case-insensitively because station files in the EDC daily aggregates use both
"H1 CRD" and "h1 crd".
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import math
import os
import re
import sys
import zlib
from pathlib import Path

DATASET_ID = "ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64"
SERIES_ID = "lageos1_fullrate_two_way_time_of_flight_f64"
# Collected year: EDC fr_crd (CRD v1) is EDC's only full-rate archive for 2021;
# EDC fr_crd_v2/lageos1/ starts in August 2022 and absorbs most stations in 2023.
YEAR = "2021"
BASE_URL = f"https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/{YEAR}/"
TARGET_NAME = "lageos1"
TARGET_ILRS_ID = "7603901"
# H3 integer fields are compared numerically: some stations zero-pad the
# fixed-width integers (2021: GRSM writes "07603901", HERL writes NORAD
# "08820" and "CRD 01").  ILRS id, SIC and NORAD id must all match LAGEOS-1.
TARGET_IDS = (7603901, 1155, 8820)
TOF_MIN = 0.035
TOF_MAX = 0.070
DAILY_RE = re.compile(rf"lageos1_{YEAR}\d{{4}}\.frd\.gz")
# Daily files excluded from sources.tsv (also excluded by discover.sh and
# rejected by read_sources / verify_samples.py).
EXCLUDED = {
    # CHAL (7237) pass starting at line 17372 (10:16-10:19 UTC) is labelled
    # lageos1 7603901 1155 8820 but all 41,795 times of flight are
    # 0.1315-0.1353 s (about 19,700-20,300 km one way at 51-62 deg elevation),
    # physically impossible for LAGEOS-1 (0.035-0.070 s): a mislabelled
    # other target.  Whole-file rejection per the out-of-range policy.
    "lageos1_20210912.frd.gz": "mislabelled CHAL pass, TOF 0.1315-0.1353 s",
}


class CRDError(ValueError):
    pass


def read_sources(path: Path) -> list[tuple[str, int]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header[:2] != ["file_name", "size_bytes"]:
            raise SystemExit(f"unexpected sources.tsv header: {header}")
        for line in handle:
            if not line.strip():
                continue
            name, size, *_ = line.rstrip("\n").split("\t")
            if not DAILY_RE.fullmatch(name):
                raise SystemExit(f"sources.tsv row is not a {YEAR} daily file: {name}")
            if name in EXCLUDED:
                raise SystemExit(f"sources.tsv pins excluded file {name}: {EXCLUDED[name]}")
            rows.append((name, int(size)))
    names = [r[0] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("sources.tsv must be sorted and unique")
    return rows


def parse_listing(text: str) -> dict[str, int]:
    rows = re.findall(
        r"href='[^']*/([^'/]+)'>[^<]+</a></td>\s*<td[^>]*>(\d+)</td>", text
    )
    return {name: int(size) for name, size in rows}


def parse_crd_lines(lines, label: str = "<crd>") -> tuple[list[float], dict]:
    """Parse decoded CRD text lines; return (tof values in file order, stats).

    Raises CRDError on anything that contradicts the declared material.
    """
    values: list[float] = []
    stats = {
        "crd_versions": {},
        "stations": {},
        "passes": 0,
        "filter_flags": {},
        "epoch_events": {},
        "decimals": {},
        "h9": 0,
        "duplicate_records": 0,
        "h3_id_tokens": {},
    }
    seen: set[tuple[str, str]] = set()
    first = True
    in_pass = False
    for lineno, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        tokens = line.split()
        key = tokens[0].lower()
        if first:
            if key != "h1" or len(tokens) < 3 or tokens[1].upper() != "CRD":
                raise CRDError(f"{label}: first record is not an H1 CRD header: {line[:60]!r}")
            first = False
        if key == "h1":
            if len(tokens) < 3 or tokens[1].upper() != "CRD":
                raise CRDError(f"{label}:{lineno}: malformed H1 {line[:60]!r}")
            version = str(int(tokens[2]))
            if version not in ("1", "2"):
                raise CRDError(f"{label}:{lineno}: unsupported CRD version {tokens[2]!r}")
            stats["crd_versions"][version] = stats["crd_versions"].get(version, 0) + 1
            stats["passes"] += 1
            in_pass = True
        elif key == "h2":
            station = tokens[1] if len(tokens) > 1 else "?"
            stats["stations"][station] = stats["stations"].get(station, 0) + 1
        elif key == "h3":
            if (
                len(tokens) < 5
                or tokens[1].lower() != TARGET_NAME
                or not all(t.isdigit() for t in tokens[2:5])
                or tuple(int(t) for t in tokens[2:5]) != TARGET_IDS
            ):
                raise CRDError(f"{label}:{lineno}: target is not LAGEOS-1: {line[:60]!r}")
            stats["h3_id_tokens"][tokens[2]] = stats["h3_id_tokens"].get(tokens[2], 0) + 1
        elif key == "h4":
            # H4 data_type, start(6), end(6), release, trop, CoM, amp, stn delay,
            # s/c delay, range_type, data_quality_alert
            if len(tokens) < 22:
                raise CRDError(f"{label}:{lineno}: short H4 record {line!r}")
            # compared as integers: GLSL writes data type "00" (2021)
            if not (tokens[1].isdigit() and int(tokens[1]) == 0):
                raise CRDError(f"{label}:{lineno}: H4 data_type {tokens[1]} is not full rate (0)")
            if not (tokens[20].isdigit() and int(tokens[20]) == 2):
                raise CRDError(f"{label}:{lineno}: H4 range_type {tokens[20]} is not two-way (2)")
        elif key == "h8":
            in_pass = False
        elif key == "h9":
            stats["h9"] += 1
        elif key == "10":
            if not in_pass:
                raise CRDError(f"{label}:{lineno}: record 10 outside an H1..H8 pass block")
            if len(tokens) < 9:
                raise CRDError(f"{label}:{lineno}: short record 10 {line!r}")
            text = tokens[2]
            try:
                tof = float(text)
            except ValueError as exc:
                raise CRDError(f"{label}:{lineno}: non-numeric time of flight {text!r}") from exc
            if not math.isfinite(tof) or not (TOF_MIN <= tof <= TOF_MAX):
                raise CRDError(f"{label}:{lineno}: time of flight {text} outside [{TOF_MIN}, {TOF_MAX}] s")
            values.append(tof)
            pair = (tokens[1], text)
            if pair in seen:
                # verbatim upstream duplicate (same sec-of-day and TOF): kept
                stats["duplicate_records"] += 1
            else:
                seen.add(pair)
            for name, tok in (("epoch_events", tokens[4]), ("filter_flags", tokens[5])):
                stats[name][tok] = stats[name].get(tok, 0) + 1
            dec = str(len(text.split(".", 1)[1])) if "." in text else "0"
            stats["decimals"][dec] = stats["decimals"].get(dec, 0) + 1
    if first:
        raise CRDError(f"{label}: empty file")
    if not values:
        raise CRDError(f"{label}: no record-10 ranges")
    if stats["h9"] < 1:
        raise CRDError(f"{label}: missing H9 end-of-file record")
    return values, stats


def parse_gz(path: Path) -> tuple[list[float], dict]:
    with gzip.open(path, "rt", encoding="ascii", newline=None) as handle:
        return parse_crd_lines(handle, label=path.name)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def cmd_listing_check(args) -> None:
    listing = parse_listing(Path(args.listing).read_text(encoding="utf-8", errors="replace"))
    daily = {k: v for k, v in listing.items() if DAILY_RE.fullmatch(k)}
    if not daily:
        raise SystemExit(f"FATAL: listing contains no {YEAR} daily files (format change?)")
    problems = []
    for name, size in read_sources(Path(args.sources)):
        if name not in daily:
            problems.append(f"missing upstream: {name}")
        elif daily[name] != size:
            problems.append(f"size changed upstream: {name} pinned={size} listed={daily[name]}")
    extra = sorted(set(daily) - {n for n, _ in read_sources(Path(args.sources))} - set(EXCLUDED))
    excluded_live = sorted(set(daily) & set(EXCLUDED))
    if excluded_live:
        print(f"listing_note: {len(excluded_live)} excluded daily files ignored: {excluded_live}")
    if extra:
        print(f"listing_note: {len(extra)} unpinned daily files ignored: {extra[:5]}")
    if problems:
        for p in problems[:50]:
            print("FATAL:", p, file=sys.stderr)
        raise SystemExit(f"FATAL: {len(problems)} pinned files disagree with the live listing")
    print(f"listing_check=ok pinned_daily={len(daily) - len(extra) - len(excluded_live)} live_daily={len(daily)}")


def cmd_plan(args) -> None:
    downloads = Path(args.downloads)
    files_dir = downloads / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    pinned = {name for name, _ in read_sources(Path(args.sources))}
    pruned = 0
    for stale in sorted(files_dir.iterdir()):
        base = stale.name[: -len(".part")] if stale.name.endswith(".part") else stale.name
        if stale.is_file() and base.endswith(".frd.gz") and base not in pinned:
            stale.unlink()  # e.g. files of a previously pinned year
            pruned += 1
    if pruned:
        print(f"plan pruned_unpinned={pruned}")
    pending = 0
    with open(args.config, "w", encoding="utf-8") as cfg:
        for name, size in read_sources(Path(args.sources)):
            final = files_dir / name
            if final.is_file() and final.stat().st_size == size:
                continue
            if final.exists():
                final.unlink()
            part = files_dir / (name + ".part")
            if part.exists():
                part.unlink()  # EDC ignores Range: always refetch whole file
            cfg.write(f'url = "{BASE_URL}{name}"\noutput = "{part}"\n')
            pending += 1
    print(f"plan pending={pending}")


def cmd_accept(args) -> None:
    files_dir = Path(args.downloads) / "files"
    accepted = rejected = 0
    for name, size in read_sources(Path(args.sources)):
        part = files_dir / (name + ".part")
        if not part.exists():
            continue
        actual = part.stat().st_size
        with part.open("rb") as handle:
            magic = handle.read(2)
        if actual == size and magic == b"\x1f\x8b":
            part.rename(files_dir / name)
            accepted += 1
        else:
            print(f"reject {name}: bytes={actual} expected={size} magic={magic.hex()}")
            part.unlink()
            rejected += 1
    print(f"accept accepted={accepted} rejected={rejected}")


def cmd_check_downloads(args) -> None:
    files_dir = Path(args.downloads) / "files"
    sources = read_sources(Path(args.sources))
    bad = []
    total_values = 0
    lines = []
    for name, size in sources:
        path = files_dir / name
        if not path.is_file() or path.stat().st_size != size:
            bad.append(f"{name}: missing or wrong size")
            continue
        try:
            values, stats = parse_gz(path)
        except (CRDError, OSError, EOFError, zlib.error, UnicodeDecodeError) as exc:
            bad.append(f"{name}: {exc}")
            if args.delete_bad:
                path.unlink()
            continue
        total_values += len(values)
        lines.append(f"{name}\t{size}\t{sha256_of(path)}\t{len(values)}\n")
    if bad:
        for b in bad[:50]:
            print("FATAL:", b, file=sys.stderr)
        raise SystemExit(f"FATAL: {len(bad)} downloaded files failed semantic validation")
    Path(args.downloads, "sha256.tsv").write_text(
        "file_name\tsize_bytes\tsha256\ttof_records\n" + "".join(lines), encoding="utf-8"
    )
    print(f"check_downloads=ok files={len(sources)} tof_records={total_values}")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    files_dir = Path(args.downloads) / "files"
    sources = read_sources(Path(args.sources))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    per_file = []
    agg = {"filter_flags": {}, "epoch_events": {}, "decimals": {}, "crd_versions": {}, "stations": {}, "h3_id_tokens": {}}
    month_values: dict[str, int] = {}
    duplicate_total = 0
    for name, size in sources:
        path = files_dir / name
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"FATAL: missing or wrong-size local file {path}; run download.sh")
        values, stats = parse_gz(path)
        arr = array.array("d", values)
        if sys.byteorder != "little":
            arr.byteswap()
        stem = name[: -len(".frd.gz")]
        out = out_dir / f"{stem}.bin"
        tmp = out.with_suffix(".bin.tmp")
        with tmp.open("wb") as handle:
            arr.tofile(handle)
        os.replace(tmp, out)
        nbytes = out.stat().st_size
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "source_file": name,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": nbytes,
                "value_count": len(values),
                "min": min(values),
                "max": max(values),
                "passes": stats["passes"],
                "stations": sorted(stats["stations"]),
            }
        )
        per_file.append({"file": name, "values": len(values), **{k: stats[k] for k in ("passes", "stations", "filter_flags", "epoch_events", "decimals", "crd_versions", "duplicate_records", "h3_id_tokens")}})
        month = stem[len("lageos1_"):][:6]
        month_values[month] = month_values.get(month, 0) + len(values)
        duplicate_total += stats["duplicate_records"]
        for key in agg:
            for k, v in stats[key].items():
                agg[key][k] = agg[key].get(k, 0) + v
        print(f"built {stem} values={len(values)} passes={stats['passes']} dup={stats['duplicate_records']}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_values": counts[0],
        "max_values": counts[-1],
        "aggregate": agg,
        "station_count": len(agg["stations"]),
        "month_values": month_values,
        "duplicate_records_total": duplicate_total,
        "files": per_file,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    print(
        f"build_summary samples={summary['sample_count']} values={summary['total_values']} "
        f"bytes={summary['total_size_bytes']} median_values={summary['median_values']} "
        f"filter_flags={agg['filter_flags']} crd_versions={agg['crd_versions']} "
        f"stations={len(agg['stations'])} duplicate_records={duplicate_total}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listing-check")
    p.add_argument("--sources", required=True)
    p.add_argument("--listing", required=True)
    p.set_defaults(func=cmd_listing_check)
    for name, func in (("plan", cmd_plan), ("accept", cmd_accept), ("check-downloads", cmd_check_downloads)):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        if name == "plan":
            p.add_argument("--config", required=True)
        if name == "check-downloads":
            p.add_argument("--delete-bad", action="store_true")
        p.set_defaults(func=func)
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.set_defaults(func=cmd_build)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
