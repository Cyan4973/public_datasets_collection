#!/usr/bin/env python3
"""Independent verifier for ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8.

Does not import the build module. It re-reads every pinned IDAT.gz with its
own field-table walk, re-extracts field 107 (NBeads) and requires each
emitted sample to be byte-identical; it recomputes per-sample statistics with
a sort (the build uses a histogram), re-applies the same degenerate-array
policy, re-checks the Red-vs-Grn NBeads identity on the red_check array, and
checks the index, the sample directory inventory and the manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import tomllib
from pathlib import Path

DATASET_ID = "ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8"
SERIES_ID = "epic_v2_grn_bead_type_nbeads_u8"
N = 1_105_209
EXPECTED_SAMPLES = 86
ID_ORDER_SHA256 = "d21adc6ec0f97b78db5d5b4908d3c12efed0bba68ada3371ce7f0a64127ecc38"
INDEX_KEYS = (
    "dataset_id",
    "series_id",
    "sample_path",
    "numeric_kind",
    "bit_width",
    "endianness",
    "element_size_bytes",
    "sample_size_bytes",
    "value_count",
)
# Same degenerate-array policy as scripts/epic_idat.py.
MIN_DISTINCT = 25
MAX_ZERO_FRACTION = 0.02
MIN_MEDIAN = 5
MAX_MEDIAN = 40
MIN_P99 = 15
MAX_MODE_FRACTION = 0.50


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def u(buf: memoryview, offset: int, width: int, signed: bool = False) -> int:
    if offset < 0 or offset + width > len(buf):
        fail(f"read of {width} bytes at {offset} outside buffer of {len(buf)}")
    return int.from_bytes(buf[offset : offset + width], "little", signed=signed)


def net_string(buf: memoryview, offset: int) -> str:
    length, shift, pos = 0, 0, offset
    while True:
        byte = u(buf, pos, 1)
        pos += 1
        length += (byte & 0x7F) << shift
        if not byte & 0x80:
            break
        shift += 7
        if shift > 28:
            fail("string length prefix too long")
    return bytes(buf[pos : pos + length]).decode("ascii")


def open_idat(path: Path, pin: dict) -> tuple[memoryview, dict[int, int], str]:
    compressed = path.read_bytes()
    if len(compressed) != int(pin["size_bytes"]):
        fail(f"{path.name}: size differs from pin")
    digest = hashlib.sha256(compressed).hexdigest()
    pinned = (pin.get("sha256") or "").strip().lower()
    if pinned not in ("", "-") and pinned != digest:
        fail(f"{path.name}: sha256 differs from the pinned value")
    buf = memoryview(gzip.decompress(compressed))
    if bytes(buf[:4]) != b"IDAT" or u(buf, 4, 8, signed=True) != 3:
        fail(f"{path.name}: not an IDAT v3 file")
    fields: dict[int, int] = {}
    for i in range(u(buf, 12, 4, signed=True)):
        base = 16 + 10 * i
        fields[u(buf, base, 2)] = u(buf, base + 2, 8, signed=True)
    for code in (1000, 102, 107, 200, 402, 403, 404):
        if code not in fields:
            fail(f"{path.name}: field {code} missing")
    if u(buf, fields[1000], 4, signed=True) != N:
        fail(f"{path.name}: nSNPsRead != {N}")
    if fields[200] - fields[107] != N:
        fail(f"{path.name}: field 107 is not exactly N bytes")
    if net_string(buf, fields[402]) != pin["chip_barcode"] or net_string(buf, fields[404]) != pin["array_position"]:
        fail(f"{path.name}: barcode/position fields disagree with the file name")
    if net_string(buf, fields[403]) != "BeadChip 8x5":
        fail(f"{path.name}: unexpected chip type")
    if hashlib.sha256(buf[fields[102] : fields[102] + 4 * N]).hexdigest() != ID_ORDER_SHA256:
        fail(f"{path.name}: IlluminaID vector differs from the pinned EPIC v2 order")
    return buf, fields, digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--idat-dir", "--pins", "--manifest", "--samples-dir", "--index", "--stats", "--data-root"):
        parser.add_argument(name, required=True)
    args = parser.parse_args()
    data_root = Path(args.data_root).resolve()
    idat_dir = Path(args.idat_dir)
    samples_dir = Path(args.samples_dir).resolve()

    pins = list(csv.DictReader(open(args.pins, encoding="ascii"), delimiter="\t"))
    primary = {p["file_name"]: p for p in pins if p["role"] == "primary"}
    red_pins = [p for p in pins if p["role"] == "red_check"]
    if len(primary) != EXPECTED_SAMPLES or len(red_pins) != 1:
        fail(f"expected {EXPECTED_SAMPLES} primary pins and 1 red_check pin")

    rows = [json.loads(line) for line in open(args.index, encoding="utf-8") if line.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index rows {len(rows)} != {EXPECTED_SAMPLES}")
    seen: set[str] = set()
    digests: set[str] = set()
    expected_paths: set[Path] = set()
    total_bytes = 0
    gmin, gmax = 255, 0
    medians: list[int] = []
    nbeads_by_gsm: dict[str, bytes] = {}

    for row in rows:
        missing = [key for key in INDEX_KEYS if key not in row]
        if missing:
            fail(f"index row missing {missing}: {row.get('sample_path')}")
        name = row.get("source_file")
        pin = primary.get(name)
        if pin is None or name in seen:
            fail(f"index row for unpinned or duplicate source {name!r}")
        seen.add(name)
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"{name}: dataset/series mismatch")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"{name}: wrong numeric declaration")
        if row["value_count"] != N or row["sample_size_bytes"] != N:
            fail(f"{name}: value_count/sample_size_bytes {row['value_count']}/{row['sample_size_bytes']}")
        sample_path = (data_root / row["sample_path"]).resolve()
        if sample_path != samples_dir / SERIES_ID / f"{name[: -len('.idat.gz')]}.bin":
            fail(f"{name}: unexpected sample path {row['sample_path']}")
        expected_paths.add(sample_path)
        sample = sample_path.read_bytes()
        if len(sample) != N:
            fail(f"{name}: sample file has {len(sample)} bytes")

        buf, fields, source_digest = open_idat(idat_dir / name, pin)
        if row.get("source_gz_sha256") != source_digest:
            fail(f"{name}: index source_gz_sha256 differs from the local file")
        source_nb = bytes(buf[fields[107] : fields[107] + N])
        if source_nb != sample:
            fail(f"{name}: sample bytes differ from IDAT field 107")
        nbeads_by_gsm[pin["gsm"]] = source_nb

        digest = hashlib.sha256(sample).hexdigest()
        if row.get("sample_sha256") != digest:
            fail(f"{name}: sample_sha256 mismatch")
        if digest in digests:
            fail(f"{name}: duplicate sample content")
        digests.add(digest)
        ordered = sorted(sample)
        distinct = len(set(ordered))
        zero_count = sample.count(0)
        stats = {
            "min": ordered[0],
            "max": ordered[-1],
            "median": ordered[N // 2],
            "distinct_values": distinct,
            "zero_count": zero_count,
            "sum": sum(sample),
        }
        for key, value in stats.items():
            if row.get(key) != value:
                fail(f"{name}: index {key}={row.get(key)} but recomputed {value}")
        p99 = ordered[int(N * 0.99)]
        mode_count = max(sample.count(bytes([v])) for v in set(ordered))
        problems = []
        if distinct < MIN_DISTINCT:
            problems.append("too few distinct values")
        if zero_count > MAX_ZERO_FRACTION * N:
            problems.append("too many bead types without beads")
        if not MIN_MEDIAN <= stats["median"] <= MAX_MEDIAN:
            problems.append(f"median {stats['median']} out of range")
        if p99 < MIN_P99:
            problems.append(f"p99 {p99} too low")
        if mode_count > MAX_MODE_FRACTION * N:
            problems.append("one value dominates")
        if problems:
            fail(f"{name}: degenerate array: {'; '.join(problems)}")
        total_bytes += len(sample)
        gmin, gmax = min(gmin, stats["min"]), max(gmax, stats["max"])
        medians.append(stats["median"])

    if seen != set(primary):
        fail(f"pinned IDATs without samples: {sorted(set(primary) - seen)[:5]}")

    red_pin = red_pins[0]
    rbuf, rfields, _ = open_idat(idat_dir / red_pin["file_name"], red_pin)
    if bytes(rbuf[rfields[107] : rfields[107] + N]) != nbeads_by_gsm.get(red_pin["gsm"]):
        fail(f"{red_pin['gsm']}: Red NBeads differs from the emitted Grn NBeads")

    on_disk = {path.resolve() for path in samples_dir.rglob("*") if path.is_file()}
    if on_disk != expected_paths:
        extra = sorted(str(p) for p in on_disk - expected_paths)[:5]
        fail(f"sample directory holds unindexed files: {extra}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    declared = {series["id"]: series for series in manifest.get("series", [])}
    series = declared.get(SERIES_ID)
    if series is None or series.get("role") != "primary":
        fail(f"manifest lacks primary series {SERIES_ID}")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail(
            f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    if len(declared) != 1:
        fail(f"manifest declares unexpected series: {sorted(declared)}")

    build_stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if build_stats.get("emitted_samples") != len(rows) or build_stats.get("total_size_bytes") != total_bytes:
        fail("ingest_stats.json disagrees with the verified output")

    print(
        f"verify_ok=1 samples={len(rows)} total_bytes={total_bytes} range={gmin}..{gmax} "
        f"sample_medians={min(medians)}..{max(medians)} red_check=identical"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
