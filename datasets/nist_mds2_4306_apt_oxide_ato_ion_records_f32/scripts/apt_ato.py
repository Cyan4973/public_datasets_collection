#!/usr/bin/env python3
"""NIST mds2-4306 atom-probe ATO recipe helper (pure standard library).

Subcommands:
  discover      build sources.tsv from a local RMM record JSON and the HR CSVs
  check-ato     validate one downloaded ATO file (header version 3, record size)
  build         decode the pinned ATO files into per-column float32 samples
  verify        independently re-derive every sample and check the index

ATO layout (ReadMe.txt of mds2-4306): an 8-byte header (two little-endian
int32: 0 and the format version 3) followed by N interleaved records of 14
little-endian IEEE-754 float32 values:
   1 Px (A)  2 Py (A)  3 Pz (A)  4 Mass (Da)  5 ClusterID (not used)
   6 PulseNb  7 Vdc (kV)  8 ToF (us)  9 Xdtc (cm)  10 Ydtc (cm)
  11 MCP amplitude (not used)  12 VdcShankAngle (not used)
  13 FourierR (not used)  14 FourierI (not used)
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nist_mds2_4306_apt_oxide_ato_ion_records_f32"
OXIDES = ["FeO", "Fe2O3", "Fe3O4", "NiO", "NiFe2O4"]
PER_OXIDE = 6
MAX_FILE_BYTES = 60_000_000
RECORD_FLOATS = 14
RECORD_BYTES = RECORD_FLOATS * 4
HEADER_BYTES = 8
ATO_VERSION = 3

# (series_id, zero-based ATO column, short label)
SERIES = [
    ("apt_px_angstrom_f32", 0, "Px"),
    ("apt_py_angstrom_f32", 1, "Py"),
    ("apt_pz_angstrom_f32", 2, "Pz"),
    ("apt_mass_to_charge_da_f32", 3, "Mass"),
    ("apt_vdc_kv_f32", 6, "Vdc"),
    ("apt_tof_us_f32", 7, "ToF"),
    ("apt_detector_x_cm_f32", 8, "Xdtc"),
    ("apt_detector_y_cm_f32", 9, "Ydtc"),
]
# Columns the ReadMe marks "Not used": must be all zero in every file.
UNUSED_ZERO_COLUMNS = [4, 10, 11, 12, 13]
PULSE_COLUMN = 5  # dropped: integer counter stored as float32

SOURCE_FIELDS = [
    "kind", "oxide", "name", "specimen_id", "laser_pe_pj", "detection_rate_pct",
    "temperature_k", "size_bytes", "sha256", "local_name", "url",
]


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCE_FIELDS:
        die(f"unexpected sources.tsv header in {path}")
    return rows


def paths(repo_root: str, data_dir: str) -> dict[str, Path]:
    root = Path(repo_root) / data_dir
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID,
        "index": root / "index" / DATASET_ID,
        "filtered": root / "filtered" / DATASET_ID,
    }


# ---------------------------------------------------------------- discover

def cmd_discover(args: argparse.Namespace) -> None:
    record = json.loads(Path(args.rmm).read_text(encoding="utf-8"))
    record = record["ResultData"][0] if "ResultData" in record else record
    if record.get("@id") != "ark:/88434/mds2-4306":
        die(f"unexpected record id {record.get('@id')!r}")
    components = record["components"]
    by_path = {c["filepath"]: c for c in components if c.get("filepath") and c.get("downloadURL")}

    rows: list[dict] = []

    def meta_row(kind: str, filepath: str, oxide: str = "") -> None:
        comp = by_path[filepath]
        rows.append({
            "kind": kind, "oxide": oxide, "name": filepath, "specimen_id": "",
            "laser_pe_pj": "", "detection_rate_pct": "", "temperature_k": "",
            "size_bytes": str(comp["size"]), "sha256": comp["checksum"]["hash"],
            "local_name": filepath, "url": comp["downloadURL"],
        })

    meta_row("readme", "ReadMe.txt")
    ato_rows: list[dict] = []
    for oxide in OXIDES:
        meta_row("csv", f"{oxide}-HR.csv", oxide)
        folder = f"{oxide} HR Data/{oxide} - HR ATO/"
        atos = {
            fp[len(folder):-4]: comp for fp, comp in by_path.items()
            if fp.startswith(folder) and fp.endswith(".ato")
        }
        with open(Path(args.csv_dir) / f"{oxide}-HR.csv", encoding="utf-8-sig", newline="") as handle:
            experiments = list(csv.DictReader(handle))
        eligible = []
        for exp in experiments:
            if exp["Platform"] != "LEAP 4000X HR":
                die(f"non-HR platform row in {oxide}-HR.csv: {exp['Platform']!r}")
            comp = atos.get(exp["Reconstruction Name"])
            if comp is None or int(comp["size"]) > MAX_FILE_BYTES:
                continue
            eligible.append((exp, comp))
        eligible.sort(key=lambda item: (
            float(item[0]["Laser PE (pJ)"]), float(item[0]["Detection Rate (%)"]),
            float(item[0]["Temperature (K, set point)"]), item[0]["Reconstruction Name"]))
        count = len(eligible)
        picks = sorted({round(i * (count - 1) / (PER_OXIDE - 1)) for i in range(PER_OXIDE)})
        if len(picks) != PER_OXIDE:
            die(f"{oxide}: only {count} eligible files")
        for pick in picks:
            exp, comp = eligible[pick]
            size = int(comp["size"])
            if (size - HEADER_BYTES) % RECORD_BYTES:
                die(f"{comp['filepath']}: size {size} is not 8 + k*56")
            name = exp["Reconstruction Name"]
            ato_rows.append({
                "kind": "ato", "oxide": oxide, "name": name,
                "specimen_id": exp["Specimen ID"].strip(),
                "laser_pe_pj": exp["Laser PE (pJ)"],
                "detection_rate_pct": exp["Detection Rate (%)"],
                "temperature_k": exp["Temperature (K, set point)"],
                "size_bytes": str(size), "sha256": comp["checksum"]["hash"],
                "local_name": f"{oxide}__{name}.ato", "url": comp["downloadURL"],
            })
        print(f"{oxide}: eligible={count} picked={[eligible[p][0]['Reconstruction Name'] for p in picks]}")
    rows.extend(ato_rows)

    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    ions = sum((int(r["size_bytes"]) - HEADER_BYTES) // RECORD_BYTES for r in ato_rows)
    total = sum(int(r["size_bytes"]) for r in rows)
    print(f"ato_files={len(ato_rows)} ions={ions} download_bytes={total} "
          f"per_series_bytes={ions * 4} primary_bytes={ions * 4 * len(SERIES)}")


# ---------------------------------------------------------------- check-ato

def check_ato_header(path: Path) -> int:
    size = path.stat().st_size
    with path.open("rb") as handle:
        header = handle.read(HEADER_BYTES)
    if len(header) != HEADER_BYTES:
        raise ValueError(f"{path.name}: truncated header")
    zero, version = struct.unpack("<2i", header)
    if zero != 0 or version != ATO_VERSION:
        raise ValueError(f"{path.name}: header ({zero},{version}) is not (0,{ATO_VERSION}) little-endian")
    if size <= HEADER_BYTES or (size - HEADER_BYTES) % RECORD_BYTES:
        raise ValueError(f"{path.name}: size {size} is not 8 + k*56")
    return (size - HEADER_BYTES) // RECORD_BYTES


def cmd_check_ato(args: argparse.Namespace) -> None:
    path = Path(args.path)
    try:
        ions = check_ato_header(path)
    except ValueError as exc:
        die(str(exc))
    # Spot-check the first records: finite values and plausible magnitudes.
    with path.open("rb") as handle:
        handle.seek(HEADER_BYTES)
        chunk = handle.read(RECORD_BYTES * min(ions, 1000))
    for record in struct.iter_unpack("<14f", chunk):
        if not all(math.isfinite(v) for v in record):
            die(f"{path.name}: non-finite value in leading records")
        if not (0.0 <= record[3] < 1000.0 and 0.0 < record[6] < 30.0 and 0.0 <= record[7] < 100.0):
            die(f"{path.name}: implausible leading record {record}")
    print(f"ato_ok file={path.name} ions={ions}")


# ---------------------------------------------------------------- build

def load_columns(path: Path) -> tuple[int, list[array.array]]:
    """Decode an ATO file into 14 per-column float32 arrays (array slicing)."""
    ions = check_ato_header(path)
    data = array.array("f")
    with path.open("rb") as handle:
        handle.seek(HEADER_BYTES)
        data.fromfile(handle, ions * RECORD_FLOATS)
    if sys.byteorder != "little":
        data.byteswap()
    return ions, [data[j::RECORD_FLOATS] for j in range(RECORD_FLOATS)]


def to_le_bytes(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values = array.array("f", values)
        values.byteswap()
    return values.tobytes()


def cmd_build(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    sources = read_sources(Path(args.sources))
    for row in sources:
        local = p["downloads"] / row["local_name"]
        if not local.is_file() or local.stat().st_size != int(row["size_bytes"]):
            die(f"missing or wrong-size local file {local}; run download.sh")
    ato_rows = [r for r in sources if r["kind"] == "ato"]

    for sid, _, _ in SERIES:
        out_dir = p["samples"] / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.bin"):
            stale.unlink()
    p["index"].mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)

    index_rows: list[dict] = []
    file_stats: list[dict] = []
    for row in ato_rows:
        src = p["downloads"] / row["local_name"]
        ions, columns = load_columns(src)
        for j in UNUSED_ZERO_COLUMNS:
            if any(v != 0.0 for v in columns[j]):
                die(f"{src.name}: 'Not used' column {j + 1} is not all zero")
        pulse = columns[PULSE_COLUMN]
        stats = {"name": row["name"], "oxide": row["oxide"], "ions": ions,
                 "pulse_min": min(pulse), "pulse_max": max(pulse)}
        for sid, col, label in SERIES:
            values = columns[col]
            if not all(math.isfinite(v) for v in values):
                die(f"{src.name}: non-finite {label} value")
            vmin, vmax = min(values), max(values)
            if vmin == vmax:
                die(f"{src.name}: constant {label} column")
            raw = to_le_bytes(values)
            rel = Path("samples") / DATASET_ID / sid / f"{row['oxide']}__{row['name']}.bin"
            (p["root"] / rel).write_bytes(raw)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": ions,
                "ato_column": col + 1,
                "ato_field": label,
                "oxide": row["oxide"],
                "reconstruction": row["name"],
                "specimen_id": row["specimen_id"],
                "laser_pe_pj": row["laser_pe_pj"],
                "detection_rate_pct": row["detection_rate_pct"],
                "temperature_k": row["temperature_k"],
                "source_sha256": row["sha256"],
                "min": vmin,
                "max": vmax,
                "distinct_values": len(set(values)),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            stats[label] = [vmin, vmax]
        file_stats.append(stats)
        print(f"built {row['oxide']} {row['name']} ions={ions} PE={row['laser_pe_pj']}pJ")

    index_path = p["index"] / "samples.jsonl"
    with index_path.open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(file_stats, indent=1) + "\n", encoding="utf-8")
    totals = {}
    for item in index_rows:
        count, size = totals.get(item["series_id"], (0, 0))
        totals[item["series_id"]] = (count + 1, size + item["sample_size_bytes"])
    for sid, (count, size) in totals.items():
        print(f"series {sid} samples={count} bytes={size}")
    print(f"index rows={len(index_rows)} primary_bytes={sum(s for _, s in totals.values())}")


# ---------------------------------------------------------------- verify

def cmd_verify(args: argparse.Namespace) -> None:
    """Re-derive each sample with struct.iter_unpack (independent of build)."""
    p = paths(args.repo_root, args.data_dir)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest["series"]}
    if set(declared) != {sid for sid, _, _ in SERIES}:
        die("manifest series ids differ from recipe series")

    ato_rows = [r for r in sources if r["kind"] == "ato"]
    if len(ato_rows) != PER_OXIDE * len(OXIDES):
        die(f"expected {PER_OXIDE * len(OXIDES)} ATO sources, got {len(ato_rows)}")
    for oxide in OXIDES:
        if sum(r["oxide"] == oxide for r in ato_rows) != PER_OXIDE:
            die(f"oxide {oxide} does not have {PER_OXIDE} ATO sources")

    # Source integrity.
    for row in sources:
        local = p["downloads"] / row["local_name"]
        digest = hashlib.sha256()
        with local.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 22), b""):
                digest.update(block)
        if digest.hexdigest() != row["sha256"]:
            die(f"source SHA-256 mismatch for {local.name}")

    index_path = p["index"] / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    keyed = {(r["series_id"], r["reconstruction"]): r for r in rows}
    if len(keyed) != len(rows) or len(rows) != len(SERIES) * len(ato_rows):
        die(f"index has {len(rows)} rows, expected {len(SERIES) * len(ato_rows)} unique rows")
    on_disk = {path.relative_to(p["root"]).as_posix() for path in p["samples"].rglob("*.bin")}
    if on_disk != {r["sample_path"] for r in rows}:
        die("sample files on disk differ from the index")

    seen_hashes: dict[str, str] = {}
    totals: dict[str, list[int]] = {sid: [0, 0] for sid, _, _ in SERIES}
    unpack = struct.Struct("<14f").iter_unpack
    for src_row in ato_rows:
        src = p["downloads"] / src_row["local_name"]
        size = src.stat().st_size
        with src.open("rb") as handle:
            zero, version = struct.unpack("<ii", handle.read(8))
            body = handle.read()
        if (zero, version) != (0, ATO_VERSION) or len(body) % RECORD_BYTES:
            die(f"{src.name}: bad header or record alignment")
        ions = len(body) // RECORD_BYTES
        if ions != (size - 8) // 56:
            die(f"{src.name}: ion count mismatch")
        outs = {sid: bytearray() for sid, _, _ in SERIES}
        packers = [(outs[sid], col) for sid, col, _ in SERIES]
        pack = struct.Struct("<f").pack
        for record in unpack(body):
            if record[4] or record[10] or record[11] or record[12] or record[13]:
                die(f"{src.name}: a 'Not used' column is non-zero")
            for buf, col in packers:
                value = record[col]
                if value != value or value in (math.inf, -math.inf):
                    die(f"{src.name}: non-finite value in column {col + 1}")
                buf += pack(value)
        del body
        for sid, col, label in SERIES:
            row = keyed.get((sid, src_row["name"]))
            if row is None:
                die(f"missing index row {sid} {src_row['name']}")
            expected = bytes(outs[sid])
            sample = (p["root"] / row["sample_path"]).read_bytes()
            if sample != expected:
                die(f"{row['sample_path']}: bytes differ from re-derived {label} column")
            if row["value_count"] != ions or row["sample_size_bytes"] != 4 * ions:
                die(f"{row['sample_path']}: index counts disagree")
            if row["numeric_kind"] != "float" or row["bit_width"] != 32 or row["endianness"] != "little" \
                    or row["element_size_bytes"] != 4 or row["float_format"] != "ieee754":
                die(f"{row['sample_path']}: index type fields wrong")
            if ions < 1000:
                die(f"{row['sample_path']}: fewer than 1000 values")
            vals = array.array("f")
            vals.frombytes(sample)
            if sys.byteorder != "little":
                vals.byteswap()
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                die(f"{row['sample_path']}: constant sample")
            if (vmin, vmax) != (row["min"], row["max"]):
                die(f"{row['sample_path']}: index min/max disagree")
            distinct = len(set(vals))
            if distinct != row["distinct_values"] or distinct < 2:
                die(f"{row['sample_path']}: distinct count disagrees or degenerate")
            if label in ("Px", "Py", "Pz", "Mass", "ToF", "Xdtc", "Ydtc") and distinct < 100:
                die(f"{row['sample_path']}: degenerate {label} sample ({distinct} distinct values)")
            if label == "Mass" and not (vmin >= 0.0 and vmax < 1000.0):
                die(f"{row['sample_path']}: mass-to-charge outside [0, 1000) Da")
            if label == "Vdc" and not (0.5 < vmin and vmax < 20.0):
                die(f"{row['sample_path']}: Vdc outside (0.5, 20) kV")
            if label in ("Xdtc", "Ydtc") and not (-5.0 < vmin and vmax < 5.0):
                die(f"{row['sample_path']}: detector coordinate outside +-5 cm")
            digest = hashlib.sha256(sample).hexdigest()
            if digest != row["sha256"]:
                die(f"{row['sample_path']}: sample SHA-256 mismatch")
            if digest in seen_hashes:
                die(f"{row['sample_path']}: duplicate of {seen_hashes[digest]}")
            seen_hashes[digest] = row["sample_path"]
            totals[sid][0] += 1
            totals[sid][1] += len(sample)
        print(f"verified {src_row['oxide']} {src_row['name']} ions={ions}")

    primary = 0
    for sid, (count, size) in totals.items():
        spec = declared[sid]
        if spec["sample_count"] != count or spec["total_size_bytes"] != size:
            die(f"manifest totals for {sid} ({spec['sample_count']}, {spec['total_size_bytes']}) "
                f"!= realized ({count}, {size})")
        primary += size
    if primary > 1_000_000_000:
        die(f"primary bytes {primary} exceed the 1 GB cap")
    print(f"verify ok samples={sum(c for c, _ in totals.values())} primary_bytes={primary}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("discover")
    d.add_argument("--rmm", required=True)
    d.add_argument("--csv-dir", required=True)
    d.add_argument("--out", required=True)
    c = sub.add_parser("check-ato")
    c.add_argument("path")
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
    args = parser.parse_args()
    {"discover": cmd_discover, "check-ato": cmd_check_ato, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    main()
