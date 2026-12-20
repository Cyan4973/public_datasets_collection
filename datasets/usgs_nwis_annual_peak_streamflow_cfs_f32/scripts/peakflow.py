#!/usr/bin/env python3
"""USGS NWIS peak-flow file (state retrievals, RDB) -> float32 peak_va samples.

Subcommands:
  check-rdb   validate one freshly downloaded RDB file (used by download.sh)
  inventory   write download_inventory.json for all pinned states
  build       emit one little-endian float32 sample per state + samples.jsonl
  selftest    run the parser on a small synthetic RDB

Pure standard library. No network I/O (download.sh uses curl).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import struct
import sys
from pathlib import Path

DATASET_ID = "usgs_nwis_annual_peak_streamflow_cfs_f32"
SERIES_ID = "peak_va_cfs_f32"
URL_TEMPLATE = "https://nwis.waterdata.usgs.gov/nwis/peak?state_cd={st}&group_key=NONE&format=rdb"
REQUIRED_COLUMNS = ("agency_cd", "site_no", "peak_dt", "peak_va", "peak_cd")
WIDTH_FIELD = re.compile(r"^\d+[sdn]$")
SITE_NO = re.compile(r"^\d{8,15}$")
PEAK_VALUE = re.compile(r"^\d+(\.\d+)?$")
KEPT_AGENCY = "USGS"
MAX_PLAUSIBLE_CFS = 10_000_000.0
MIN_NONBLANK_PER_STATE = 50


class RdbError(Exception):
    pass


def read_states(path: Path) -> list[tuple[str, str]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["state_cd", "name"]:
            raise SystemExit(f"bad states.tsv header: {header}")
        for line in handle:
            line = line.rstrip("\n")
            if line:
                code, name = line.split("\t")
                rows.append((code, name))
    if len(rows) != 52 or len({c for c, _ in rows}) != 52:
        raise SystemExit("states.tsv must list 52 distinct jurisdictions")
    return rows


def parse_rdb(raw: bytes) -> dict:
    """Parse an NWIS peak-flow RDB file. Raises RdbError on anything unexpected."""
    head = raw[:2048].lstrip().lower()
    if head.startswith(b"<!doctype") or head.startswith(b"<html") or b"<html" in head:
        raise RdbError("payload is HTML, not RDB (error page or retirement notice)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    lines = [line.rstrip("\r") for line in text.split("\n")]
    comments = [line for line in lines if line.startswith("#")]
    body = [line for line in lines if line and not line.startswith("#")]
    comment_text = "\n".join(comments)
    if "annual peak streamflow data" not in comment_text:
        raise RdbError("comment block does not announce annual peak streamflow data")
    retrieved = ""
    for line in comments:
        match = re.match(r"^#\s*Retrieved:\s*(.+?)\s*$", line)
        if match:
            retrieved = match.group(1)
            break
    if not retrieved:
        raise RdbError("missing '# Retrieved:' line")
    if len(body) < 3:
        raise RdbError("no data rows after header and width row")
    header = [field.strip() for field in body[0].split("\t")]
    for column in REQUIRED_COLUMNS:
        if column not in header:
            raise RdbError(f"header lacks column {column}: {header}")
    widths = [field.strip() for field in body[1].split("\t")]
    if len(widths) != len(header) or not all(WIDTH_FIELD.match(w) for w in widths):
        raise RdbError(f"bad RDB width row: {body[1]!r}")
    index = {name: header.index(name) for name in REQUIRED_COLUMNS}
    rows = []
    for number, line in enumerate(body[2:], 3):
        fields = [field.strip() for field in line.split("\t")]
        if len(fields) != len(header):
            raise RdbError(f"data line {number} has {len(fields)} fields, header has {len(header)}")
        agency = fields[index["agency_cd"]]
        site = fields[index["site_no"]]
        if not agency or not SITE_NO.match(site):
            raise RdbError(f"data line {number}: bad agency_cd/site_no {agency!r}/{site!r}")
        rows.append((agency, site, fields[index["peak_dt"]], fields[index["peak_va"]], fields[index["peak_cd"]]))
    return {"retrieved": retrieved, "header": header, "rows": rows, "data_lines": body}


def extract_values(parsed: dict) -> dict:
    """Apply the missing-value policy and convert peak_va to float32-representable floats."""
    values: list[float] = []
    blank = 0
    non_usgs = 0
    sites = set()
    for agency, site, peak_dt, peak_va, _peak_cd in parsed["rows"]:
        if agency != KEPT_AGENCY:
            non_usgs += 1
            continue
        if peak_va == "":
            blank += 1
            continue
        if not PEAK_VALUE.match(peak_va):
            raise RdbError(f"non-numeric peak_va {peak_va!r} at site {site} {peak_dt}")
        value = float(peak_va)
        if not (0.0 <= value <= MAX_PLAUSIBLE_CFS):
            raise RdbError(f"implausible peak_va {peak_va!r} at site {site} {peak_dt}")
        stored = struct.unpack("<f", struct.pack("<f", value))[0]
        if not math.isfinite(stored):
            raise RdbError(f"non-finite float32 for {peak_va!r}")
        values.append(stored)
        sites.add(site)
    return {"values": values, "blank_skipped": blank, "non_usgs_skipped": non_usgs, "sites": len(sites)}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def data_sha256(parsed: dict) -> str:
    """Hash of the non-comment lines only (the '# Retrieved:' stamp changes per request)."""
    return sha256_bytes(("\n".join(parsed["data_lines"]) + "\n").encode("utf-8"))


def cmd_check_rdb(args: argparse.Namespace) -> None:
    raw = Path(args.file).read_bytes()
    try:
        parsed = parse_rdb(raw)
        extracted = extract_values(parsed)
    except RdbError as exc:
        raise SystemExit(f"INVALID {args.file}: {exc}")
    kept = len(extracted["values"])
    if kept < MIN_NONBLANK_PER_STATE:
        raise SystemExit(f"INVALID {args.file}: only {kept} usable USGS peak_va values")
    print(
        f"ok {Path(args.file).name} bytes={len(raw)} rows={len(parsed['rows'])} kept={kept} "
        f"blank={extracted['blank_skipped']} non_usgs={extracted['non_usgs_skipped']} "
        f"sites={extracted['sites']} retrieved='{parsed['retrieved']}'"
    )


def cmd_inventory(args: argparse.Namespace) -> None:
    download_dir = Path(args.download_dir)
    entries = []
    for code, name in read_states(Path(args.states)):
        path = download_dir / f"{code}.rdb"
        raw = path.read_bytes()
        parsed = parse_rdb(raw)
        extracted = extract_values(parsed)
        entries.append({
            "state_cd": code,
            "name": name,
            "url": URL_TEMPLATE.format(st=code),
            "local_path": f"downloads/{DATASET_ID}/{code}.rdb",
            "size_bytes": len(raw),
            "sha256": sha256_bytes(raw),
            "data_sha256": data_sha256(parsed),
            "retrieved": parsed["retrieved"],
            "data_rows": len(parsed["rows"]),
            "usgs_peak_va_values": len(extracted["values"]),
            "blank_peak_va_skipped": extracted["blank_skipped"],
            "non_usgs_rows_skipped": extracted["non_usgs_skipped"],
            "usgs_sites_with_values": extracted["sites"],
        })
    inventory = {
        "dataset_id": DATASET_ID,
        "states": entries,
        "total_size_bytes": sum(e["size_bytes"] for e in entries),
        "total_usgs_peak_va_values": sum(e["usgs_peak_va_values"] for e in entries),
    }
    out = download_dir / "download_inventory.json"
    out.write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    print(f"inventory states={len(entries)} bytes={inventory['total_size_bytes']} "
          f"values={inventory['total_usgs_peak_va_values']} -> {out}")


def cmd_build(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir)
    download_dir = data_dir / "downloads" / DATASET_ID
    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    by_state = {e["state_cd"]: e for e in inventory["states"]}
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filtered_dir = data_dir / "filtered" / DATASET_ID
    for directory in (sample_dir, index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    counts_lines = ["state_cd\tname\tdata_rows\tnon_usgs_rows_skipped\tblank_peak_va_skipped\tvalues\tsites\tmin_cfs\tmax_cfs\tretrieved"]
    for code, name in read_states(Path(args.states)):
        entry = by_state.get(code)
        if entry is None:
            raise SystemExit(f"state {code} missing from download inventory")
        raw = (download_dir / f"{code}.rdb").read_bytes()
        if sha256_bytes(raw) != entry["sha256"]:
            raise SystemExit(f"{code}.rdb changed since download (sha256 mismatch)")
        parsed = parse_rdb(raw)
        extracted = extract_values(parsed)
        values = extracted["values"]
        if len(values) != entry["usgs_peak_va_values"]:
            raise SystemExit(f"{code}: value count differs from inventory")
        payload = struct.pack(f"<{len(values)}f", *values)
        out = sample_dir / f"{code}.bin"
        out.write_bytes(payload)
        vmin, vmax = min(values), max(values)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{code}.bin",
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "state_cd": code,
            "source_url": entry["url"],
            "source_sha256": entry["sha256"],
            "source_data_sha256": entry["data_sha256"],
            "retrieved": entry["retrieved"],
            "data_rows": len(parsed["rows"]),
            "non_usgs_rows_skipped": extracted["non_usgs_skipped"],
            "blank_peak_va_skipped": extracted["blank_skipped"],
            "usgs_sites_with_values": extracted["sites"],
            "min": vmin,
            "max": vmax,
            "sha256": sha256_bytes(payload),
        })
        counts_lines.append("\t".join(str(x) for x in (
            code, name, len(parsed["rows"]), extracted["non_usgs_skipped"], extracted["blank_skipped"],
            len(values), extracted["sites"], repr(vmin), repr(vmax), entry["retrieved"])))
        print(f"{code}: values={len(values)} blank={extracted['blank_skipped']} "
              f"non_usgs={extracted['non_usgs_skipped']} sites={extracted['sites']} min={vmin!r} max={vmax!r}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    (filtered_dir / "state_counts.tsv").write_text("\n".join(counts_lines) + "\n", encoding="utf-8")
    counts = [r["value_count"] for r in index_rows]
    print(f"build summary samples={len(index_rows)} values={sum(counts)} "
          f"bytes={sum(r['sample_size_bytes'] for r in index_rows)} median={statistics.median(counts)} "
          f"min_sample={min(counts)} max_sample={max(counts)}")


SYNTHETIC = (
    "#\n# U.S. Geological Survey\n# Retrieved: 2026-12-20 11:18:39 EST\n"
    "# This file contains the annual peak streamflow data.\n#\n"
    "agency_cd\tsite_no\tpeak_dt\tpeak_tm\tpeak_va\tpeak_cd\tgage_ht\r\n"
    "5s\t15s\t10d\t6s\t8s\t33s\t8s\r\n"
    "USGS\t01106000\t1941-02-08\t\t154\t\t4.60\r\n"
    "USGS\t01106000\t1942-02-17\t\t0.13\t2\t4.09\r\n"
    "USGS\t01106000\t1943-00-00\t\t\t7\t9.10\r\n"
    "USARS\t08000000\t1950-05-01\t\t999\t\t\r\n"
    "USGS\t08000001\t2025-07-16\t16:30\t1160000\t5,C\t\r\n"
)


def cmd_selftest(_args: argparse.Namespace) -> None:
    parsed = parse_rdb(SYNTHETIC.encode())
    extracted = extract_values(parsed)
    expected = [154.0, struct.unpack("<f", struct.pack("<f", 0.13))[0], 1160000.0]
    assert extracted["values"] == expected, extracted
    assert extracted["blank_skipped"] == 1 and extracted["non_usgs_skipped"] == 1 and extracted["sites"] == 2
    assert parsed["retrieved"] == "2026-12-20 11:18:39 EST"
    payload = struct.pack("<3f", *extracted["values"])
    assert payload[:4] == bytes.fromhex("00001a43"), payload[:4].hex()  # 154.0f little-endian
    for bad in (
        "<!DOCTYPE html><html><title>USGS User Input Message</title></html>",
        SYNTHETIC.replace("peak_va", "peak_vx"),
        SYNTHETIC.replace("5s\t15s", "5s\tabc"),
        SYNTHETIC.replace("\t154\t", "\t15a\t"),
        SYNTHETIC.replace("# Retrieved", "# Fetched"),
    ):
        try:
            extract_values(parse_rdb(bad.encode()))
        except RdbError:
            continue
        raise AssertionError(f"accepted invalid input: {bad[:60]!r}")
    print("selftest ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-rdb")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_check_rdb)
    p = sub.add_parser("inventory")
    p.add_argument("--states", required=True)
    p.add_argument("--download-dir", required=True)
    p.set_defaults(func=cmd_inventory)
    p = sub.add_parser("build")
    p.add_argument("--states", required=True)
    p.add_argument("--data-dir", required=True)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    try:
        args.func(args)
    except RdbError as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
