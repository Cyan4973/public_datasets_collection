#!/usr/bin/env python3
"""Independent verification of the mdCATH DSSP samples (pure standard library).

Re-derives every sample from the downloaded pieces with its own reference /
global-heap decoder (it shares only the HDF5 metadata walker h5range.py and
the pinned-input loaders with the build) and checks:

* every pinned trajectory is either a sample or listed as excluded in
  build_stats.json for a reason this script re-confirms (< 2 distinct codes)
* sample bytes equal the re-derived codes (frames x residues, frame-major),
  sha256 equals the index, every byte is in the DSSP alphabet, >= 2 symbols
* index rows carry the required fields with the right values
* no byte-identical samples, pooled share of any single code < 0.8
* acceptance floors (>= 10,000 values, median >= 1,000), 1 GB cap, and the
  manifest sample_count / total_size_bytes equal the realized output
Per-temperature loop share and frame-to-frame change fraction are printed for
the record (the 450 K vs 320 K contrast).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mdcath_dssp as pins  # noqa: E402  (pinned-input loaders and metadata walk only)

DSSP_BYTES = b" HGIPEBTS"
REQUIRED = {
    "dataset_id": pins.DATASET_ID, "series_id": pins.SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
    "endianness": "little", "element_size_bytes": 1,
}


def die(message: str) -> None:
    print(f"VERIFY FAILED: {message}", file=sys.stderr)
    raise SystemExit(1)


class Image:
    """Random access over the downloaded pieces of one file (own implementation)."""

    def __init__(self, folder: Path):
        self.spans: list[tuple[int, bytes]] = []
        for path in sorted(folder.iterdir()):
            match = re.fullmatch(r"(\d{12})-(\d{12})\.(meta|refs|gcol)", path.name)
            if match:
                blob = path.read_bytes()
                if len(blob) != int(match.group(2)) - int(match.group(1)) + 1:
                    die(f"{path}: size does not match its name")
                self.spans.append((int(match.group(1)), blob))
        self.spans.sort(key=lambda item: item[0])

    def get(self, addr: int, n: int) -> bytes:
        out = bytearray()
        pos = addr
        for start, blob in self.spans:
            end = start + len(blob)
            if end <= pos or start > pos:
                if start > pos:
                    break
                continue
            take = min(end, addr + n) - pos
            out += blob[pos - start:pos - start + take]
            pos += take
            if pos == addr + n:
                return bytes(out)
        die(f"bytes {addr}+{n} not present in the downloaded pieces")
        return b""


def heap_table(img: Image, addr: int) -> dict[int, int]:
    """Collection object index -> its single byte (non-1-byte objects -> -1)."""
    head = img.get(addr, 16)
    if head[0:4] != b"GCOL" or head[4] != 1:
        die(f"no GCOL v1 at {addr}")
    size = int.from_bytes(head[8:16], "little")
    if size < 4096 or size > 16 * 1024 * 1024:
        die(f"GCOL at {addr} has implausible size {size}")
    body = memoryview(img.get(addr, size))
    table: dict[int, int] = {}
    off = 16
    while off + 16 <= size:
        idx = body[off] | (body[off + 1] << 8)
        osize = int.from_bytes(body[off + 8:off + 16], "little")
        if idx == 0:
            break
        if off + 16 + osize > size:
            die(f"GCOL at {addr}: object {idx} overruns")
        table[idx] = body[off + 16] if osize == 1 else -1
        off += 16 + osize + (-osize % 8)
    return table


def rederive(img: Image, traj, refs: bytes, tables: dict[int, dict[int, int]]) -> bytes:
    n = traj.num_frames * traj.num_residues
    if len(refs) != n * 16:
        die(f"{traj.key}: reference extent has {len(refs)} bytes, expected {n * 16}")
    out = bytearray(n)
    for k in range(n):
        length, gaddr, idx = struct.unpack_from("<IQI", refs, 16 * k)
        table = tables.get(gaddr)
        if table is None:
            table = tables[gaddr] = heap_table(img, gaddr)
        value = table.get(idx, -2)
        if length != 1 or value < 0:
            die(f"{traj.key}: element {k} is not a one-byte string (length {length}, object state {value})")
        if value not in DSSP_BYTES:
            die(f"{traj.key}: element {k} byte {value:#04x} outside the DSSP alphabet")
        out[k] = value
    return bytes(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("--sources", "--trajectories", "--meta-ranges", "--data-root", "--manifest"):
        ap.add_argument(name, required=True)
    args = ap.parse_args()
    data = Path(args.data_root)
    root = data / "downloads" / pins.DATASET_ID
    sources, trajs, meta = pins.load_pins(args)
    index_path = data / "index" / pins.DATASET_ID / "samples.jsonl"
    stats_path = data / "filtered" / pins.DATASET_ID / "build_stats.json"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in the index")
    excluded = {e["trajectory"] for e in json.loads(stats_path.read_text(encoding="utf-8")).get("excluded", [])}
    sample_dir = data / "samples" / pins.DATASET_ID / pins.SERIES_ID
    on_disk = {str(p.relative_to(data)) for p in sample_dir.iterdir() if p.is_file()}
    if on_disk != set(by_path):
        die(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

    seen_sha: dict[str, str] = {}
    pooled = {b: 0 for b in DSSP_BYTES}
    per_temp: dict[int, list[float]] = {}
    per_temp_loop: dict[int, list[int]] = {}
    verified = 0
    for source in sources:
        pins.checked_walk(root, source, trajs[source.domain_id], meta[source.domain_id])
        img = Image(root / "pieces" / source.domain_id)
        tables: dict[int, dict[int, int]] = {}
        for t in trajs[source.domain_id]:
            refs = img.get(t.dssp_address, t.dssp_bytes)
            codes = rederive(img, t, refs, tables)
            rel = f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/{t.key}.u8"
            distinct = len(set(codes))
            if t.key in excluded:
                if distinct >= 2:
                    die(f"{t.key} is listed as excluded but has {distinct} distinct codes")
                if rel in by_path:
                    die(f"{t.key} is excluded but still indexed")
                continue
            if distinct < 2:
                die(f"{t.key}: degenerate (single code) but not excluded")
            row = by_path.get(rel)
            if row is None:
                die(f"{t.key}: no index row")
            payload = (data / rel).read_bytes()
            if payload != codes:
                die(f"{t.key}: sample bytes differ from the independently decoded codes")
            sha = hashlib.sha256(payload).hexdigest()
            for key, value in REQUIRED.items():
                if row.get(key) != value:
                    die(f"{t.key}: index {key}={row.get(key)!r}, expected {value!r}")
            n = t.num_frames * t.num_residues
            checks = {
                "sample_size_bytes": n, "value_count": n, "payload_sha256": sha,
                "shape": [t.num_frames, t.num_residues], "temperature_K": int(t.temperature),
                "replica": int(t.replica), "domain_id": t.domain_id, "min": min(codes), "max": max(codes),
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    die(f"{t.key}: index {key}={row.get(key)!r}, expected {value!r}")
            if sha in seen_sha:
                die(f"{t.key}: byte-identical to {seen_sha[sha]}")
            seen_sha[sha] = t.key
            for b in DSSP_BYTES:
                pooled[b] += codes.count(b)
            r = t.num_residues
            changed = sum(1 for i in range(r, n) if codes[i] != codes[i - r])
            per_temp.setdefault(int(t.temperature), []).append(changed / (n - r) if n > r else 0.0)
            loops = per_temp_loop.setdefault(int(t.temperature), [0, 0])
            loops[0] += codes.count(32)
            loops[1] += n
            verified += 1
        print(f"ok {source.domain_id}", flush=True)

    if verified != len(rows):
        die(f"verified {verified} samples but the index has {len(rows)}")
    counts = sorted(r["value_count"] for r in rows)
    total = sum(counts)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total < 10000 or median < 1000:
        die(f"below floor: total={total} median={median}")
    if total > 1_000_000_000:
        die(f"primary output {total} exceeds 1 GB")
    top = max(pooled.values())
    if top >= 0.8 * total:
        die(f"one DSSP code holds {top / total:.3f} of all values")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == pins.SERIES_ID]
    if len(series) != 1:
        die("manifest lacks the primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {len(rows)}/{total}")
    print("pooled_share " + json.dumps({chr(b): round(v / total, 4) for b, v in pooled.items()}))
    for temp in sorted(per_temp):
        vals = per_temp[temp]
        loop = per_temp_loop[temp]
        flag = "  WARN loop >= 0.8" if loop[0] >= 0.8 * loop[1] else ""
        print(f"temperature {temp} K: samples={len(vals)} loop_share={loop[0] / loop[1]:.4f} "
              f"frame_change mean={sum(vals) / len(vals):.4f} min={min(vals):.4f} max={max(vals):.4f}{flag}")
    print(f"verify_summary samples={len(rows)} excluded={len(excluded)} values={total} median={median} "
          f"min={counts[0]} max={counts[-1]}")


if __name__ == "__main__":
    main()
