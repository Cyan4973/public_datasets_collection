#!/usr/bin/env python3
"""Independently re-derive and check every SHD spike-time sample.

* re-validate the pinned .gz downloads and the README license sentence
* re-stream each .gz through zlib (not the gzip module) and require the
  extracted HDF5 file to be byte-identical (sha256 + size)
* re-decode spikes/times, labels and extra/speaker from the extracted files
* re-apply the value policy on the raw uint16 bit patterns (not struct 'e'):
  for non-negative finite binary16 words the integer order equals the float
  order, so sign/finite/bound/monotonicity checks run on the words, and the
  stored min/max are recomputed with a bit-level binary16 decoder
* require byte identity of every sample, exact index fields, no stale files,
  manifest sample_count / total_size_bytes, floors and the 1 GB cap
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import operator
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shd_h5  # noqa: E402
from common import (  # noqa: E402
    DATASET_ID, LABELS_PATH, MAX_PRIMARY_BYTES, MAX_TIME_SECONDS, MIN_MEDIAN_VALUES,
    MIN_ROW_VALUES, MIN_TOTAL_VALUES, SERIES_ID, SPEAKER_PATH, SPLITS, SPLIT_ORDER,
    TIMES_PATH,
)
from f16bits import F16_EXP_ALL_ONES, float_to_half_bits_exact, half_bits_to_float  # noqa: E402
from validate_download import check_gz, check_md5sums, check_readme  # noqa: E402


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def zlib_stream_sha256(path: Path) -> tuple[str, int]:
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            out = inflater.decompress(block)
            digest.update(out)
            size += len(out)
    out = inflater.flush()
    digest.update(out)
    size += len(out)
    if not inflater.eof or inflater.unused_data:
        fail(f"{path.name}: gzip stream is truncated or has trailing members")
    return digest.hexdigest(), size


def file_sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def words_of(payload: bytes) -> array.array:
    words = array.array("H")
    words.frombytes(payload)
    if sys.byteorder != "little":
        words.byteswap()
    return words


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_dir.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    extracted_dir = data_root / "extracted" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    bound_word = float_to_half_bits_exact(MAX_TIME_SECONDS)

    check_readme(download_dir / "README.md")
    check_md5sums(download_dir / "md5sums.txt")
    if not index_path.is_file() or not stats_path.is_file():
        fail("missing sample index or build_stats.json; run build.sh")
    indexed = {}
    for line_no, line in enumerate(index_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        key = (row.get("split"), row.get("source_row"))
        if key in indexed:
            fail(f"duplicate index entry {key} at line {line_no}")
        indexed[key] = row
    stats = json.loads(stats_path.read_text(encoding="utf-8"))

    seen_paths = set()
    dropped = []
    counts = []
    total_bytes = 0
    for split in SPLIT_ORDER:
        info = SPLITS[split]
        gz_path = download_dir / info["gz_name"]
        check_gz(split, gz_path)
        stream_sha, stream_size = zlib_stream_sha256(gz_path)
        h5_path = extracted_dir / f"shd_{split}.h5"
        if not h5_path.is_file():
            fail(f"missing extracted {h5_path}")
        file_sha, file_size = file_sha256(h5_path)
        if (stream_sha, stream_size) != (file_sha, file_size) or file_size != info["isize"]:
            fail(f"{h5_path.name} differs from a fresh decompression of {gz_path.name}")
        if stats["splits"][split]["h5_sha256"] != file_sha:
            fail(f"build_stats h5_sha256 mismatch for {split}")
        emitted = 0
        values_total = 0
        with shd_h5.H5File(h5_path) as h5:
            times = h5.dataset(TIMES_PATH)
            pinned = shd_h5.DTYPE_VLEN_F16LE
            if times.dtype_raw[:len(pinned)] != pinned or any(times.dtype_raw[len(pinned):]):
                fail(f"{split}: spikes/times datatype changed")
            if times.shape != (info["rows"],):
                fail(f"{split}: spikes/times rows {times.shape} != {info['rows']}")
            meta = {}
            for path in (LABELS_PATH, SPEAKER_PATH):
                ds = h5.dataset(path)
                if ds.dtype_raw[:len(shd_h5.DTYPE_U16LE)] != shd_h5.DTYPE_U16LE or ds.shape != times.shape:
                    fail(f"{split}: {path} datatype/shape changed")
                meta[path] = words_of(h5.read_elements(ds))
            for row, payload in h5.iter_vlen(times, 2):
                words = words_of(payload)
                n = len(words)
                if n < MIN_ROW_VALUES:
                    dropped.append({"split": split, "row": row})
                    if (split, row) in indexed:
                        fail(f"{split}[{row}] should have been dropped (n={n})")
                    continue
                top = max(words)
                if top >= 0x8000:
                    fail(f"{split}[{row}]: sign bit set")
                if top >= F16_EXP_ALL_ONES:
                    fail(f"{split}[{row}]: non-finite word 0x{top:04x}")
                if top > bound_word:
                    fail(f"{split}[{row}]: time beyond {MAX_TIME_SECONDS} s")
                if not all(map(operator.le, words, words[1:])):
                    fail(f"{split}[{row}]: not non-decreasing")
                distinct = len(set(words))
                if distinct < 2:
                    dropped.append({"split": split, "row": row})
                    if (split, row) in indexed:
                        fail(f"{split}[{row}] should have been dropped (constant)")
                    continue
                entry = indexed.get((split, row))
                if entry is None:
                    fail(f"{split}[{row}] missing from index")
                expected = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
                    "numeric_kind": "float", "bit_width": 16, "float_format": "ieee754",
                    "endianness": "little", "element_size_bytes": 2,
                    "sample_size_bytes": 2 * n, "value_count": n,
                    "source_file": info["gz_name"], "source_field": TIMES_PATH,
                    "label": meta[LABELS_PATH][row], "speaker": meta[SPEAKER_PATH][row],
                    "minimum": half_bits_to_float(min(words)),
                    "maximum": half_bits_to_float(top),
                    "distinct_value_count": distinct,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{split}_{row:05d}.bin",
                }
                for key, value in expected.items():
                    if entry.get(key) != value:
                        fail(f"{split}[{row}] index field {key}={entry.get(key)!r} expected {value!r}")
                sample = data_root / entry["sample_path"]
                if not sample.is_file() or sample.read_bytes() != payload:
                    fail(f"{sample} differs from a fresh decode")
                seen_paths.add(sample.resolve())
                emitted += 1
                values_total += n
                counts.append(n)
                total_bytes += 2 * n
        if stats["splits"][split]["emitted_rows"] != emitted or stats["splits"][split]["values"] != values_total:
            fail(f"build_stats totals mismatch for {split}")
        print(f"split={split} rows={info['rows']} emitted={emitted} values={values_total}", flush=True)

    if len(seen_paths) != len(indexed):
        fail("index has entries that do not correspond to source rows")
    on_disk = {p.resolve() for p in series_dir.parent.rglob("*") if p.is_file()}
    if on_disk != seen_paths:
        fail(f"stale or missing sample files: {len(on_disk ^ seen_paths)}")
    if [(d["split"], d["row"]) for d in stats["dropped_rows"]] != [(d["split"], d["row"]) for d in dropped]:
        fail("dropped-row list differs from build_stats.json")

    counts.sort()
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    if sum(counts) < MIN_TOTAL_VALUES or median < MIN_MEDIAN_VALUES:
        fail(f"below floor: values={sum(counts)} median={median}")
    if total_bytes > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total_bytes} exceed cap")
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one shd_spike_times_f16 series")
    if series[0]["sample_count"] != len(counts) or series[0]["total_size_bytes"] != total_bytes:
        fail(
            f"manifest scope mismatch: sample_count={series[0]['sample_count']} vs {len(counts)}, "
            f"total_size_bytes={series[0]['total_size_bytes']} vs {total_bytes}"
        )
    if series[0].get("float_format") != "ieee754":
        fail("manifest float_format must be ieee754")
    print(
        f"verified samples={len(counts)} values={sum(counts)} bytes={total_bytes} "
        f"median={median} dropped={len(dropped)}"
    )


if __name__ == "__main__":
    main()
