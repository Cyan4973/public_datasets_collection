#!/usr/bin/env python3
"""MusicNet label CSV validation (download.sh) and onset extraction (build.sh).

Pure standard library. Subcommands:

  check-all <download_dir> <sources.tsv>
      Every label file listed in sources.tsv must exist with the pinned byte
      size and git blob SHA-1, start with the exact MusicNet header, and parse
      as 7-field rows whose start_time/end_time are unsigned decimal integers
      with start_time <= end_time. Writes <download_dir>/label_sha256.tsv
      (local SHA-256 of each accepted file) for provenance.

  build <data_root> <sources.tsv> <dataset_id> <series_id>
      Emits the start_time column of every label file, in stored row order,
      as little-endian uint32 to samples/<id>/<series>/<split>_<musicnet_id>.u32
      and writes index/<id>/samples.jsonl plus filtered/<id>/build_stats.json.

  selftest
      Exercises the parser and writer on synthetic label files.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import statistics
import struct
import sys
import tempfile
from pathlib import Path

HEADER = ["start_time", "end_time", "instrument", "note", "start_beat", "end_beat", "note_value"]
U32_MAX = 0xFFFFFFFF


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def read_sources(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit(f"empty sources table {path}")
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["wav_size_bytes"] = int(r["wav_size_bytes"])
    return rows


def parse_uint(token: str, what: str, where: str) -> int:
    if not token or not token.isascii() or not token.isdigit():
        raise ValueError(f"{where}: {what} is not an unsigned decimal integer: {token!r}")
    value = int(token)
    if value > U32_MAX:
        raise ValueError(f"{where}: {what} {value} exceeds uint32")
    return value


def parse_label_bytes(data: bytes, where: str) -> list[int]:
    """Return start_time values in stored row order; raise on any malformed row."""
    text = data.decode("ascii")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if header != HEADER:
        raise ValueError(f"{where}: unexpected header {header!r}")
    onsets: list[int] = []
    for lineno, row in enumerate(reader, start=2):
        if len(row) != len(HEADER):
            raise ValueError(f"{where}:{lineno}: expected 7 fields, got {len(row)}")
        start = parse_uint(row[0], "start_time", f"{where}:{lineno}")
        end = parse_uint(row[1], "end_time", f"{where}:{lineno}")
        if end < start:
            raise ValueError(f"{where}:{lineno}: end_time {end} < start_time {start}")
        onsets.append(start)
    if not onsets:
        raise ValueError(f"{where}: no note rows")
    return onsets


def check_all(download_dir: Path, sources_path: Path) -> None:
    rows = read_sources(sources_path)
    out_lines = ["path\tsize_bytes\tsha256\tnotes"]
    total_notes = 0
    for r in rows:
        p = download_dir / r["path"]
        data = p.read_bytes()
        if len(data) != r["size_bytes"]:
            raise SystemExit(f"{r['path']}: size {len(data)} != pinned {r['size_bytes']}")
        if git_blob_sha1(data) != r["git_blob_sha1"]:
            raise SystemExit(f"{r['path']}: git blob sha1 mismatch")
        try:
            onsets = parse_label_bytes(data, r["path"])
        except (ValueError, UnicodeDecodeError) as exc:
            raise SystemExit(f"invalid label file: {exc}")
        total_notes += len(onsets)
        out_lines.append(f"{r['path']}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\t{len(onsets)}")
    (download_dir / "label_sha256.tsv").write_text("\n".join(out_lines) + "\n")
    print(f"label_validation=ok files={len(rows)} notes={total_notes}")


def build(data_root: Path, sources_path: Path, dataset_id: str, series_id: str) -> None:
    rows = read_sources(sources_path)
    download_dir = data_root / "downloads" / dataset_id
    out_dir = data_root / "samples" / dataset_id / series_id
    index_dir = data_root / "index" / dataset_id
    filtered_dir = data_root / "filtered" / dataset_id
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u32"):
        old.unlink()

    index_rows = []
    for r in rows:
        data = (download_dir / r["path"]).read_bytes()
        if len(data) != r["size_bytes"] or git_blob_sha1(data) != r["git_blob_sha1"]:
            raise SystemExit(f"{r['path']}: local file differs from pin; re-run download.sh")
        onsets = parse_label_bytes(data, r["path"])
        payload = struct.pack(f"<{len(onsets)}I", *onsets)
        name = f"{r['split']}_{r['musicnet_id']}.u32"
        (out_dir / name).write_bytes(payload)
        inversions = sum(1 for a, b in zip(onsets, onsets[1:]) if b < a)
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": series_id,
            "sample_path": f"samples/{dataset_id}/{series_id}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(onsets),
            "musicnet_id": int(r["musicnet_id"]),
            "split": r["split"],
            "source_path": r["path"],
            "source_git_blob_sha1": r["git_blob_sha1"],
            "min": min(onsets),
            "max": max(onsets),
            "distinct_values": len(set(onsets)),
            "row_order_inversions": inversions,
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in index_rows]
    stats = {
        "samples": len(index_rows),
        "values": sum(counts),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "global_max": max(r["max"] for r in index_rows),
        "files_with_inversions": sum(1 for r in index_rows if r["row_order_inversions"]),
        "total_inversions": sum(r["row_order_inversions"] for r in index_rows),
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print("build_stats " + json.dumps(stats, sort_keys=True))


def selftest() -> None:
    good = (",".join(HEADER) + "\n"
            "4062,20446,41,71,0.0,0.989583333333,Quarter\n"
            "4062,20446,41,64,0.0,0.989583333333,Quarter\n"
            "20446,35294,41,73,1.0,0.989583333333,Dotted Quarter\n").encode()
    assert parse_label_bytes(good, "good") == [4062, 4062, 20446]
    bad_cases = [
        good.replace(b"start_time", b"onset_time"),
        good.replace(b"20446,35294", b"-1,35294"),
        good.replace(b"20446,35294", b"20446.5,35294"),
        good.replace(b"20446,35294", b",35294"),
        good.replace(b"20446,35294", b"40000,35294"),
        good.replace(b",Quarter\n", b"\n", 1),
        good.replace(b"20446,35294", b"4294967296,4294967297"),
        (",".join(HEADER) + "\n").encode(),
    ]
    for i, case in enumerate(bad_cases):
        try:
            parse_label_bytes(case, f"bad{i}")
        except ValueError:
            continue
        raise AssertionError(f"bad case {i} accepted")
    # git blob id of a known object: `printf 'hello\n' | git hash-object --stdin`
    assert git_blob_sha1(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"
    # end-to-end build on a synthetic tree
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dl = root / "downloads" / "t" / "data" / "train"
        dl.mkdir(parents=True)
        (dl / "1.csv").write_bytes(good)
        src = root / "sources.tsv"
        src.write_text("split\tmusicnet_id\tpath\tsize_bytes\tgit_blob_sha1\twav_size_bytes\n"
                       f"train\t1\tdata/train/1.csv\t{len(good)}\t{git_blob_sha1(good)}\t1000000\n")
        devnull = open(os.devnull, "w")
        old, sys.stdout = sys.stdout, devnull
        try:
            build(root, src, "t", "s")
        finally:
            sys.stdout = old
            devnull.close()
        raw = (root / "samples" / "t" / "s" / "train_1.u32").read_bytes()
        assert raw == struct.pack("<3I", 4062, 4062, 20446)
        assert raw[:4] == b"\xde\x0f\x00\x00"
    print("selftest=ok")


def main(argv: list[str]) -> None:
    if len(argv) >= 2 and argv[1] == "check-all" and len(argv) == 4:
        check_all(Path(argv[2]), Path(argv[3]))
    elif len(argv) >= 2 and argv[1] == "build" and len(argv) == 6:
        build(Path(argv[2]), Path(argv[3]), argv[4], argv[5])
    elif len(argv) == 2 and argv[1] == "selftest":
        selftest()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
