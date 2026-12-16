#!/usr/bin/env python3
"""Build per-cluster request key-size streams (uint8) from bounded zstd prefixes.

Usage: build_key_sizes.py <data_root> <recipe_dir>

Each input is the first 12 MiB of one Twitter cache trace clusterN.sort.zst
(time-sorted CSV rows: timestamp,anonymized_key,key_size,value_size,client_id,
operation,ttl). The truncated zstd frame is decoded incrementally; the trailing
partial line is dropped; the `key_size` column of every complete row is emitted
in trace order as one uint8 per request. Clusters whose modal key size covers
more than 80% of the parsed rows are excluded as near-constant streams.
"""
from __future__ import annotations

import collections
import hashlib
import json
import shutil
import sys
from pathlib import Path

from compression import zstd

DATASET_ID = "cmu_pdl_twemcache_2020_request_key_size_u8"
SERIES_ID = "request_key_size_u8"
PREFIX_BYTES = 12_582_912
MODAL_SHARE_MAX = 0.80          # exclusion rule, fixed before the build
MAX_MALFORMED_FRACTION = 1e-3   # per cluster
MIN_ELIGIBLE_CLUSTERS = 20
MIN_ROWS_PER_CLUSTER = 100_000
KEY_SIZE_MIN, KEY_SIZE_MAX = 1, 250   # memcached protocol key length limit
CHUNK = 1 << 20
BASE_URL = "https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source"


def iter_complete_lines(path: Path):
    """Yield complete lines of a (possibly truncated, possibly multi-frame)
    zstd stream. A missing end-of-frame is expected; the trailing partial line
    after the last newline is dropped."""
    dec = zstd.ZstdDecompressor()
    pending = b""
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            data = chunk
            while data:
                out = dec.decompress(data)
                data = b""
                if dec.eof:  # next frame of a multi-frame file
                    data = dec.unused_data
                    dec = zstd.ZstdDecompressor()
                if out:
                    pending += out
                    lines = pending.split(b"\n")
                    pending = lines.pop()
                    yield from lines
    # `pending` holds the truncated final row: dropped by design.


def parse_row(line: bytes):
    """Return (timestamp, key_size) for a well-formed row, else None.

    Parsed from the right because a handful of anonymized keys contain commas
    (e.g. cluster25); the published key_size equals the anonymized key length,
    which is checked as an integrity test."""
    parts = line.rsplit(b",", 5)
    if len(parts) != 6:
        return None
    head, ks, vs, cid, op, ttl = parts
    ts, sep, key = head.partition(b",")
    if not (sep and key and ts.isdigit() and ks.isdigit() and vs.isdigit()
            and cid.isdigit() and op.isalpha() and ttl.isdigit()):
        return None
    k = int(ks)
    if not KEY_SIZE_MIN <= k <= KEY_SIZE_MAX:
        raise ValueError(f"key_size {k} outside {KEY_SIZE_MIN}..{KEY_SIZE_MAX} in row {line[:120]!r}")
    if len(key) != k:
        return None
    return int(ts), k


def extract(path: Path) -> dict:
    values = bytearray()
    malformed = 0
    examples: list[str] = []
    first_ts = last_ts = None
    out_of_order = 0
    for line in iter_complete_lines(path):
        row = parse_row(line)
        if row is None:
            malformed += 1
            if len(examples) < 3:
                examples.append(line[:160].decode("latin-1"))
            continue
        ts, k = row
        if first_ts is None:
            first_ts = ts
        if last_ts is not None and ts < last_ts:
            out_of_order += 1
        last_ts = ts
        values.append(k)
    return {"values": values, "malformed": malformed, "examples": examples,
            "first_ts": first_ts, "last_ts": last_ts, "out_of_order": out_of_order}


def main() -> int:
    data_root = Path(sys.argv[1])
    recipe_dir = Path(sys.argv[2])
    dl_dir = data_root / "downloads" / DATASET_ID
    prefix_dir = dl_dir / "prefixes"
    filt_dir = data_root / "filtered" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID

    clusters = []
    with (recipe_dir / "scripts" / "clusters.tsv").open() as fh:
        next(fh)
        for line in fh:
            name, size, sha1 = line.rstrip("\n").split("\t")
            clusters.append((name, int(size), sha1))
    clusters.sort(key=lambda c: int(c[0].removeprefix("cluster")))
    plan = {}
    with (dl_dir / "prefix_manifest.tsv").open() as fh:
        next(fh)
        for line in fh:
            f = line.rstrip("\n").split("\t")
            plan[f[0]] = f[2]
    pins = {}
    pin_path = recipe_dir / "scripts" / "prefix_sha256.tsv"
    if pin_path.is_file():
        for line in pin_path.read_text().splitlines():
            if line and not line.startswith("cluster\t"):
                c, s = line.split("\t")[:2]
                pins[c] = s

    for d in (filt_dir, index_dir):
        d.mkdir(parents=True, exist_ok=True)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    selection = []
    index_rows = []
    for name, full_size, full_sha1 in clusters:
        path = prefix_dir / f"{name}.sort.zst.prefix"
        raw = path.read_bytes()
        if len(raw) != PREFIX_BYTES:
            raise SystemExit(f"FATAL: {path} has {len(raw)} bytes, expected {PREFIX_BYTES}")
        sha = hashlib.sha256(raw).hexdigest()
        del raw
        if plan.get(name) != sha:
            raise SystemExit(f"FATAL: {name} prefix sha256 {sha} != download manifest {plan.get(name)}")
        if pins and pins.get(name) != sha:
            raise SystemExit(f"FATAL: {name} prefix sha256 {sha} != pinned {pins.get(name)}")
        res = extract(path)
        vals = res["values"]
        rows = len(vals)
        total = rows + res["malformed"]
        frac = res["malformed"] / total if total else 1.0
        if rows < MIN_ROWS_PER_CLUSTER:
            raise SystemExit(f"FATAL: {name}: only {rows} parsed rows")
        if frac > MAX_MALFORMED_FRACTION:
            raise SystemExit(f"FATAL: {name}: malformed fraction {frac:.5f} > {MAX_MALFORMED_FRACTION}; e.g. {res['examples']}")
        hist = collections.Counter(vals)
        mode, mode_n = hist.most_common(1)[0]
        share = mode_n / rows
        decision = "excluded_near_constant" if share > MODAL_SHARE_MAX else "kept"
        sel = {
            "cluster": name, "rows": rows, "malformed_rows": res["malformed"],
            "distinct_key_sizes": len(hist), "modal_key_size": mode,
            "modal_share": round(share, 6), "decision": decision,
            "first_timestamp_s": res["first_ts"], "last_timestamp_s": res["last_ts"],
            "timestamp_decreases": res["out_of_order"],
        }
        selection.append(sel)
        print(f"{name}: rows={rows} malformed={res['malformed']} distinct={len(hist)} "
              f"mode={mode} share={share:.4f} ts={res['first_ts']}..{res['last_ts']} -> {decision}", flush=True)
        if decision != "kept":
            continue
        sample = out_dir / f"{name}.bin"
        sample.write_bytes(bytes(vals))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": rows,
            "value_count": rows,
            "sha256": hashlib.sha256(vals).hexdigest(),
            "cluster": name,
            "source_url": f"{BASE_URL}/{name}.sort.zst",
            "source_full_size_bytes": full_size,
            "source_full_sha1": full_sha1,
            "prefix_bytes": PREFIX_BYTES,
            "prefix_sha256": sha,
            "malformed_rows_dropped": res["malformed"],
            "min": min(hist), "max": max(hist),
            "distinct_values": len(hist),
            "modal_value": mode, "modal_share": round(share, 6),
            "first_timestamp_s": res["first_ts"], "last_timestamp_s": res["last_ts"],
            "timestamp_decreases": res["out_of_order"],
        })

    kept = [s for s in selection if s["decision"] == "kept"]
    if len(kept) < MIN_ELIGIBLE_CLUSTERS:
        raise SystemExit(f"FATAL: only {len(kept)} clusters pass the modal-share rule (need >= {MIN_ELIGIBLE_CLUSTERS})")

    with (filt_dir / "selection.tsv").open("w") as fh:
        cols = list(selection[0])
        fh.write("\t".join(cols) + "\n")
        for s in selection:
            fh.write("\t".join(str(s[c]) for c in cols) + "\n")
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    summary = {
        "clusters_examined": len(selection),
        "clusters_kept": len(kept),
        "clusters_excluded": [s["cluster"] for s in selection if s["decision"] != "kept"],
        "sample_count": len(index_rows),
        "total_size_bytes": total_bytes,
        "median_values": counts[len(counts) // 2],
        "min_values": counts[0],
        "max_values": counts[-1],
        "malformed_rows_dropped_total": sum(s["malformed_rows"] for s in selection),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
