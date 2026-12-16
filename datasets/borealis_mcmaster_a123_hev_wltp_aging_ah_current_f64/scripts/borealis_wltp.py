#!/usr/bin/env python3
"""McMaster/PoliTo A123 LFP HEV WLTP aging data: Ah and Current float64 samples.

Pure standard library. The MAT v5 'meas' walker is imported (not copied) from
the accepted recipe datasets/kollmeyer_panasonic18650pf_drive_cycle_voltage_f64
(same PI, same Digatron cycler export, same struct layout).

Subcommands:
  selftest      synthetic zip + MAT round trip, malformed-input rejection
  discover      central-directory blobs -> selection.tsv (documents provenance)
  check-cd      validate downloaded central directories against pins + selection
  check-member  validate one downloaded member slice (local header, inflate, CRC32)
  preflight     validate evidence files and decode every downloaded member
  build         emit one little-endian float64 sample per WLTP test file per series
  verify        independently re-decode every member and compare with output
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics
import struct
import sys
import tempfile
import tomllib
import zipfile
import zlib

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "kollmeyer_panasonic18650pf_drive_cycle_voltage_f64" / "scripts"))
import kollmeyer_mat as km  # noqa: E402  (MAT v5 walker: read_meas, parse_matrix, double_column)

DATASET_ID = "borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64"
SERIES = {"Ah": "ah_counter_f64", "Current": "cell_current_f64"}
EXPECTED_FIELDS = ["Time", "TimeStamp", "Voltage", "Current", "Ah", "Wh", "Power", "Battery_Temp_degC"]

# Pinned Borealis (Dataverse) datafiles, dataset doi:10.5683/SP3/23MFNE version 1.1.
ZIPS = {
    "95k": {
        "file_id": 652693,
        "filename": "2-95k km case.zip",
        "size": 855_456_121,
        "md5": "a2703a445983e3579f34e0a7378e01e5",
        "cd_offset": 855_390_955,
        "cd_size": 65_144,
        "entries": 702,
        "cd_blob_size": 65_166,
        "cd_blob_sha256": "835b2859d72cb6561b465d77f8487beeae58cf9f088ea8642115ff8f48440a07",
        "profile": "95",
    },
    "206k": {
        "file_id": 652694,
        "filename": "3-206k km case.zip",
        "size": 1_235_991_595,
        "md5": "fbafcafcc44a5fa6ad97d6063b94b3fd",
        "cd_offset": 1_235_894_628,
        "cd_size": 96_945,
        "entries": 1016,
        "cd_blob_size": 96_967,
        "cd_blob_sha256": "7981c26d59c8920d2674d07f3c02e014c84a9e56d139947a2f76cac4de2b1439",
        "profile": "206",
    },
}
README = ("readme_652728.txt", 7_746, "3895be39f028e7d77c4833db4fa8a5c2")
DATASET_JSON = "dataverse_dataset.json"

# One WLTP drive-cycle test file: '<Cycle N>/<MM-DD-YY>_<HH.MM> <test#>_[Charges_]WLTP<95|206><letter>.mat'.
MEMBER_RE = re.compile(
    r"^(?P<case>95k|206k) km case/Cycle (?P<cycle>\d+)/"
    r"(?P<date>\d\d-\d\d-\d\d)_(?P<time>\d\d\.\d\d) (?P<test>\d+)_"
    r"(?P<desc>(?:Charges_)?WLTP(?P<profile>95|206)(?P<letter>[a-z]))\.mat$"
)
SELECTION_COLS = [
    "seq", "sample_id", "case", "cycle", "test_number", "descriptor", "test_start",
    "zip_file_id", "member_name", "local_header_offset", "range_bytes",
    "compressed_size", "uncompressed_size", "crc32",
]
# Filled from the realized output (None = not pinned yet; checked when set).
EXPECTED_SELECTED = {"95k": 141, "206k": 210}
# Members that match the WLTP pattern but whose cycler log has Time running
# backwards (rows re-emitted out of order). They stay in selection.tsv (full
# provenance; download.sh still fetches and CRC-checks them) but are not
# emitted; preflight re-confirms on every run that each one still fails the
# Time-order check. Light: 1-2 isolated rewinds where a 3-row block is
# re-logged verbatim. Heavy: thousands of rewinds from mid-file on, with
# re-interleaved and non-verbatim rows and 20-35% excess rows; no reliable
# original order can be reconstructed, so all six are dropped whole rather
# than repaired.
EXCLUDED = {
    "95k_cyc03000_1100_WLTP95c": "light: 1 Time rewind (3-row block re-logged at row 99039)",
    "206k_cyc03000_1099_WLTP206d": "light: 2 Time rewinds (3-row blocks re-logged at rows 43999, 44011)",
    "206k_cyc03300_1112_WLTP206e": "light: 1 Time rewind (3-row block re-logged at row 26737)",
    "206k_cyc09900_1239_Charges_WLTP206b": "heavy: 7525 Time rewinds from row 74940, 141693 rows vs ~109k nominal",
    "206k_cyc09900_1239_Charges_WLTP206c": "heavy: 5750 Time rewinds from row 17, 129341 rows vs ~109k nominal",
    "206k_cyc12600_1317_Charges_WLTP206e": "heavy: 8425 Time rewinds from row 65141, 145514 rows vs ~109k nominal",
}
TIME_ORDER_ERROR = "Time is not non-decreasing"
EXPECTED_TOTAL_VALUES = 38_129_987

# Acceptance thresholds shared by preflight, build and verify.
LIMITS = {"Ah": (-3.0, 3.0), "Current": (-60.0, 30.0)}
MIN_ROWS = 1_000
MIN_DISTINCT = 200
NOMINAL_DT, NOMINAL_TOL = 1.0, 0.05
MEDIAN_DT_RANGE = (0.95, 1.05)
MIN_NOMINAL_FRACTION = 0.95
MAX_BLANK_FRACTION = 0.01


class MemberError(ValueError):
    pass


# ------------------------------------------------------------------ zip layer

def parse_central_directory(blob: bytes, spec: dict) -> list[dict]:
    """Parse a 'central directory + EOCD' blob (no zip64) into entry dicts."""
    if len(blob) != spec["cd_blob_size"]:
        raise MemberError(f"central directory blob is {len(blob)} bytes, expected {spec['cd_blob_size']}")
    eocd = blob[-22:]
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or disk or cd_disk or n_disk != n_total or comment_len:
        raise MemberError("malformed or multi-disk EOCD record")
    if (n_total, cd_size, cd_offset) != (spec["entries"], spec["cd_size"], spec["cd_offset"]):
        raise MemberError(f"EOCD disagrees with pins: {(n_total, cd_size, cd_offset)}")
    if 0xFFFF in (n_total,) or 0xFFFFFFFF in (cd_size, cd_offset):
        raise MemberError("zip64 markers present")
    entries, pos = [], 0
    for _ in range(n_total):
        if blob[pos:pos + 4] != b"PK\x01\x02":
            raise MemberError(f"bad central directory signature at {pos}")
        (_, _, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen, _, _, _, lho) = struct.unpack_from(
            "<IHHHHHHIIIHHHHHII", blob, pos)
        name = blob[pos + 46:pos + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        entries.append({"name": name, "flags": flags, "method": method, "crc32": crc,
                        "compressed_size": csize, "uncompressed_size": usize, "local_header_offset": lho})
        pos += 46 + nlen + elen + clen
    if pos != cd_size:
        raise MemberError("central directory length mismatch")
    # Member byte range = [lho, next lho) ; the last member ends at the central directory.
    offsets = sorted({entry["local_header_offset"] for entry in entries} | {cd_offset})
    following = {offsets[i]: offsets[i + 1] for i in range(len(offsets) - 1)}
    for entry in entries:
        entry["range_bytes"] = following[entry["local_header_offset"]] - entry["local_header_offset"]
    return entries


def select_entries(entries: list[dict], case: str) -> list[dict]:
    spec = ZIPS[case]
    chosen = []
    for entry in entries:
        match = MEMBER_RE.match(entry["name"])
        if not match:
            continue
        if match["case"] != case or match["profile"] != spec["profile"]:
            raise MemberError(f"WLTP member in wrong archive or profile: {entry['name']}")
        if entry["method"] != 8 or entry["flags"] & 0x1:
            raise MemberError(f"unexpected compression method/flags for {entry['name']}")
        month, day, year = match["date"].split("-")
        hour, minute = match["time"].split(".")
        chosen.append({
            **entry,
            "case": case,
            "cycle": int(match["cycle"]),
            "test_number": int(match["test"]),
            "descriptor": match["desc"],
            "test_start": f"20{year}-{month}-{day}T{hour}:{minute}",
        })
    chosen.sort(key=lambda item: (item["test_start"], item["test_number"], item["descriptor"]))
    return chosen


def sample_id_for(item: dict) -> str:
    return f"{item['case']}_cyc{item['cycle']:05d}_{item['test_number']}_{item['descriptor']}"


def cmd_discover(args: argparse.Namespace) -> None:
    rows, seq = [], 0
    for case, spec in ZIPS.items():
        blob = (args.cd_dir / f"cd_{spec['file_id']}.bin").read_bytes()
        if hashlib.sha256(blob).hexdigest() != spec["cd_blob_sha256"]:
            raise SystemExit(f"{case}: central directory sha256 differs from pin")
        entries = parse_central_directory(blob, spec)
        for item in select_entries(entries, case):
            seq += 1
            rows.append({
                "seq": seq, "sample_id": sample_id_for(item), "case": case, "cycle": item["cycle"],
                "test_number": item["test_number"], "descriptor": item["descriptor"],
                "test_start": item["test_start"], "zip_file_id": spec["file_id"],
                "member_name": item["name"], "local_header_offset": item["local_header_offset"],
                "range_bytes": item["range_bytes"], "compressed_size": item["compressed_size"],
                "uncompressed_size": item["uncompressed_size"], "crc32": f"{item['crc32']:08x}",
            })
    if len({row["sample_id"] for row in rows}) != len(rows):
        raise SystemExit("duplicate sample ids")
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SELECTION_COLS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for case in ZIPS:
        sel = [row for row in rows if row["case"] == case]
        print(f"{case}: {len(sel)} members, range bytes {sum(r['range_bytes'] for r in sel)}, "
              f"uncompressed {sum(r['uncompressed_size'] for r in sel)}")
    print(f"total range bytes {sum(r['range_bytes'] for r in rows)}")


def load_selection(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SELECTION_COLS:
        raise SystemExit("selection.tsv schema changed")
    for position, row in enumerate(rows, 1):
        for key in ("seq", "cycle", "test_number", "zip_file_id", "local_header_offset", "range_bytes",
                    "compressed_size", "uncompressed_size"):
            row[key] = int(row[key])
        row["crc32"] = int(row["crc32"], 16)
        if row["seq"] != position:
            raise SystemExit("selection.tsv seq order broken")
        if not re.fullmatch(r"[A-Za-z0-9_]+", row["sample_id"]):
            raise SystemExit(f"bad sample_id {row['sample_id']!r}")
        match = MEMBER_RE.match(row["member_name"])
        if not match or match["case"] != row["case"] or ZIPS[row["case"]]["file_id"] != row["zip_file_id"]:
            raise SystemExit(f"selection row {position} inconsistent with member name")
    if len({row["sample_id"] for row in rows}) != len(rows):
        raise SystemExit("duplicate sample ids in selection.tsv")
    for case, count in EXPECTED_SELECTED.items():
        if sum(1 for row in rows if row["case"] == case) != count:
            raise SystemExit(f"selection.tsv {case} row count changed")
    missing = set(EXCLUDED) - {row["sample_id"] for row in rows}
    if missing:
        raise SystemExit(f"excluded sample ids not in selection.tsv: {sorted(missing)}")
    return rows


def kept(selection: list[dict]) -> list[dict]:
    return [row for row in selection if row["sample_id"] not in EXCLUDED]


def member_path(downloads: Path, row: dict) -> Path:
    return downloads / "members" / row["case"] / f"{row['seq']:03d}_{row['sample_id']}.zmember"


def cmd_check_cd(args: argparse.Namespace) -> None:
    selection = load_selection(args.selection)
    for case, spec in ZIPS.items():
        path = args.downloads / f"cd_{spec['file_id']}.bin"
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != spec["cd_blob_sha256"]:
            raise SystemExit(f"{path.name}: sha256 differs from pin")
        entries = parse_central_directory(blob, spec)
        chosen = select_entries(entries, case)
        pinned = [row for row in selection if row["case"] == case]
        got = [(sample_id_for(i), i["name"], i["local_header_offset"], i["range_bytes"], i["compressed_size"],
                i["uncompressed_size"], i["crc32"]) for i in chosen]
        want = [(r["sample_id"], r["member_name"], r["local_header_offset"], r["range_bytes"], r["compressed_size"],
                 r["uncompressed_size"], r["crc32"]) for r in pinned]
        if got != want:
            raise SystemExit(f"{case}: central directory WLTP members differ from selection.tsv")
        mats = sum(1 for e in entries if e["name"].endswith(".mat"))
        print(f"central directory ok {case}: {len(entries)} entries, {mats} .mat, {len(chosen)} WLTP drive-cycle members selected")


# --------------------------------------------------------------- member layer

def inflate_member(raw: bytes, row: dict) -> bytes:
    """Validate a [lho, next lho) slice and return the CRC-checked .mat bytes."""
    if len(raw) != row["range_bytes"]:
        raise MemberError(f"slice is {len(raw)} bytes, expected {row['range_bytes']}")
    if raw[:4] != b"PK\x03\x04":
        raise MemberError("missing local file header signature")
    _, _, flags, method, _, _, crc, csize, usize, nlen, elen = struct.unpack_from("<IHHHHHIIIHH", raw, 0)
    name = raw[30:30 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
    if name != row["member_name"]:
        raise MemberError(f"local header names {name!r}")
    if method != 8:
        raise MemberError(f"compression method {method} is not deflate")
    if not flags & 0x8 and (crc, csize, usize) != (row["crc32"], row["compressed_size"], row["uncompressed_size"]):
        raise MemberError("local header sizes/CRC disagree with central directory")
    start = 30 + nlen + elen
    end = start + row["compressed_size"]
    trailing = len(raw) - end
    if trailing not in ((12, 16) if flags & 0x8 else (0,)):
        raise MemberError(f"{trailing} unexpected bytes after compressed data")
    decoder = zlib.decompressobj(-15)
    try:
        data = decoder.decompress(raw[start:end]) + decoder.flush()
    except zlib.error as error:
        raise MemberError(f"raw deflate error: {error}") from error
    if not decoder.eof or decoder.unused_data:
        raise MemberError("deflate stream incomplete or followed by extra bytes")
    if len(data) != row["uncompressed_size"] or zlib.crc32(data) != row["crc32"]:
        raise MemberError("inflated size or CRC32 mismatch")
    return data


def read_meas_bytes(mat: bytes) -> dict:
    with tempfile.NamedTemporaryFile(prefix="borealis_wltp_", suffix=".mat") as handle:
        handle.write(mat)
        handle.flush()
        return km.read_meas(Path(handle.name))


def series_stats(blob: bytes, field: str) -> dict:
    count = len(blob) // 8
    values = struct.unpack("<%dd" % count, blob)
    if not all(math.isfinite(value) for value in values):
        raise MemberError(f"{field}: non-finite values after dropping blank rows")
    lo, hi = min(values), max(values)
    if lo < LIMITS[field][0] or hi > LIMITS[field][1]:
        raise MemberError(f"{field}: values {lo}..{hi} outside {LIMITS[field]}")
    distinct = len(set(blob[i:i + 8] for i in range(0, len(blob), 8)))
    if distinct < MIN_DISTINCT or lo == hi:
        raise MemberError(f"{field}: only {distinct} distinct values")
    return {
        "min": lo,
        "max": hi,
        "distinct_values": distinct,
        "four_decimal_exact_values": sum(1 for value in values if float("%.4f" % value) == value),
        "negative_values": sum(1 for value in values if value < 0),
        "first_value": values[0],
    }


def analyze(mat: bytes) -> tuple[dict, dict, dict]:
    """Return ({field: bytes}, {field: stats}, common) for one WLTP .mat file."""
    try:
        meas = read_meas_bytes(mat)
    except km.MatError as error:
        raise MemberError(str(error)) from error
    if meas["field_names"] != EXPECTED_FIELDS:
        raise MemberError(f"unexpected meas fields {meas['field_names']}")
    try:
        time_bytes, count = km.double_column(meas, "Time")
        blobs = {field: km.double_column(meas, field) for field in SERIES}
        for name in EXPECTED_FIELDS:
            if name != "TimeStamp" and km.field_rows(meas, name) != count:
                raise MemberError(f"field {name} row count differs from Time")
        if km.parse_matrix(meas["fields"]["TimeStamp"])["class"] != km.MX_CELL:
            raise MemberError("TimeStamp is not a cell array")
    except km.MatError as error:
        raise MemberError(str(error)) from error
    for field, (blob, n) in blobs.items():
        if n != count:
            raise MemberError(f"{field} rows {n} != Time rows {count}")
    if count < MIN_ROWS:
        raise MemberError(f"only {count} rows")
    times = struct.unpack("<%dd" % count, time_bytes)
    if not all(math.isfinite(value) for value in times):
        raise MemberError("Time contains non-finite values")
    steps = [times[i + 1] - times[i] for i in range(count - 1)]
    if min(steps) < 0:
        raise MemberError(TIME_ORDER_ERROR)
    median_dt = statistics.median(steps)
    nominal = sum(1 for step in steps if abs(step - NOMINAL_DT) <= NOMINAL_TOL)
    if not MEDIAN_DT_RANGE[0] <= median_dt <= MEDIAN_DT_RANGE[1]:
        raise MemberError(f"median Time step {median_dt:.6f} s is not ~1 s")
    if nominal / len(steps) < MIN_NOMINAL_FRACTION:
        raise MemberError(f"only {nominal / len(steps):.4f} of Time steps are ~1 s")
    # Cycler blank/event rows: Time is logged but every measurement is NaN. They
    # are dropped from both series together; any other non-finite value is fatal.
    unpacked = {field: struct.unpack("<%dd" % count, blob) for field, (blob, _) in blobs.items()}
    nan_rows = {field: {i for i, value in enumerate(values) if math.isnan(value)} for field, values in unpacked.items()}
    if nan_rows["Ah"] != nan_rows["Current"]:
        raise MemberError("NaN rows of Ah and Current do not coincide")
    dropped = nan_rows["Ah"]
    if len(dropped) > MAX_BLANK_FRACTION * count:
        raise MemberError(f"{len(dropped)} blank rows exceed {MAX_BLANK_FRACTION:.0%} of {count}")
    out = {}
    for field, (blob, _) in blobs.items():
        out[field] = blob if not dropped else b"".join(blob[8 * i:8 * i + 8] for i in range(count) if i not in dropped)
    stats = {field: series_stats(blob, field) for field, blob in out.items()}
    common = {
        "value_count": count - len(dropped),
        "source_rows": count,
        "dropped_blank_rows": len(dropped),
        "duration_s": round(times[-1] - times[0], 3),
        "median_dt_s": round(median_dt, 6),
        "off_nominal_step_count": len(steps) - nominal,
        "long_steps_over_10s": sum(1 for step in steps if step > 10.0),
    }
    return out, stats, common


def cmd_check_member(args: argparse.Namespace) -> None:
    rows = [row for row in load_selection(args.selection) if row["seq"] == args.seq]
    if len(rows) != 1:
        raise SystemExit(f"no selection row seq={args.seq}")
    try:
        inflate_member(args.path.read_bytes(), rows[0])
    except MemberError as error:
        print(f"member invalid: {args.path.name}: {error}", file=sys.stderr)
        raise SystemExit(2)


# ---------------------------------------------------------------- preflight

def check_evidence(downloads: Path) -> None:
    name, size, md5 = README
    path = downloads / name
    data = path.read_bytes() if path.is_file() else b""
    if len(data) != size or hashlib.md5(data).hexdigest() != md5:
        raise SystemExit("README identity mismatch")
    text = data.decode("utf-8-sig")
    for needle in ("Licenses/restrictions: CC BY 4.0", "Ah (measured amp-hours, with Ah counter typically reset after each charge, test, or drive cycle)",
                   "Current (measure current in amps)", "saved with a 1 second time step", "Perform 20 WLTP cycles"):
        if needle not in text:
            raise SystemExit(f"README lacks expected text {needle!r}")
    doc = json.loads((downloads / DATASET_JSON).read_text(encoding="utf-8"))
    version = doc["data"]["latestVersion"]
    if version.get("license", {}).get("name") != "CC BY-SA 4.0":
        raise SystemExit(f"Dataverse license field changed: {version.get('license')}")
    if doc["data"].get("persistentUrl") != "https://doi.org/10.5683/SP3/23MFNE":
        raise SystemExit("unexpected persistent URL")
    files = {f["dataFile"]["id"]: f["dataFile"] for f in version["files"]}
    for spec in ZIPS.values():
        entry = files.get(spec["file_id"])
        if not entry or entry["filesize"] != spec["size"] or entry.get("md5") != spec["md5"] or entry["filename"] != spec["filename"]:
            raise SystemExit(f"Dataverse file record changed for {spec['file_id']}")
    readme_entry = files.get(652728)
    if not readme_entry or readme_entry.get("md5") != md5:
        raise SystemExit("Dataverse README record changed")
    print(f"evidence ok: Dataverse license {version['license']['name']!r}, version {version.get('versionNumber')}.{version.get('versionMinorNumber')}; README states CC BY 4.0")


def cmd_preflight(args: argparse.Namespace) -> None:
    selection = load_selection(args.selection)
    check_evidence(args.downloads)
    total = 0
    for row in selection:
        path = member_path(args.downloads, row)
        if row["sample_id"] in EXCLUDED:
            try:
                analyze(inflate_member(path.read_bytes(), row))
            except MemberError as error:
                if str(error) != TIME_ORDER_ERROR:
                    raise SystemExit(f"{path.name}: excluded member fails for another reason: {error}") from error
                print(f"preflight excluded {row['sample_id']}: {EXCLUDED[row['sample_id']]}")
                continue
            raise SystemExit(f"{path.name}: excluded member now decodes cleanly; exclusion pin is stale")
        try:
            blobs, stats, common = analyze(inflate_member(path.read_bytes(), row))
        except (OSError, MemberError) as error:
            raise SystemExit(f"{path.name}: {error}") from error
        total += common["value_count"]
        print(f"preflight ok {row['sample_id']} n={common['value_count']} "
              f"Ah={stats['Ah']['min']}..{stats['Ah']['max']} I={stats['Current']['min']}..{stats['Current']['max']} "
              f"median_dt={common['median_dt_s']}")
    print(f"preflight ok: {len(kept(selection))} members kept ({len(EXCLUDED)} excluded), {total} rows per series")


# -------------------------------------------------------------- build/verify

def index_row(row: dict, field: str, stats: dict, common: dict, sample_rel: str, digest: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES[field],
        "sample_path": sample_rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": common["value_count"] * 8,
        "value_count": common["value_count"],
        "source_rows": common["source_rows"],
        "dropped_blank_rows": common["dropped_blank_rows"],
        "sha256": digest,
        "seq": row["seq"],
        "sample_id": row["sample_id"],
        "aging_case": row["case"],
        "wltp_cycle_folder": row["cycle"],
        "test_number": row["test_number"],
        "descriptor": row["descriptor"],
        "test_start_local": row["test_start"],
        "source_member": row["member_name"],
        "source_zip_file_id": row["zip_file_id"],
        "source_crc32": f"{row['crc32']:08x}",
        "source_field": f"meas.{field}",
        "min": stats["min"],
        "max": stats["max"],
        "distinct_values": stats["distinct_values"],
        "four_decimal_exact_values": stats["four_decimal_exact_values"],
        "negative_values": stats["negative_values"],
        "duration_s": common["duration_s"],
        "median_dt_s": common["median_dt_s"],
        "off_nominal_step_count": common["off_nominal_step_count"],
        "long_steps_over_10s": common["long_steps_over_10s"],
    }


def summarize(rows: list[dict]) -> dict:
    out = {"dataset_id": DATASET_ID, "series": {}}
    for field, series_id in SERIES.items():
        srows = [row for row in rows if row["series_id"] == series_id]
        counts = sorted(row["value_count"] for row in srows)
        per_case = {}
        for case in ZIPS:
            crow = [row for row in srows if row["aging_case"] == case]
            per_case[case] = {
                "samples": len(crow),
                "values": sum(row["value_count"] for row in crow),
                "min": min(row["min"] for row in crow),
                "max": max(row["max"] for row in crow),
                "median_file_min": statistics.median(row["min"] for row in crow),
                "median_file_max": statistics.median(row["max"] for row in crow),
                "median_distinct": statistics.median(row["distinct_values"] for row in crow),
            }
        out["series"][series_id] = {
            "source_field": f"meas.{field}",
            "sample_count": len(srows),
            "total_values": sum(counts),
            "total_bytes": sum(row["sample_size_bytes"] for row in srows),
            "median_values": statistics.median(counts),
            "min_values": counts[0],
            "max_values": counts[-1],
            "global_min": min(row["min"] for row in srows),
            "global_max": max(row["max"] for row in srows),
            "four_decimal_exact_values": sum(row["four_decimal_exact_values"] for row in srows),
            "negative_values": sum(row["negative_values"] for row in srows),
            "per_case": per_case,
        }
    out["files_with_long_steps"] = sum(1 for row in rows if row["series_id"] == SERIES["Ah"] and row["long_steps_over_10s"])
    out["off_nominal_steps"] = sum(row["off_nominal_step_count"] for row in rows if row["series_id"] == SERIES["Ah"])
    out["dropped_blank_rows"] = sum(row["dropped_blank_rows"] for row in rows if row["series_id"] == SERIES["Ah"])
    out["files_with_blank_rows"] = sum(1 for row in rows if row["series_id"] == SERIES["Ah"] and row["dropped_blank_rows"])
    return out


def sample_file(samples_dir: Path, field: str, row: dict) -> Path:
    return samples_dir / SERIES[field] / f"{row['seq']:03d}_{row['sample_id']}.bin"


def check_totals(summary: dict) -> None:
    totals = {s["total_values"] for s in summary["series"].values()}
    if len(totals) != 1:
        raise SystemExit("Ah and Current value totals differ")
    if EXPECTED_TOTAL_VALUES is not None and totals != {EXPECTED_TOTAL_VALUES}:
        raise SystemExit(f"realized value total {totals} != pinned {EXPECTED_TOTAL_VALUES}")
    for sid, s in summary["series"].items():
        if s["median_values"] < 1_000 or s["total_values"] < 10_000:
            raise SystemExit(f"{sid}: primary floor not met")
        if s["total_bytes"] > 1_000_000_000:
            raise SystemExit(f"{sid}: exceeds primary byte cap")


def cmd_build(args: argparse.Namespace) -> None:
    selection = kept(load_selection(args.selection))
    if args.samples_dir.exists():
        for stale in sorted(args.samples_dir.rglob("*"), reverse=True):
            stale.unlink() if stale.is_file() else stale.rmdir()
    for series_id in SERIES.values():
        (args.samples_dir / series_id).mkdir(parents=True, exist_ok=True)
    rows = []
    for row in selection:
        path = member_path(args.downloads, row)
        try:
            blobs, stats, common = analyze(inflate_member(path.read_bytes(), row))
        except (OSError, MemberError) as error:
            raise SystemExit(f"{path.name}: {error}") from error
        for field, blob in blobs.items():
            target = sample_file(args.samples_dir, field, row)
            target.write_bytes(blob)
            rows.append(index_row(row, field, stats[field], common, target.relative_to(args.data_root).as_posix(),
                                  hashlib.sha256(blob).hexdigest()))
        print(f"wrote {row['seq']:03d}_{row['sample_id']} n={common['value_count']} "
              f"Ah={stats['Ah']['min']}..{stats['Ah']['max']} I={stats['Current']['min']}..{stats['Current']['max']}")
    for series_id in SERIES.values():
        digests = [row["sha256"] for row in rows if row["series_id"] == series_id]
        if len(set(digests)) != len(digests):
            raise SystemExit(f"{series_id}: duplicate samples")
    rows.sort(key=lambda r: (list(SERIES.values()).index(r["series_id"]), r["seq"]))
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = summarize(rows)
    check_totals(summary)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    selection = kept(load_selection(args.selection))
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    primaries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(primaries) != set(SERIES.values()):
        raise SystemExit(f"manifest primary series {sorted(primaries)} != {sorted(SERIES.values())}")
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 2 * len(selection):
        raise SystemExit(f"index has {len(rows)} rows, expected {2 * len(selection)}")
    by_key = {(row["series_id"], row["seq"]): row for row in rows}
    expected_files = {sample_file(args.samples_dir, f, r).relative_to(args.samples_dir).as_posix()
                      for r in selection for f in SERIES}
    actual_files = {p.relative_to(args.samples_dir).as_posix() for p in args.samples_dir.rglob("*") if p.is_file()}
    if actual_files != expected_files:
        raise SystemExit(f"sample directory mismatch: extra={sorted(actual_files - expected_files)[:3]} "
                         f"missing={sorted(expected_files - actual_files)[:3]}")
    rederived = []
    for row in selection:
        path = member_path(args.downloads, row)
        try:
            blobs, stats, common = analyze(inflate_member(path.read_bytes(), row))
        except (OSError, MemberError) as error:
            raise SystemExit(f"{path.name}: {error}") from error
        for field, blob in blobs.items():
            sample = sample_file(args.samples_dir, field, row)
            data = sample.read_bytes()
            if data != blob:
                raise SystemExit(f"{sample.name} ({field}): bytes differ from re-decoded source")
            values = struct.unpack("<%dd" % (len(data) // 8), data)
            stored_min, stored_max = min(values), max(values)
            expected = index_row(row, field, stats[field], common, sample.relative_to(args.data_root).as_posix(),
                                 hashlib.sha256(data).hexdigest())
            got = by_key.get((SERIES[field], row["seq"]))
            if got != expected:
                diff = sorted(k for k in set(expected) | set(got or {}) if (got or {}).get(k) != expected.get(k))
                raise SystemExit(f"{sample.name} ({field}): index row disagrees on {diff}")
            if stored_min != got["min"] or stored_max != got["max"] or stored_min == stored_max:
                raise SystemExit(f"{sample.name} ({field}): stored min/max mismatch or constant")
            rederived.append(expected)
    for series_id in SERIES.values():
        digests = [row["sha256"] for row in rederived if row["series_id"] == series_id]
        if len(set(digests)) != len(digests):
            raise SystemExit(f"{series_id}: duplicate samples")
    rederived.sort(key=lambda r: (list(SERIES.values()).index(r["series_id"]), r["seq"]))
    summary = summarize(rederived)
    stored = json.loads(args.stats.read_text(encoding="utf-8"))
    if stored != json.loads(json.dumps(summary, sort_keys=True)):
        raise SystemExit("ingest_stats.json disagrees with re-derived summary")
    check_totals(summary)
    for series_id, s in summary["series"].items():
        m = primaries[series_id]
        if m["sample_count"] != s["sample_count"] or m["total_size_bytes"] != s["total_bytes"]:
            raise SystemExit(f"{series_id}: manifest sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} "
                             f"!= realized {s['sample_count']}/{s['total_bytes']}")
    print(json.dumps(summary, sort_keys=True))
    print("verify ok: " + "; ".join(f"{sid} {s['sample_count']} samples, {s['total_values']} values, {s['total_bytes']} bytes"
                                    for sid, s in summary["series"].items()))


# ----------------------------------------------------------------- selftest

def _synthetic_mat(n: int, *, ah_uint8: bool = False, dt: float = 1.0, fields=None, current_const=False,
                   blank_rows=(), lone_nan=False, rewind=False) -> tuple[bytes, list, list]:
    times = [dt * i for i in range(n)]
    times[n // 2:] = [t + 3600.0 for t in times[n // 2:]]  # one long gap (SOC re-adjust charge)
    if rewind:  # a re-logged 3-row block, as in the EXCLUDED members
        times[103:106] = times[100:103]
    current = [0.0 if current_const else round(((i * 37) % 600) / 10.0 - 40.0, 4) for i in range(n)]
    ah = [round(((i * 13) % 5000) / 10000.0 - 0.13, 4) for i in range(n)]
    for i in blank_rows:
        current[i] = float("nan")
        ah[i] = float("nan")
    if lone_nan:
        ah[7] = float("nan")
    stamps = b"".join(km._char(f"10/25/2019 10:{i % 60:02d}:00 AM") for i in range(n))
    columns = {
        "Time": km._double(times),
        "TimeStamp": km._matrix(km.MX_CELL, (n, 1), "", stamps),
        "Voltage": km._double([3.3] * n),
        "Current": km._double(current),
        "Ah": km._uint8_as_double([i % 200 for i in range(n)]) if ah_uint8 else km._double(ah),
        "Wh": km._uint8_as_double([i % 250 for i in range(n)]),
        "Power": km._double([c * 3.3 for c in current]),
        "Battery_Temp_degC": km._double([25.0] * n),
    }
    order = fields or EXPECTED_FIELDS
    meas = km._struct("meas", [(name, columns[name]) for name in order])
    return km._mat_file([km._compressed(meas)]), ah, current


def _synthetic_zip(members: dict[str, bytes]) -> tuple[bytes, list[dict]]:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("95k km case/Cycle 0/", b"")
        for name, data in members.items():
            archive.writestr(name, data)
        archive.writestr("95k km case/Cycle 0/959_WLTP95b.csv", b"Time,Voltage\n0,3.3\n")
    blob = buffer.getvalue()
    eocd = blob[-22:]
    count, cd_size, cd_offset = struct.unpack_from("<HII", eocd, 10)
    spec = {"cd_blob_size": len(blob) - cd_offset, "entries": count, "cd_size": cd_size, "cd_offset": cd_offset,
            "profile": "95"}
    return blob, parse_central_directory(blob[cd_offset:], spec), spec


def cmd_selftest(_: argparse.Namespace) -> None:
    good, ah, current = _synthetic_mat(3_000, blank_rows=(10, 11, 2_500))
    names = {
        "95k km case/Cycle 0/10-25-19_10.56 959_WLTP95b.mat": good,
        "95k km case/Cycle 2700/01-14-20_14.59 1095_Charges_WLTP95a.mat": _synthetic_mat(2_000)[0],
        "95k km case/Cycle 0/10-24-19_16.42 959_WLTP95a_HPPC.mat": good,  # must not be selected
        "95k km case/Cycle 0/10-24-19_12.37 959_Charges.mat": good,       # must not be selected
        "95k km case/Cycle 0/10-17-19_22.42 951_WLTP_90a.mat": good,     # must not be selected
    }
    blob, entries, spec = _synthetic_zip(names)
    saved = ZIPS["95k"]
    ZIPS["95k"] = {**saved, **spec}
    try:
        chosen = select_entries(entries, "95k")
    finally:
        ZIPS["95k"] = saved
    assert [c["descriptor"] for c in chosen] == ["WLTP95b", "Charges_WLTP95a"], chosen
    assert sample_id_for(chosen[0]) == "95k_cyc00000_959_WLTP95b"
    row = {"member_name": chosen[0]["name"], "range_bytes": chosen[0]["range_bytes"], "crc32": chosen[0]["crc32"],
           "compressed_size": chosen[0]["compressed_size"], "uncompressed_size": chosen[0]["uncompressed_size"]}
    lho = chosen[0]["local_header_offset"]
    raw = blob[lho:lho + row["range_bytes"]]
    mat = inflate_member(raw, row)
    assert mat == good
    blobs, stats, common = analyze(mat)
    keep = [i for i in range(3_000) if i not in (10, 11, 2_500)]
    assert blobs["Ah"] == struct.pack("<%dd" % len(keep), *[ah[i] for i in keep]), "Ah bytes differ"
    assert blobs["Current"] == struct.pack("<%dd" % len(keep), *[current[i] for i in keep]), "Current bytes differ"
    assert common["value_count"] == 2_997 and common["dropped_blank_rows"] == 3, common
    assert common["source_rows"] == 3_000 and common["long_steps_over_10s"] == 1, common
    assert stats["Current"]["four_decimal_exact_values"] == 2_997 and stats["Ah"]["first_value"] == -0.13
    # Corrupted slices must be rejected.
    for label, bad in {
        "truncated": raw[:-1],
        "flipped": raw[:200] + bytes([raw[200] ^ 0xFF]) + raw[201:],
        "extra": raw + b"\0" * 4,
    }.items():
        try:
            inflate_member(bad, row if label != "extra" else {**row, "range_bytes": len(bad)})
        except MemberError:
            continue
        raise AssertionError(f"selftest: {label} slice accepted")
    # Semantically invalid MAT payloads must be rejected.
    for label, kwargs in {
        "ah_uint8": dict(ah_uint8=True),
        "slow_cadence": dict(dt=10.0),
        "constant_current": dict(current_const=True),
        "field_order": dict(fields=list(reversed(EXPECTED_FIELDS))),
        "lone_nan": dict(lone_nan=True),
        "too_many_blank_rows": dict(blank_rows=tuple(range(100, 140))),
    }.items():
        try:
            analyze(_synthetic_mat(3_000, **kwargs)[0])
        except MemberError:
            continue
        raise AssertionError(f"selftest: {label} MAT accepted")
    try:
        analyze(_synthetic_mat(3_000, rewind=True)[0])
    except MemberError as error:
        assert str(error) == TIME_ORDER_ERROR, error
    else:
        raise AssertionError("selftest: Time rewind accepted")
    print("selftest ok: synthetic zip central directory parsed, WLTP member selection excludes HPPC/charge/WLTP_90 files, "
          "range slice inflated with CRC32 check, Ah/Current decoded byte-exactly via kollmeyer_mat; "
          "coherent NaN blank rows dropped from both series; truncated/bit-flipped/padded slices and uint8-stored/slow-cadence/constant/reordered/lone-NaN/excess-blank/Time-rewind MAT inputs rejected")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    discover = sub.add_parser("discover")
    discover.add_argument("--cd-dir", type=Path, required=True)
    discover.add_argument("--output", type=Path, required=True)
    for name in ("check-cd", "check-member", "preflight", "build", "verify"):
        command = sub.add_parser(name)
        command.add_argument("--selection", type=Path, required=True)
        if name == "check-member":
            command.add_argument("--seq", type=int, required=True)
            command.add_argument("--path", type=Path, required=True)
            continue
        command.add_argument("--downloads", type=Path, required=True)
        if name in ("build", "verify"):
            command.add_argument("--samples-dir", type=Path, required=True)
            command.add_argument("--index", type=Path, required=True)
            command.add_argument("--stats", type=Path, required=True)
            command.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            command.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    {
        "selftest": cmd_selftest, "discover": cmd_discover, "check-cd": cmd_check_cd, "check-member": cmd_check_member,
        "preflight": cmd_preflight, "build": cmd_build, "verify": cmd_verify,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
