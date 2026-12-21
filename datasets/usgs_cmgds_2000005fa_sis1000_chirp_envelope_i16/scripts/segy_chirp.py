#!/usr/bin/env python3
"""Validation and build helper for usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16.

Pure standard library. Subcommands:

  check-metadata <path> <sha256>
      OFR 2002-45 FGDC metadata: exact SHA-256 plus the rights / lineage phrases.
  check-segy <path> <size> <ns> <traces> [<sha256>]
      Full structural validation of one SIS-1000 / Triton ISIS SEG-Y line file;
      prints the file SHA-256 on success.
  build --data-dir DIR --recipe-dir DIR
      Emit one little-endian int16 sample per pinned SEG-Y file plus the index.

SEG-Y layout (rev 0, as written by QMIPSTOSEGY): 3,200-byte EBCDIC text
header, 400-byte big-endian binary header (sample interval @3216 = 263 us,
samples per trace @3220 = ns, format code @3224 = 3 = two's-complement int16),
then N traces of a 240-byte header (ns @114, dt @116) and ns big-endian int16
samples. The file must be consumed exactly: size = 3600 + N * (240 + 2 ns).
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import json
import shutil
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16"
SERIES_ID = "sis1000_chirp_envelope_i16"
SAMPLE_INTERVAL_US = 263
FORMAT_CODE = 3
TEXT_REQUIRED = ("INSTRUMENT:  Triton", "MODEL ISIS", "ACOUSTIC SOURCE: SIS-1000",
                 "RECORDING FORMAT 3", "SAMPLE CODE: Short Integers", "AREA  Madison and Swanson")
METADATA_REQUIRED = (
    "Archive of Chirp Subbottom Data",
    "ORGN00005",
    "Publisher: U.S. Geological Survey",
    "The U.S. Geological Survey must be referenced as the originator of this",
    "Use_Constraints: none",
    "converted to 16-bit Int.",
    "padded with zero amplitude",
)
# high byte >= 0x80  <=>  negative int16 (big-endian high byte comes first)
NEG_TABLE = bytes(1 if i >= 0x80 else 0 for i in range(256))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_sources(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows:
        raise SystemExit("sources.tsv is empty")
    return rows


def check_metadata(path: Path, expected_sha256: str) -> None:
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise SystemExit(f"metadata SHA-256 mismatch: {digest} != {expected_sha256}")
    text = " ".join(path.read_text(encoding="latin-1").split())
    for phrase in METADATA_REQUIRED:
        if " ".join(phrase.split()) not in text:
            raise SystemExit(f"metadata lacks required phrase: {phrase!r}")
    print(f"metadata ok sha256={digest}")


def parse_headers(head: bytes, name: str) -> int:
    """Validate the 3,600-byte header block; return ns."""
    if len(head) != 3600:
        raise ValueError(f"{name}: truncated SEG-Y header")
    text = codecs.decode(head[:3200], "cp037")
    for phrase in TEXT_REQUIRED:
        if phrase not in text:
            raise ValueError(f"{name}: EBCDIC header lacks {phrase!r}")
    dt = struct.unpack_from(">H", head, 3216)[0]
    ns = struct.unpack_from(">H", head, 3220)[0]
    fmt = struct.unpack_from(">H", head, 3224)[0]
    ext = struct.unpack_from(">h", head, 3504)[0]
    if dt != SAMPLE_INTERVAL_US:
        raise ValueError(f"{name}: sample interval {dt} != {SAMPLE_INTERVAL_US}")
    if fmt != FORMAT_CODE:
        raise ValueError(f"{name}: format code {fmt} != {FORMAT_CODE}")
    if ext != 0:
        raise ValueError(f"{name}: extended textual headers {ext} != 0")
    if not 1000 <= ns <= 4000:
        raise ValueError(f"{name}: implausible ns {ns}")
    return ns


def iter_traces(path: Path, expected_ns: int, expected_traces: int):
    """Yield (trace_index, big-endian payload bytes); enforce exact layout."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        ns = parse_headers(handle.read(3600), path.name)
        if ns != expected_ns:
            raise ValueError(f"{path.name}: binary ns {ns} != pinned {expected_ns}")
        rec = 240 + 2 * ns
        if (size - 3600) % rec != 0:
            raise ValueError(f"{path.name}: (size-3600) % (240+2*ns) = {(size - 3600) % rec} != 0")
        traces = (size - 3600) // rec
        if traces != expected_traces:
            raise ValueError(f"{path.name}: {traces} traces != pinned {expected_traces}")
        for index in range(traces):
            block = handle.read(rec)
            if len(block) != rec:
                raise ValueError(f"{path.name}: truncated trace {index}")
            tns, tdt = struct.unpack_from(">HH", block, 114)
            if tns != ns:
                raise ValueError(f"{path.name}: trace {index} header ns {tns} != binary ns {ns}")
            if tdt != SAMPLE_INTERVAL_US:
                raise ValueError(f"{path.name}: trace {index} header dt {tdt} != {SAMPLE_INTERVAL_US}")
            yield index, block[240:]
        if handle.read(1):
            raise ValueError(f"{path.name}: trailing bytes")


def check_segy(path: Path, size: int, ns: int, traces: int, sha256: str | None) -> None:
    if path.stat().st_size != size:
        raise SystemExit(f"{path.name}: size {path.stat().st_size} != pinned {size}")
    nonzero = 0
    for _, payload in iter_traces(path, ns, traces):
        if payload.count(0) != len(payload):
            nonzero += 1
    if nonzero < traces // 2:
        raise SystemExit(f"{path.name}: only {nonzero}/{traces} traces carry non-zero samples")
    digest = sha256_file(path)
    if sha256 and digest != sha256:
        raise SystemExit(f"{path.name}: SHA-256 {digest} != pinned {sha256}")
    print(f"{path.name} ok size={size} ns={ns} traces={traces} sha256={digest}")


def build(args: argparse.Namespace) -> None:
    if sys.byteorder != "little":
        raise SystemExit("build requires a little-endian host")
    data_root = Path(args.data_dir).resolve()
    recipe_dir = Path(args.recipe_dir).resolve()
    sources = read_sources(recipe_dir / "sources.tsv")
    download_dir = data_root / "downloads" / DATASET_ID / "segy"
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    expected_names = {row["file"] for row in sources}
    extras = sorted(p.name for p in download_dir.glob("*.segy") if p.name not in expected_names)
    if extras:
        raise SystemExit(f"unexpected SEG-Y files in {download_dir}: {extras}")
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    samples_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    totals = {"values": 0, "bytes": 0, "zeros": 0, "negatives": 0}
    global_min, global_max = 32767, -32768
    for src in sources:
        path = download_dir / src["file"]
        if not path.is_file():
            raise SystemExit(f"missing source file {path}")
        size, ns, traces = int(src["size_bytes"]), int(src["ns"]), int(src["traces"])
        if path.stat().st_size != size:
            raise SystemExit(f"{path.name}: size mismatch")
        source_sha = sha256_file(path)
        if src.get("sha256", "-") not in ("", "-") and source_sha != src["sha256"]:
            raise SystemExit(f"{path.name}: SHA-256 {source_sha} != pinned {src['sha256']}")
        out_path = samples_dir / (Path(src["file"]).stem + ".i16le.bin")
        out_hash = hashlib.sha256()
        zeros = negatives = 0
        smin, smax = 32767, -32768
        seen: set[int] = set()
        with out_path.open("wb") as out:
            for _, payload in iter_traces(path, ns, traces):
                negatives += payload[0::2].translate(NEG_TABLE).count(1)
                values = array("h")
                values.frombytes(payload)
                values.byteswap()
                zeros += values.count(0)
                lo, hi = min(values), max(values)
                smin, smax = min(smin, lo), max(smax, hi)
                le = values.tobytes()
                seen.update(values)
                out.write(le)
                out_hash.update(le)
        value_count = ns * traces
        size_bytes = out_path.stat().st_size
        if size_bytes != 2 * value_count:
            raise SystemExit(f"{out_path.name}: wrote {size_bytes} bytes, expected {2 * value_count}")
        n_distinct = len(seen)
        zero_fraction = zeros / value_count
        if smin == smax or n_distinct < 256 or zero_fraction >= 0.8 or smax < 1000:
            raise SystemExit(f"{out_path.name}: degenerate (min={smin} max={smax} distinct={n_distinct} zero={zero_fraction:.3f})")
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out_path.relative_to(data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": size_bytes,
            "value_count": value_count,
            "shape": [traces, ns],
            "axes": ["trace", "two_way_time_sample"],
            "source_file": src["file"],
            "source_url": f"https://cmgds.marine.usgs.gov/data/2000_005_FA/{src['file']}",
            "source_size_bytes": size,
            "source_sha256": source_sha,
            "survey_line": int(src["line"]),
            "file_part": int(src["part"]),
            "trace_count": traces,
            "samples_per_trace": ns,
            "sample_interval_us": SAMPLE_INTERVAL_US,
            "min": smin,
            "max": smax,
            "distinct_values": n_distinct,
            "zero_fraction": round(zero_fraction, 6),
            "negative_fraction": round(negatives / value_count, 6),
            "sha256": out_hash.hexdigest(),
        })
        totals["values"] += value_count
        totals["bytes"] += size_bytes
        totals["zeros"] += zeros
        totals["negatives"] += negatives
        global_min, global_max = min(global_min, smin), max(global_max, smax)
        print(f"{src['file']}: traces={traces} ns={ns} values={value_count} min={smin} max={smax} "
              f"distinct={n_distinct} zero={zero_fraction:.4f} neg={negatives / value_count:.5f}", flush=True)

    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": totals["values"],
        "total_size_bytes": totals["bytes"],
        "zero_fraction": totals["zeros"] / totals["values"],
        "negative_fraction": totals["negatives"] / totals["values"],
        "min": global_min,
        "max": global_max,
        "median_sample_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-metadata")
    p.add_argument("path", type=Path)
    p.add_argument("sha256")
    p = sub.add_parser("check-segy")
    p.add_argument("path", type=Path)
    p.add_argument("size", type=int)
    p.add_argument("ns", type=int)
    p.add_argument("traces", type=int)
    p.add_argument("sha256", nargs="?", default="")
    p = sub.add_parser("build")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    try:
        if args.cmd == "check-metadata":
            check_metadata(args.path, args.sha256)
        elif args.cmd == "check-segy":
            check_segy(args.path, args.size, args.ns, args.traces, None if args.sha256 in ("", "-") else args.sha256)
        else:
            build(args)
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
