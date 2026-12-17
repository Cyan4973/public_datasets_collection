#!/usr/bin/env python3
"""Build GPS L1 C/A Doppler (D1C) int32 station-day samples from IGS CRINEX files.

Subcommands:
  selftest          run the CRINEX decoder self-test (synthetic inputs)
  check-downloads   validate every downloaded file's CRINEX/RINEX header
  build             decode every kept station-day and write samples + index

Only local files under ${DATA_DIR}/downloads/<id>/obs/ are read. Nothing
decompressed is stored: gzip -> CRINEX lines -> int32 in one stream.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import gzip
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crxd1c  # noqa: E402

DATASET_ID = "igs_bkg_rinex3_gps_l1_doppler_i32"
SERIES_ID = "gps_l1ca_doppler_d1c_mhz_i32"
YEAR = 2025
# Selection thresholds on the full decoded day (verify_d1c.py re-applies them).
MIN_VALUES = 1000              # station-days with fewer GPS D1C values are dropped
COARSE_256_FRACTION = 0.6      # > 60% of values on the 1/256 Hz grid -> coarse lattice
COARSE_10_FRACTION = 0.3       # > 30% of values multiple of 10 mHz -> 0.01 Hz lattice
MAX_ABS_MHZ = 10_000_000       # |D1C| > 10 kHz is not a static-receiver L1 Doppler
INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1


def data_root(repo_root: str, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else Path(repo_root) / p


def read_sources(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    return rows


def kept_rows(sources: str) -> list[dict]:
    return [r for r in read_sources(sources) if r["selection"] == "keep"]


def day_string(doy: str) -> str:
    d = dt.date(YEAR, 1, 1) + dt.timedelta(days=int(doy) - 1)
    return d.isoformat()


def on_grid_256(v: int) -> bool:
    x = v * 0.256
    return abs(x - round(x)) <= 0.128 + 1e-9


def lattice_stats(values: list[int]) -> dict:
    n = len(values)
    if n == 0:
        return {"frac256": 0.0, "frac10": 0.0, "gcd": 0, "last_digit": [0] * 10}
    g = 0
    digits = [0] * 10
    on256 = 0
    for v in values:
        g = math.gcd(g, v)
        digits[abs(v) % 10] += 1
        if on_grid_256(v):
            on256 += 1
    return {"frac256": on256 / n, "frac10": digits[0] / n, "gcd": g, "last_digit": digits}


def cmd_check_downloads(args) -> None:
    root = data_root(args.repo_root, args.data_dir)
    obs_dir = root / "downloads" / DATASET_ID / "obs"
    bad = 0
    rows = kept_rows(args.sources)
    for r in rows:
        path = obs_dir / r["filename"]
        try:
            with gzip.open(path, "rt", encoding="latin-1", newline="\n") as fh:
                hdr = crxd1c.parse_header(iter(fh))
        except (crxd1c.CrxError, OSError, EOFError) as exc:
            print(f"BAD {r['filename']}: {exc}", file=sys.stderr)
            bad += 1
            continue
        g = hdr["obs_types"].get("G", [])
        if "D1C" not in g:
            print(f"BAD {r['filename']}: GPS D1C not declared", file=sys.stderr)
            bad += 1
            continue
        if str(g.index("D1C")) != r["d1c_index"] or hdr["receiver_type"] != r["receiver_type"]:
            print(f"BAD {r['filename']}: header differs from sources.tsv "
                  f"(D1C index {g.index('D1C')} vs {r['d1c_index']}, receiver {hdr['receiver_type']!r})",
                  file=sys.stderr)
            bad += 1
    if bad:
        sys.exit(f"FATAL: {bad} downloaded files failed CRINEX header validation")
    print(f"check-downloads ok: {len(rows)} CRINEX 3.0 headers with GPS D1C")


def cmd_build(args) -> None:
    root = data_root(args.repo_root, args.data_dir)
    obs_dir = root / "downloads" / DATASET_ID / "obs"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    rows = kept_rows(args.sources)
    index_rows = []
    day_rows = []
    seg_rows = []
    by_receiver = collections.defaultdict(lambda: {"station_days": 0, "kept": 0, "values": 0,
                                                    "on256": 0.0, "zero10": 0.0, "digits": [0] * 10})
    decode_errors = 0
    for n_done, r in enumerate(rows, 1):
        path = obs_dir / r["filename"]
        rec = {"doy": r["doy"], "station": r["station"], "filename": r["filename"],
               "receiver_type": r["receiver_type"]}
        try:
            res = crxd1c.decode_observable(path, "G", "D1C", day=day_string(r["doy"]))
        except crxd1c.CrxError as exc:
            decode_errors += 1
            rec.update(decision="excluded_decode_error", note=str(exc))
            day_rows.append(rec)
            print(f"[{n_done}/{len(rows)}] {r['filename']} EXCLUDED decode error: {exc}")
            continue
        values, segments = crxd1c.flatten(res["series"])
        lat = lattice_stats(values)
        st = res["stats"]
        rec.update(receiver_type=res["header"]["receiver_type"], values=len(values), satellites=len(segments),
                   emitted_epochs=st["emitted_epochs"], data_epochs=st["data_epochs"],
                   off_grid_epochs=st["off_grid_epochs"], off_day_epochs=st["off_day_epochs"],
                   non_monotonic_epochs=st["non_monotonic_epochs"], events=st["events"],
                   arc_inits=st["arc_inits"], blank_fields=st["blank_fields"],
                   min=min(values) if values else None, max=max(values) if values else None,
                   frac256=round(lat["frac256"], 4), frac10=round(lat["frac10"], 4), gcd=lat["gcd"])
        rt = by_receiver[rec["receiver_type"]]
        rt["station_days"] += 1
        rt["values"] += len(values)
        rt["on256"] += lat["frac256"] * len(values)
        rt["zero10"] += lat["frac10"] * len(values)
        rt["digits"] = [a + b for a, b in zip(rt["digits"], lat["last_digit"])]
        if len(values) < MIN_VALUES:
            decision = "excluded_too_few_values"
        elif lat["frac256"] > COARSE_256_FRACTION:
            decision = "excluded_coarse_lattice_1_256_hz"
        elif lat["frac10"] > COARSE_10_FRACTION:
            decision = "excluded_coarse_lattice_0_01_hz"
        elif max(abs(rec["min"]), abs(rec["max"])) > MAX_ABS_MHZ:
            decision = "excluded_implausible_range"
        else:
            decision = "kept"
        rec["decision"] = decision
        day_rows.append(rec)
        if decision != "kept":
            print(f"[{n_done}/{len(rows)}] {r['filename']} {decision} values={len(values)} "
                  f"frac256={lat['frac256']:.3f} frac10={lat['frac10']:.3f} min={rec['min']} max={rec['max']}")
            continue
        if rec["min"] < INT32_MIN or rec["max"] > INT32_MAX:
            sys.exit(f"FATAL: {r['filename']} value outside int32")
        rt["kept"] += 1
        arr = array.array("i", values)
        if arr.itemsize != 4:
            sys.exit("FATAL: array('i') is not 32-bit on this platform")
        if sys.byteorder != "little":
            arr.byteswap()
        name = f"{YEAR}{r['doy']}_{r['station']}.bin"
        (out_dir / name).write_bytes(arr.tobytes())
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": 4 * len(values), "value_count": len(values),
            "min": rec["min"], "max": rec["max"],
            "source_file": r["filename"], "station": r["station"], "doy": int(r["doy"]),
            "receiver_type": rec["receiver_type"], "satellites": len(segments),
        })
        seg_rows.append({"sample_path": rel, "segments": [[s, o, c] for s, o, c in segments]})
        if n_done % 50 == 0:
            print(f"[{n_done}/{len(rows)}] built {len(index_rows)} samples")

    if decode_errors > max(3, len(rows) // 20):
        sys.exit(f"FATAL: {decode_errors} station-days failed to decode")
    if not index_rows:
        sys.exit("FATAL: no samples built")
    index_rows.sort(key=lambda x: x["sample_path"])
    seg_rows.sort(key=lambda x: x["sample_path"])
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "segments.jsonl", "w", encoding="utf-8") as fh:
        for row in seg_rows:
            fh.write(json.dumps(row) + "\n")
    cols = ["doy", "station", "filename", "receiver_type", "decision", "values", "satellites",
            "emitted_epochs", "data_epochs", "off_grid_epochs", "off_day_epochs", "non_monotonic_epochs",
            "events", "arc_inits", "blank_fields", "min", "max", "frac256", "frac10", "gcd", "note"]
    with open(filt_dir / "station_days.tsv", "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for rec in day_rows:
            fh.write("\t".join("" if rec.get(c) is None else str(rec.get(c, "")) for c in cols) + "\n")
    with open(filt_dir / "lattice_by_receiver.tsv", "w", encoding="utf-8") as fh:
        fh.write("receiver_type\tstation_days\tkept\tvalues\tfrac_on_1_256_hz_grid\tfrac_last_digit_0\t"
                 "last_digit_hist_0_9\n")
        for name in sorted(by_receiver):
            rt = by_receiver[name]
            nv = max(rt["values"], 1)
            fh.write(f"{name}\t{rt['station_days']}\t{rt['kept']}\t{rt['values']}\t{rt['on256'] / nv:.4f}\t"
                     f"{rt['zero10'] / nv:.4f}\t{','.join(map(str, rt['digits']))}\n")
    total_values = sum(r["value_count"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    decisions = collections.Counter(rec["decision"] for rec in day_rows)
    summary = {
        "candidate_station_days": len(rows), "samples": len(index_rows), "total_values": total_values,
        "total_bytes": 4 * total_values, "median_values": counts[len(counts) // 2],
        "min_values": counts[0], "max_values": counts[-1],
        "stations": len({r["station"] for r in index_rows}),
        "global_min": min(r["min"] for r in index_rows), "global_max": max(r["max"] for r in index_rows),
        "decisions": dict(sorted(decisions.items())),
        "samples_per_doy": dict(sorted(collections.Counter(r["doy"] for r in index_rows).items())),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("check-downloads", "build"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        crxd1c.selftest()
    elif args.cmd == "check-downloads":
        cmd_check_downloads(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    main()
