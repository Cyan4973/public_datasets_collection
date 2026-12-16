#!/usr/bin/env python3
"""Independently re-derive and check the GHCP token-count samples.

Separate decoder from ghcp_build.py: re-hashes each archive while streaming it,
reads shard members line by line through gzip.GzipFile, re-applies the same
missing-value policy (drop calls whose tokens.prompt and tokens.cached are both
null, or whose tokens.cached alone is null; prompt null with cached present and
any non-integer/out-of-range value are fatal), re-encodes with
array('I') and compares every sample byte for byte. Also checks the index rows,
the manifest counts, floors, and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import array
import collections
import concurrent.futures
import gzip
import hashlib
import io
import json
import sys
import tarfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ghcp_common import (  # noqa: E402
    ARCHIVES,
    DATASET_ID,
    SERIES,
    SERIES_CACHED,
    SERIES_PROMPT,
    SHARD_RE,
    archive_name,
    sample_name,
)

REQUIRED_ROW = {
    "dataset_id": DATASET_ID,
    "numeric_kind": "uint",
    "bit_width": 32,
    "endianness": "little",
    "element_size_bytes": 4,
}
MIN_MEDIAN_VALUES = 1000


class HashingReader:
    def __init__(self, handle):
        self.handle = handle
        self.digest = hashlib.sha256()
        self.count = 0

    def read(self, size=-1):
        block = self.handle.read(size)
        self.digest.update(block)
        self.count += len(block)
        return block


def to_le_bytes(values: list[int]) -> bytes:
    arr = array.array("I", values)
    if arr.itemsize != 4:
        arr = array.array("L", values)
        if arr.itemsize != 4:
            raise SystemExit("no 4-byte unsigned array type available")
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def check_int(value, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: non-integer token value {value!r}")
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"{where}: token value outside uint32 {value}")
    return value


def rederive_shard(payload: bytes, label: str) -> tuple[list[int], list[int], int, int]:
    prompt_vals: list[int] = []
    cached_vals: list[int] = []
    dropped = 0
    dropped_cached_null = 0
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
        for n, line in enumerate(stream, 1):
            if not line.strip():
                continue
            session = json.loads(line)
            for turn in session["turns"]:
                for call in turn.get("llm_calls") or []:
                    tokens = call.get("tokens")
                    p = tokens.get("prompt") if isinstance(tokens, dict) else None
                    c = tokens.get("cached") if isinstance(tokens, dict) else None
                    if tokens is not None and not isinstance(tokens, dict):
                        raise ValueError(f"{label}:{n}: tokens not an object")
                    if p is None and c is None:
                        dropped += 1
                        continue
                    if c is None:
                        # prompt recorded, cache accounting missing: drop from both series
                        check_int(p, f"{label}:{n}")
                        dropped_cached_null += 1
                        continue
                    prompt_vals.append(check_int(p, f"{label}:{n}"))
                    cached_vals.append(check_int(c, f"{label}:{n}"))
    return prompt_vals, cached_vals, dropped, dropped_cached_null


def verify_archive(task: tuple[str, int, str, str, str]) -> dict:
    date, size, sha, archive_path, samples_root = task
    root = Path(samples_root)
    checked = []
    anomalies = collections.Counter()
    with open(archive_path, "rb") as raw_handle:
        reader = HashingReader(raw_handle)
        with tarfile.open(fileobj=reader, mode="r|gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                m = SHARD_RE.match(member.name)
                if not m:
                    continue
                if m.group(1) != date:
                    raise ValueError(f"{member.name}: wrong partition in {archive_path}")
                payload = tar.extractfile(member).read()
                prompts, cached, dropped, dropped_cn = rederive_shard(payload, member.name)
                anomalies["dropped_null_calls"] += dropped
                anomalies["dropped_cached_null_only_calls"] += dropped_cn
                anomalies["cached_gt_prompt"] += sum(1 for a, b in zip(prompts, cached) if b > a)
                fname = sample_name(date, m.group(2))
                for series_id, values in ((SERIES_PROMPT, prompts), (SERIES_CACHED, cached)):
                    path = root / series_id / fname
                    if not path.is_file():
                        raise ValueError(f"missing sample {path}")
                    if path.read_bytes() != to_le_bytes(values):
                        raise ValueError(f"sample bytes differ from re-derived values: {path}")
                    counts = collections.Counter(values)
                    top_fraction = counts.most_common(1)[0][1] / len(values)
                    if len(counts) < 2:
                        raise ValueError(f"constant sample {path}")
                    if top_fraction >= 0.8:
                        raise ValueError(f"degenerate sample {path}: one value fills {top_fraction:.2%}")
                    checked.append((series_id, fname, len(values), len(counts), top_fraction))
        # drain anything after the tar end-of-archive blocks so the hash covers the whole file
        while reader.read(1 << 20):
            pass
    if reader.count != size or reader.digest.hexdigest() != sha:
        raise ValueError(f"{archive_path}: size/sha256 mismatch ({reader.count}, {reader.digest.hexdigest()})")
    return {"date": date, "checked": checked, "anomalies": dict(anomalies)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--workers", type=int, default=7)
    args = parser.parse_args()
    data_root = Path(args.data_root).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for row in rows:
        for key, value in REQUIRED_ROW.items():
            if row.get(key) != value:
                raise SystemExit(f"index row {row.get('sample_path')}: {key}={row.get(key)!r}, expected {value!r}")
        if row.get("series_id") not in SERIES:
            raise SystemExit(f"index row has unknown series {row.get('series_id')!r}")
        path = data_root / row["sample_path"]
        if not path.is_file() or path.stat().st_size != row["sample_size_bytes"] or row["sample_size_bytes"] != 4 * row["value_count"]:
            raise SystemExit(f"index row size mismatch for {row['sample_path']}")
        if row["sample_path"] in by_path:
            raise SystemExit(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row
    on_disk = {p.relative_to(data_root).as_posix() for p in samples_root.rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        raise SystemExit(f"index/sample-file mismatch: {len(on_disk ^ set(by_path))} paths differ")

    tasks = []
    for date, size, sha in ARCHIVES:
        tasks.append((date, size, sha, str(downloads / archive_name(date)), str(samples_root)))
    checked = []
    anomalies = collections.Counter()
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for result in pool.map(verify_archive, tasks):
            print(f"verified date={result['date']} samples={len(result['checked'])} anomalies={result['anomalies']}", flush=True)
            checked.extend(result["checked"])
            anomalies.update(result["anomalies"])

    rederived = {f"samples/{DATASET_ID}/{s}/{f}": n for s, f, n, _d, _t in checked}
    if set(rederived) != set(by_path):
        raise SystemExit(f"re-derived sample set differs from index ({len(set(rederived) ^ set(by_path))} paths)")
    for path, n in rederived.items():
        if by_path[path]["value_count"] != n:
            raise SystemExit(f"value_count mismatch for {path}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest.get("series", [])}
    for series_id in SERIES:
        srows = [r for r in rows if r["series_id"] == series_id]
        counts = sorted(r["value_count"] for r in srows)
        total_bytes = sum(r["sample_size_bytes"] for r in srows)
        median = counts[len(counts) // 2]
        print(
            f"series={series_id} samples={len(srows)} values={sum(counts)} bytes={total_bytes} "
            f"median_values={median} min_values={counts[0]} max_values={counts[-1]}"
        )
        if median < MIN_MEDIAN_VALUES:
            raise SystemExit(f"{series_id}: median sample values {median} below {MIN_MEDIAN_VALUES}")
        spec = declared.get(series_id)
        if spec is None:
            raise SystemExit(f"manifest lacks series {series_id}")
        if spec.get("sample_count") != len(srows) or spec.get("total_size_bytes") != total_bytes:
            raise SystemExit(
                f"manifest counts for {series_id} ({spec.get('sample_count')}, {spec.get('total_size_bytes')}) "
                f"!= realized ({len(srows)}, {total_bytes})"
            )
    # prompt and cached samples must stay call-aligned per shard
    for path, row in by_path.items():
        if row["series_id"] == SERIES_PROMPT:
            twin = path.replace(f"/{SERIES_PROMPT}/", f"/{SERIES_CACHED}/")
            if twin not in by_path or by_path[twin]["value_count"] != row["value_count"]:
                raise SystemExit(f"prompt/cached alignment broken for {path}")
    print(f"anomalies={dict(anomalies)}")
    print("verify_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
