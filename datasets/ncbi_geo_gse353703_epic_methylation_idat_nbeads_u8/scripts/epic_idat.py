#!/usr/bin/env python3
"""Illumina IDAT v3 decoding, download validation and build for
ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8 (GEO GSE353703, platform
GPL33022 Infinium MethylationEPIC v2.0).

Pure standard library; no network I/O (download.sh fetches with curl).

Subcommands
  check-license   README.ftp still carries the NCBI public-data sentence
  check-filelist  every pinned (name, size) appears unchanged in filelist.txt
  check-matrix    GPL33022 series matrix: GSE353703, Homo sapiens, exactly the
                  pinned GSM set on GPL33022, and each GSM lists the pinned names
  check-idats     structural validation of every downloaded IDAT, plus the
                  Red-vs-Grn NBeads identity check on the red_check array
  build           emit one uint8 NBeads sample per primary (Grn) IDAT + index
  selftest        parser self-test on synthetic IDAT inputs

IDAT v3 layout (little-endian): b"IDAT", int64 version (=3), int32 nFields,
then nFields x (uint16 field code, int64 byte offset). Field 1000 holds int32
N (bead types read); field 102 holds N int32 IlluminaIDs (ascending), 103 N
uint16 SD, 104 N uint16 Mean, 107 N uint8 NBeads, 200 the int32-counted
MidBlock (N int32 IlluminaIDs again); 402/403/404 are .NET
7-bit-length-prefixed strings (chip barcode, chip type, array position).
"""
from __future__ import annotations

import argparse
import collections
import csv
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8"
SERIES_ID = "epic_v2_grn_bead_type_nbeads_u8"
SERIES_ACCESSION = "GSE353703"
PLATFORM = "GPL33022"
ORGANISM = "Homo sapiens"
EXPECTED_N = 1_105_209
EXPECTED_PRIMARY = 86
EXPECTED_CHIP_TYPE = "BeadChip 8x5"
# sha256 of the field-102 IlluminaID vector (4N bytes) of GSM10181070 Grn,
# measured in the 2026-12-21 author probe; every file must match it.
EXPECTED_ID_ORDER_SHA256 = "d21adc6ec0f97b78db5d5b4908d3c12efed0bba68ada3371ce7f0a64127ecc38"
LICENSE_SENTENCE = (
    "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING "
    "AMONG SCIENTIFIC COMMUNITIES"
)

MAGIC = b"IDAT"
CODE_NSNPS = 1000
CODE_ILLUMINA_ID = 102
CODE_SD = 103
CODE_MEAN = 104
CODE_NBEADS = 107
CODE_MIDBLOCK = 200
CODE_BARCODE = 402
CODE_CHIP_TYPE = 403
CODE_POSITION = 404
REQUIRED_CODES = (
    CODE_NSNPS,
    CODE_ILLUMINA_ID,
    CODE_SD,
    CODE_MEAN,
    CODE_NBEADS,
    CODE_MIDBLOCK,
    CODE_BARCODE,
    CODE_CHIP_TYPE,
    CODE_POSITION,
)
NAME_RE = re.compile(r"^(GSM\d+)_(\d{12})_(R\d\dC\d\d)_(Grn|Red)\.idat\.gz$")

# Degenerate-array policy, fixed before the bulk data was seen
# (verify_nbeads.py re-declares the same thresholds).
MIN_DISTINCT = 25          # distinct NBeads values per array
MAX_ZERO_FRACTION = 0.02   # bead types with NBeads == 0 (absent/failed)
MIN_MEDIAN = 5
MAX_MEDIAN = 40
MIN_P99 = 15
MAX_MODE_FRACTION = 0.50   # no single value may hold half the array


class IdatError(ValueError):
    pass


# --------------------------------------------------------------------------
# pins and metadata


def load_pins(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="ascii"), delimiter="\t"))
    pins: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        match = NAME_RE.match(row["file_name"])
        if not match:
            raise SystemExit(f"pinned name does not match the IDAT pattern: {row['file_name']!r}")
        gsm, barcode, position, channel = match.groups()
        if (gsm, barcode, position, channel) != (row["gsm"], row["chip_barcode"], row["array_position"], row["channel"]):
            raise SystemExit(f"pinned columns disagree with file name: {row}")
        role = row["role"]
        if (role, channel) not in {("primary", "Grn"), ("red_check", "Red")}:
            raise SystemExit(f"bad role/channel {role}/{channel} for {row['file_name']}")
        if row["file_name"] in seen:
            raise SystemExit(f"duplicate pinned file {row['file_name']}")
        seen.add(row["file_name"])
        digest = (row.get("sha256") or "").strip().lower()
        if digest == "-":  # not yet pinned
            digest = ""
        if digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SystemExit(f"malformed pinned sha256 for {row['file_name']}")
        pins.append(
            {
                "gsm": gsm,
                "file_name": row["file_name"],
                "size_bytes": int(row["size_bytes"]),
                "chip_barcode": barcode,
                "array_position": position,
                "channel": channel,
                "role": role,
                "sha256": digest,
            }
        )
    primary = [p for p in pins if p["role"] == "primary"]
    red = [p for p in pins if p["role"] == "red_check"]
    if len(primary) != EXPECTED_PRIMARY or len({p["gsm"] for p in primary}) != EXPECTED_PRIMARY:
        raise SystemExit(f"expected {EXPECTED_PRIMARY} primary Grn pins on distinct GSMs, found {len(primary)}")
    if len(red) != 1 or red[0]["gsm"] not in {p["gsm"] for p in primary}:
        raise SystemExit("expected exactly one red_check pin on a primary GSM")
    return pins


def red_partner(pins: list[dict]) -> tuple[dict, dict]:
    red = next(p for p in pins if p["role"] == "red_check")
    grn = next(p for p in pins if p["role"] == "primary" and p["gsm"] == red["gsm"])
    return grn, red


def parse_series_matrix(path: Path) -> dict:
    series: dict[str, list[str]] = collections.defaultdict(list)
    sample_rows: dict[str, list[list[str]]] = collections.defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if line.startswith("!Series_"):
                parts = next(csv.reader([line], delimiter="\t"))
                series[parts[0]].extend(parts[1:])
            elif line.startswith("!Sample_"):
                parts = next(csv.reader([line], delimiter="\t"))
                sample_rows[parts[0]].append(parts[1:])
    accessions = sample_rows.get("!Sample_geo_accession", [[]])[0]
    if not accessions:
        raise SystemExit("series matrix has no !Sample_geo_accession row")

    def single(key: str) -> list[str]:
        rows = sample_rows.get(key, [])
        if len(rows) != 1 or len(rows[0]) != len(accessions):
            raise SystemExit(f"series matrix row {key} missing or ragged")
        return rows[0]

    samples: dict[str, dict] = {}
    organisms = single("!Sample_organism_ch1")
    platforms = single("!Sample_platform_id")
    titles = single("!Sample_title")
    for i, gsm in enumerate(accessions):
        samples[gsm] = {
            "organism": organisms[i],
            "platform": platforms[i],
            "title": titles[i],
            "characteristics": {},
            "supplementary": [],
        }
    for row in sample_rows.get("!Sample_characteristics_ch1", []):
        for gsm, value in zip(accessions, row):
            if ": " in value:
                key, val = value.split(": ", 1)
                samples[gsm]["characteristics"][key.strip()] = val.strip()
    for row in sample_rows.get("!Sample_supplementary_file", []):
        for gsm, value in zip(accessions, row):
            if value and value != "NONE":
                samples[gsm]["supplementary"].append(value.rsplit("/", 1)[-1])
    return {"series": dict(series), "samples": samples}


def matrix_annotations(matrix: dict, pins: list[dict]) -> dict[str, dict]:
    series = matrix["series"]
    if series.get("!Series_geo_accession") != [SERIES_ACCESSION]:
        raise SystemExit(f"series matrix is not {SERIES_ACCESSION}: {series.get('!Series_geo_accession')}")
    if PLATFORM not in series.get("!Series_platform_id", []):
        raise SystemExit(f"series matrix does not list platform {PLATFORM}")
    on_platform = {gsm for gsm, s in matrix["samples"].items() if s["platform"] == PLATFORM}
    primary = {p["gsm"]: p for p in pins if p["role"] == "primary"}
    if on_platform != set(primary):
        raise SystemExit(
            f"GPL33022 GSM set differs from the pins: extra={sorted(on_platform - set(primary))[:5]} "
            f"missing={sorted(set(primary) - on_platform)[:5]}"
        )
    out: dict[str, dict] = {}
    for gsm, pin in primary.items():
        sample = matrix["samples"][gsm]
        if sample["organism"] != ORGANISM:
            raise SystemExit(f"{gsm}: organism {sample['organism']!r} != {ORGANISM!r}")
        idats = {name for name in sample["supplementary"] if name.endswith(".idat.gz")}
        grn = {name for name in idats if name.endswith("_Grn.idat.gz")}
        if grn != {pin["file_name"]} or len(idats) != 2:
            raise SystemExit(f"{gsm}: matrix IDAT names {sorted(idats)} do not match pinned {pin['file_name']}")
        chars = sample["characteristics"]
        out[gsm] = {
            "sample_title": sample["title"],
            "diagnosis": chars.get("diagnosis", ""),
            "tumor_grade": chars.get("tumor grade", ""),
            "tissue": chars.get("tissue", ""),
        }
    return out


# --------------------------------------------------------------------------
# IDAT decoding


def read_dotnet_string(buf: bytes, offset: int) -> str:
    length = 0
    shift = 0
    for _ in range(5):
        if offset >= len(buf):
            raise IdatError("string length prefix runs past end of file")
        byte = buf[offset]
        offset += 1
        length |= (byte & 0x7F) << shift
        if byte < 0x80:
            break
        shift += 7
    else:
        raise IdatError("string length prefix longer than 5 bytes")
    end = offset + length
    if end > len(buf):
        raise IdatError("string runs past end of file")
    try:
        return buf[offset:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise IdatError(f"non-ASCII string field: {exc}") from exc


def parse_idat(raw: bytes, expected_n: int = EXPECTED_N) -> dict:
    if len(raw) < 16:
        raise IdatError("file shorter than the IDAT header")
    if raw[:4] != MAGIC:
        raise IdatError(f"bad magic {raw[:4]!r}")
    version = struct.unpack_from("<q", raw, 4)[0]
    if version != 3:
        raise IdatError(f"unsupported IDAT version {version}")
    n_fields = struct.unpack_from("<i", raw, 12)[0]
    if not 1 <= n_fields <= 64:
        raise IdatError(f"implausible field count {n_fields}")
    table_end = 16 + 10 * n_fields
    if table_end > len(raw):
        raise IdatError("field table runs past end of file")
    offsets: dict[int, int] = {}
    for i in range(n_fields):
        code, offset = struct.unpack_from("<Hq", raw, 16 + 10 * i)
        if code in offsets:
            raise IdatError(f"duplicate field code {code}")
        if not table_end <= offset < len(raw):
            raise IdatError(f"field {code} offset {offset} outside the payload")
        offsets[code] = offset
    missing = [code for code in REQUIRED_CODES if code not in offsets]
    if missing:
        raise IdatError(f"missing field codes {missing}")
    n = struct.unpack_from("<i", raw, offsets[CODE_NSNPS])[0]
    if n != expected_n:
        raise IdatError(f"nSNPsRead {n} != expected {expected_n}")
    o_id, o_sd, o_mean, o_nb, o_mid = (
        offsets[CODE_ILLUMINA_ID],
        offsets[CODE_SD],
        offsets[CODE_MEAN],
        offsets[CODE_NBEADS],
        offsets[CODE_MIDBLOCK],
    )
    if o_sd - o_id != 4 * n:
        raise IdatError(f"off(103)-off(102)={o_sd - o_id} != 4N={4 * n}")
    if o_mean - o_sd != 2 * n:
        raise IdatError(f"off(104)-off(103)={o_mean - o_sd} != 2N={2 * n}")
    if o_nb - o_mean != 2 * n:
        raise IdatError(f"off(107)-off(104)={o_nb - o_mean} != 2N={2 * n}")
    # NBeads must be exactly one byte per bead type: the next field (MidBlock)
    # starts exactly N bytes after field 107.
    if o_mid - o_nb != n:
        raise IdatError(f"off(200)-off(107)={o_mid - o_nb} != N={n} (NBeads not 1 byte per bead type)")
    if o_mid + 4 > len(raw):
        raise IdatError("MidBlock count past end of file")
    mid_count = struct.unpack_from("<i", raw, o_mid)[0]
    if mid_count != n or o_mid + 4 + 4 * mid_count > len(raw):
        raise IdatError(f"MidBlock count {mid_count} != N={n} or truncated")
    if raw[o_mid + 4 : o_mid + 4 + 4 * n] != raw[o_id : o_id + 4 * n]:
        raise IdatError("MidBlock IlluminaIDs differ from field 102")
    return {
        "version": version,
        "n_fields": n_fields,
        "n": n,
        "offsets": offsets,
        "barcode": read_dotnet_string(raw, offsets[CODE_BARCODE]),
        "chip_type": read_dotnet_string(raw, offsets[CODE_CHIP_TYPE]),
        "position": read_dotnet_string(raw, offsets[CODE_POSITION]),
        "illumina_id": raw[o_id : o_id + 4 * n],
        "mean": raw[o_mean : o_mean + 2 * n],
        "nbeads": raw[o_nb : o_nb + n],
    }


def check_illumina_ids(id_bytes: bytes) -> None:
    n = len(id_bytes) // 4
    ids = struct.unpack(f"<{n}i", id_bytes)
    if ids[0] <= 0:
        raise IdatError("non-positive IlluminaID")
    for i in range(1, n):
        if ids[i] <= ids[i - 1]:
            raise IdatError(f"IlluminaIDs not strictly increasing at index {i}")


def nbeads_profile(nbeads: bytes) -> dict:
    counts = collections.Counter(nbeads)
    keys = sorted(counts)
    total = len(nbeads)
    ranks = {"p01": int(total * 0.01), "p50": int(total * 0.50), "p99": int(total * 0.99)}
    found: dict[str, int] = {}
    cumulative = 0
    for key in keys:
        cumulative += counts[key]
        for name, rank in ranks.items():
            if name not in found and cumulative > rank:
                found[name] = key
    mode, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": keys[0],
        "max": keys[-1],
        "distinct_values": len(keys),
        "zero_count": counts.get(0, 0),
        "p01": found["p01"],
        "median": found["p50"],
        "p99": found["p99"],
        "mode": mode,
        "mode_count": mode_count,
        "sum": sum(nbeads),
        "histogram": {str(k): counts[k] for k in keys},
    }


def degenerate_reasons(profile: dict, n: int) -> list[str]:
    reasons = []
    if profile["distinct_values"] < MIN_DISTINCT:
        reasons.append(f"distinct {profile['distinct_values']} < {MIN_DISTINCT}")
    if profile["zero_count"] > MAX_ZERO_FRACTION * n:
        reasons.append(f"NBeads==0 for {profile['zero_count']} bead types > {MAX_ZERO_FRACTION:.0%} of N")
    if not MIN_MEDIAN <= profile["median"] <= MAX_MEDIAN:
        reasons.append(f"median {profile['median']} outside [{MIN_MEDIAN}, {MAX_MEDIAN}]")
    if profile["p99"] < MIN_P99:
        reasons.append(f"p99 {profile['p99']} < {MIN_P99}")
    if profile["mode_count"] > MAX_MODE_FRACTION * n:
        reasons.append(f"mode {profile['mode']} holds {profile['mode_count']} > {MAX_MODE_FRACTION:.0%} of N")
    return reasons


def decode_pinned(path: Path, pin: dict) -> tuple[dict, bytes]:
    """Size, pinned sha256, gzip, IDAT structure and filename identity checks."""
    if not path.is_file():
        raise IdatError("missing local file")
    size = path.stat().st_size
    if size != pin["size_bytes"]:
        raise IdatError(f"size {size} != pinned {pin['size_bytes']}")
    compressed = path.read_bytes()
    if pin.get("sha256") and hashlib.sha256(compressed).hexdigest() != pin["sha256"]:
        raise IdatError("sha256 differs from the pinned value")
    try:
        raw = gzip.decompress(compressed)
    except (OSError, EOFError, zlib.error) as exc:
        raise IdatError(f"gzip decode failed: {exc}") from exc
    parsed = parse_idat(raw)
    if parsed["barcode"] != pin["chip_barcode"]:
        raise IdatError(f"barcode field {parsed['barcode']!r} != file name {pin['chip_barcode']!r}")
    if parsed["position"] != pin["array_position"]:
        raise IdatError(f"position field {parsed['position']!r} != file name {pin['array_position']!r}")
    if parsed["chip_type"] != EXPECTED_CHIP_TYPE:
        raise IdatError(f"chip type {parsed['chip_type']!r} != {EXPECTED_CHIP_TYPE!r}")
    id_hash = hashlib.sha256(parsed["illumina_id"]).hexdigest()
    if id_hash != EXPECTED_ID_ORDER_SHA256:
        raise IdatError(f"IlluminaID vector sha256 {id_hash[:16]} != pinned EPIC v2 order {EXPECTED_ID_ORDER_SHA256[:16]}")
    return parsed, compressed


def red_check(idat_dir: Path, pins: list[dict]) -> dict:
    grn_pin, red_pin = red_partner(pins)
    grn, _ = decode_pinned(idat_dir / grn_pin["file_name"], grn_pin)
    red, _ = decode_pinned(idat_dir / red_pin["file_name"], red_pin)
    if grn["nbeads"] != red["nbeads"]:
        diff = sum(1 for a, b in zip(grn["nbeads"], red["nbeads"]) if a != b)
        raise IdatError(f"{red_pin['gsm']}: Red NBeads differs from Grn at {diff} bead types")
    if grn["mean"] == red["mean"]:
        raise IdatError(f"{red_pin['gsm']}: Red and Grn Mean arrays are identical (not two channels)")
    return {
        "gsm": red_pin["gsm"],
        "red_file": red_pin["file_name"],
        "grn_file": grn_pin["file_name"],
        "nbeads_identical": True,
        "mean_identical": False,
        "nbeads_sha256": hashlib.sha256(grn["nbeads"]).hexdigest(),
    }


# --------------------------------------------------------------------------
# subcommands


def cmd_check_license(args: argparse.Namespace) -> int:
    text = Path(args.readme).read_text(encoding="utf-8", errors="replace")
    normalized = re.sub(r"\s+", " ", text).upper()
    if LICENSE_SENTENCE not in normalized:
        print("FATAL: README.ftp no longer contains the NCBI public-data sentence", file=sys.stderr)
        return 1
    print(f"license_sentence_ok=1 readme_sha256={hashlib.sha256(text.encode('utf-8')).hexdigest()}")
    return 0


def cmd_check_filelist(args: argparse.Namespace) -> int:
    pins = load_pins(Path(args.pins))
    listed: dict[str, int] = {}
    for line in Path(args.filelist).read_text(encoding="ascii").splitlines():
        parts = line.split("\t")  # tab-separated; the Time column contains a space
        if len(parts) == 5 and parts[0] == "File":
            listed[parts[1]] = int(parts[3])
    idats = [name for name in listed if name.endswith(".idat.gz")]
    if len(idats) != 208:
        print(f"FATAL: filelist.txt lists {len(idats)} IDATs; expected 208 (104 GSMs x Grn/Red)", file=sys.stderr)
        return 1
    problems = []
    for pin in pins:
        size = listed.get(pin["file_name"])
        if size is None:
            problems.append(f"{pin['file_name']}: not listed")
        elif size != pin["size_bytes"]:
            problems.append(f"{pin['file_name']}: listed size {size} != pinned {pin['size_bytes']}")
    if problems:
        print("FATAL: pinned IDATs disagree with filelist.txt:\n  " + "\n  ".join(problems[:20]), file=sys.stderr)
        return 1
    total = sum(pin["size_bytes"] for pin in pins)
    print(f"filelist_ok=1 listed_idats={len(idats)} pinned_files={len(pins)} pinned_bytes={total}")
    return 0


def cmd_check_matrix(args: argparse.Namespace) -> int:
    pins = load_pins(Path(args.pins))
    annotations = matrix_annotations(parse_series_matrix(Path(args.matrix)), pins)
    diag = collections.Counter(a["diagnosis"] for a in annotations.values())
    print(f"matrix_ok=1 gsms={len(annotations)} organism={ORGANISM!r} platform={PLATFORM}")
    print(f"diagnoses={dict(sorted(diag.items()))}")
    return 0


def cmd_check_idats(args: argparse.Namespace) -> int:
    pins = load_pins(Path(args.pins))
    idat_dir = Path(args.idat_dir)
    failures: list[str] = []
    for pin in pins:
        path = idat_dir / pin["file_name"]
        try:
            decode_pinned(path, pin)
        except IdatError as exc:
            failures.append(f"{pin['file_name']}: {exc}")
            if args.delete_corrupt and path.is_file() and ("gzip" in str(exc) or "sha256 differs" in str(exc)):
                path.unlink()
                failures[-1] += " (deleted; re-run download.sh to refetch)"
    if not failures:
        try:
            info = red_check(idat_dir, pins)
            print(f"red_check_ok=1 gsm={info['gsm']} nbeads_identical=1 mean_identical=0")
        except IdatError as exc:
            failures.append(str(exc))
    if failures:
        print("FATAL: IDAT validation failed:\n  " + "\n  ".join(failures[:40]), file=sys.stderr)
        return 1
    print(
        f"idat_validation=ok files={len(pins)} version=3 N={EXPECTED_N} chip_type={EXPECTED_CHIP_TYPE!r} "
        f"illumina_id_order_sha256={EXPECTED_ID_ORDER_SHA256}"
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root).resolve()
    pins = load_pins(Path(args.pins))
    annotations = matrix_annotations(parse_series_matrix(Path(args.matrix)), pins)
    idat_dir = Path(args.idat_dir)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if samples_dir.name != DATASET_ID:
        raise SystemExit(f"refusing to clean unexpected samples dir {samples_dir}")
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    (samples_dir / SERIES_ID).mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    failures: list[str] = []
    seen_hashes: dict[str, str] = {}
    total_hist: collections.Counter = collections.Counter()
    for pin in pins:
        if pin["role"] != "primary":
            continue
        path = idat_dir / pin["file_name"]
        try:
            parsed, compressed = decode_pinned(path, pin)
        except IdatError as exc:
            failures.append(f"{pin['file_name']}: {exc}")
            continue
        nbeads = parsed["nbeads"]
        n = parsed["n"]
        profile = nbeads_profile(nbeads)
        reasons = degenerate_reasons(profile, n)
        if reasons:
            failures.append(f"{pin['file_name']}: degenerate array: {'; '.join(reasons)}")
            continue
        sample_hash = hashlib.sha256(nbeads).hexdigest()
        if sample_hash in seen_hashes:
            failures.append(f"{pin['file_name']}: NBeads identical to {seen_hashes[sample_hash]}")
            continue
        seen_hashes[sample_hash] = pin["file_name"]
        total_hist.update({int(k): v for k, v in profile["histogram"].items()})
        stem = pin["file_name"][: -len(".idat.gz")]
        out_path = samples_dir / SERIES_ID / f"{stem}.bin"
        tmp_path = out_path.with_suffix(".bin.tmp")
        # IDAT stores NBeads as one uint8 per bead type; the slice is written unchanged.
        tmp_path.write_bytes(nbeads)
        os.replace(tmp_path, out_path)
        annotation = annotations[pin["gsm"]]
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": out_path.resolve().relative_to(data_root).as_posix(),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(nbeads),
                "value_count": n,
                "gsm": pin["gsm"],
                "chip_barcode": pin["chip_barcode"],
                "array_position": pin["array_position"],
                "channel": pin["channel"],
                "diagnosis": annotation["diagnosis"],
                "tumor_grade": annotation["tumor_grade"],
                "source_file": pin["file_name"],
                "source_gz_bytes": len(compressed),
                "source_gz_sha256": hashlib.sha256(compressed).hexdigest(),
                "sample_sha256": sample_hash,
                "min": profile["min"],
                "max": profile["max"],
                "median": profile["median"],
                "mode": profile["mode"],
                "distinct_values": profile["distinct_values"],
                "zero_count": profile["zero_count"],
                "sum": profile["sum"],
                "illumina_id_order_sha256": EXPECTED_ID_ORDER_SHA256,
            }
        )
    try:
        red_info = red_check(idat_dir, pins)
    except IdatError as exc:
        failures.append(f"red check: {exc}")
        red_info = None
    if failures:
        print("FATAL: build rejected pinned IDATs (fix the pin list explicitly; no padding):", file=sys.stderr)
        for failure in failures[:40]:
            print(f"  {failure}", file=sys.stderr)
        return 1

    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    os.replace(tmp_index, index_path)

    total_values = sum(total_hist.values())
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "series_accession": SERIES_ACCESSION,
        "platform": PLATFORM,
        "emitted_samples": len(rows),
        "values_per_sample": EXPECTED_N,
        "total_size_bytes": sum(row["sample_size_bytes"] for row in rows),
        "illumina_id_order_sha256": EXPECTED_ID_ORDER_SHA256,
        "red_check": red_info,
        "min": min(row["min"] for row in rows),
        "max": max(row["max"] for row in rows),
        "sample_median_range": [min(r["median"] for r in rows), max(r["median"] for r in rows)],
        "sample_zero_count_range": [min(r["zero_count"] for r in rows), max(r["zero_count"] for r in rows)],
        "sample_distinct_range": [min(r["distinct_values"] for r in rows), max(r["distinct_values"] for r in rows)],
        "pooled_histogram": {str(k): total_hist[k] for k in sorted(total_hist)},
        "pooled_mode": max(total_hist.items(), key=lambda kv: kv[1])[0],
        "pooled_fraction_le_30": sum(v for k, v in total_hist.items() if k <= 30) / total_values,
        "diagnosis_gsms": dict(sorted(collections.Counter(a["diagnosis"] for a in annotations.values()).items())),
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build_ok=1 samples={len(rows)} total_bytes={stats['total_size_bytes']}")
    for key in ("min", "max", "sample_median_range", "sample_zero_count_range", "sample_distinct_range", "pooled_mode", "pooled_fraction_le_30"):
        print(f"  {key}: {stats[key]}")
    print(f"  red_check: {red_info}")
    return 0


# --------------------------------------------------------------------------
# self-test


def dotnet_string(text: str) -> bytes:
    data = text.encode("ascii")
    length = len(data)
    prefix = bytearray()
    while True:
        byte = length & 0x7F
        length >>= 7
        if length:
            prefix.append(byte | 0x80)
        else:
            prefix.append(byte)
            break
    return bytes(prefix) + data


def synthetic_idat(n: int, nbeads: bytes, barcode: str, position: str, *, version: int = 3,
                   chip_type: str = EXPECTED_CHIP_TYPE, nb_gap_delta: int = 0, long_string: bool = False,
                   mid_mismatch: bool = False) -> bytes:
    """Build an IDAT v3 byte string with the same field order as real EPIC v2 files."""
    codes = [1000, 102, 103, 104, 107, 200, 300, 400, 401, 402, 403, 404, 405, 410, 406, 407, 408, 409, 510]
    header_len = 16 + 10 * len(codes)
    body = bytearray()
    offsets: dict[int, int] = {}

    def put(code: int, payload: bytes) -> None:
        offsets[code] = header_len + len(body)
        body.extend(payload)

    ids = [1_600_000 + 7 * i for i in range(n)]
    put(1000, struct.pack("<i", n))
    put(102, struct.pack(f"<{n}i", *ids))
    put(103, struct.pack(f"<{n}H", *[(i * 37) % 900 for i in range(n)]))
    put(104, struct.pack(f"<{n}H", *[(i * 2654435761) % 30_000 for i in range(n)]))
    put(107, nbeads + b"\0" * nb_gap_delta)
    mid_ids = list(ids)
    if mid_mismatch:
        mid_ids[n // 2] += 1
    put(200, struct.pack("<i", n) + struct.pack(f"<{n}i", *mid_ids))
    put(300, dotnet_string("scan"))
    put(400, struct.pack("<i", 0))
    put(401, dotnet_string(""))
    put(402, dotnet_string(barcode))
    put(403, dotnet_string(chip_type))
    put(404, dotnet_string(position + ("X" * 200 if long_string else "")))
    for code in (405, 410, 406, 407, 408, 409, 510):
        put(code, dotnet_string(""))
    header = bytearray(MAGIC + struct.pack("<qi", version, len(codes)))
    for code in codes:
        header.extend(struct.pack("<Hq", code, offsets[code]))
    return bytes(header) + bytes(body)


def cmd_selftest(args: argparse.Namespace) -> int:
    n = 5_000
    nb = bytes(((i * 2654435761) >> 7) % 28 + (i % 3) for i in range(n))
    raw = synthetic_idat(n, nb, "207899840005", "R07C01")
    parsed = parse_idat(raw, expected_n=n)
    assert parsed["nbeads"] == nb, "NBeads slice mismatch"
    assert parsed["barcode"] == "207899840005" and parsed["position"] == "R07C01"
    assert parsed["chip_type"] == EXPECTED_CHIP_TYPE
    check_illumina_ids(parsed["illumina_id"])
    long = parse_idat(synthetic_idat(n, nb, "207899840005", "R07C01", long_string=True), expected_n=n)
    assert long["position"] == "R07C01" + "X" * 200, "multi-byte .NET length prefix"
    profile = nbeads_profile(nb)
    assert profile["min"] == min(nb) and profile["max"] == max(nb)
    assert profile["median"] == sorted(nb)[n // 2]
    assert profile["distinct_values"] == len(set(nb))
    assert profile["zero_count"] == nb.count(0)
    assert sum(profile["histogram"].values()) == n
    assert not degenerate_reasons(profile, n), degenerate_reasons(profile, n)

    def expect_error(blob: bytes, needle: str, expected_n: int = n) -> None:
        try:
            parse_idat(blob, expected_n=expected_n)
        except IdatError as exc:
            assert needle in str(exc), f"expected {needle!r}, got {exc}"
            return
        raise AssertionError(f"no IdatError for {needle!r}")

    expect_error(b"IDAX" + raw[4:], "bad magic")
    expect_error(synthetic_idat(n, nb, "1", "R01C01", version=2), "unsupported IDAT version")
    expect_error(raw, "nSNPsRead", expected_n=n + 1)
    expect_error(synthetic_idat(n, nb, "1", "R01C01", nb_gap_delta=n), "NBeads not 1 byte")
    expect_error(synthetic_idat(n, nb, "1", "R01C01", mid_mismatch=True), "MidBlock IlluminaIDs")
    expect_error(raw[:100], "field table runs past end")
    expect_error(raw[: len(raw) - 50], "outside the payload")

    # degenerate policy
    assert degenerate_reasons(nbeads_profile(bytes([12]) * n), n), "constant array must be degenerate"
    zeros = bytes(nb[i] if i % 20 else 0 for i in range(n))  # 5% zeros
    assert any("NBeads==0" in r for r in degenerate_reasons(nbeads_profile(zeros), n))
    low = bytes(v // 6 for v in nb)
    assert degenerate_reasons(nbeads_profile(low), n), "dead (low-count) array must be degenerate"

    # identity checks through decode_pinned on gzip files in a temp dir
    import tempfile

    global EXPECTED_ID_ORDER_SHA256
    saved = EXPECTED_ID_ORDER_SHA256
    with tempfile.TemporaryDirectory() as tmp:
        big_nb = bytes((i * 7919) % 27 + 1 for i in range(EXPECTED_N))
        raw_full = synthetic_idat(EXPECTED_N, big_nb, "207899840005", "R07C01")
        EXPECTED_ID_ORDER_SHA256 = hashlib.sha256(parse_idat(raw_full)["illumina_id"]).hexdigest()
        try:
            blob = gzip.compress(raw_full, compresslevel=1)
            path = Path(tmp) / "GSM1_207899840005_R07C01_Grn.idat.gz"
            path.write_bytes(blob)
            pin = {"size_bytes": len(blob), "chip_barcode": "207899840005", "array_position": "R07C01", "sha256": ""}
            parsed_full, _ = decode_pinned(path, pin)
            assert parsed_full["nbeads"] == big_nb
            decode_pinned(path, dict(pin, sha256=hashlib.sha256(blob).hexdigest()))
            for key, value, needle in (
                ("chip_barcode", "207899840006", "barcode field"),
                ("array_position", "R02C01", "position field"),
                ("size_bytes", len(blob) + 1, "size"),
                ("sha256", "0" * 64, "sha256"),
            ):
                try:
                    decode_pinned(path, dict(pin, **{key: value}))
                except IdatError as exc:
                    assert needle in str(exc), exc
                else:
                    raise AssertionError(f"decode_pinned accepted bad {key}")
            EXPECTED_ID_ORDER_SHA256 = "0" * 64
            try:
                decode_pinned(path, pin)
            except IdatError as exc:
                assert "IlluminaID vector" in str(exc), exc
            else:
                raise AssertionError("foreign IlluminaID order accepted")
            corrupt = bytearray(blob)
            corrupt[len(corrupt) // 2] ^= 0xFF
            path.write_bytes(bytes(corrupt))
            try:
                decode_pinned(path, dict(pin, size_bytes=len(corrupt)))
            except IdatError:
                pass
            else:
                raise AssertionError("corrupted gzip accepted")
        finally:
            EXPECTED_ID_ORDER_SHA256 = saved
    print("selftest_ok=1")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-license")
    p.add_argument("--readme", required=True)
    p.set_defaults(func=cmd_check_license)
    p = sub.add_parser("check-filelist")
    p.add_argument("--filelist", required=True)
    p.add_argument("--pins", required=True)
    p.set_defaults(func=cmd_check_filelist)
    p = sub.add_parser("check-matrix")
    p.add_argument("--matrix", required=True)
    p.add_argument("--pins", required=True)
    p.set_defaults(func=cmd_check_matrix)
    p = sub.add_parser("check-idats")
    p.add_argument("--idat-dir", required=True)
    p.add_argument("--pins", required=True)
    p.add_argument("--delete-corrupt", action="store_true")
    p.set_defaults(func=cmd_check_idats)
    p = sub.add_parser("build")
    for name in ("--idat-dir", "--pins", "--matrix", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
