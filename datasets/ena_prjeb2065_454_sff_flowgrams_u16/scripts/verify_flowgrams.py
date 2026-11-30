#!/usr/bin/env python3
"""Independent verifier for ena_prjeb2065_454_sff_flowgrams_u16.

Re-decodes every pinned SFF file with a separate streaming reader (sequential
file reads, no shared code with sff_flowgram.py), swaps bytes by slice
assignment, and requires the result to equal the emitted sample byte-for-byte.
Also checks the index rows, manifest totals, value ranges and degeneracy.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "ena_prjeb2065_454_sff_flowgrams_u16"
SERIES_ID = "sff_flowgram_u16"
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_exact(handle, n: int) -> bytes:
    data = handle.read(n)
    if len(data) != n:
        fail(f"truncated read in {handle.name}")
    return data


def rederive(path: Path, expected_reads: int) -> tuple[bytes, int]:
    """Stream the SFF and return (little-endian flowgram bytes, read count)."""
    out = bytearray()
    with path.open("rb") as handle:
        head = read_exact(handle, 31)
        if head[0:4] != b".sff" or head[4:8] != b"\x00\x00\x00\x01":
            fail(f"{path.name}: not SFF v1")
        index_offset = int.from_bytes(head[8:16], "big")
        index_length = int.from_bytes(head[16:20], "big")
        nreads = int.from_bytes(head[20:24], "big")
        header_len = int.from_bytes(head[24:26], "big")
        key_len = int.from_bytes(head[26:28], "big")
        nflows = int.from_bytes(head[28:30], "big")
        fmt = head[30]
        if nflows != 400 or fmt != 1 or key_len != 4:
            fail(f"{path.name}: nflows={nflows} format={fmt} key_len={key_len}")
        if nreads != expected_reads:
            fail(f"{path.name}: read count {nreads} != pinned {expected_reads}")
        rest = read_exact(handle, header_len - 31)
        if rest[:400] != b"TACG" * 100 or rest[400:404] != b"TCAG":
            fail(f"{path.name}: flow order/key mismatch")
        offset = header_len
        flow_bytes = 2 * nflows
        for _ in range(nreads):
            if offset == index_offset and index_length:
                skip = (index_length + 7) // 8 * 8
                handle.seek(skip, 1)
                offset += skip
            rh = read_exact(handle, 16)
            rhl = int.from_bytes(rh[0:2], "big")
            nlen = int.from_bytes(rh[2:4], "big")
            nbases = int.from_bytes(rh[4:8], "big")
            if rhl < 16 + nlen or rhl % 8:
                fail(f"{path.name}: malformed read header at {offset}")
            read_exact(handle, rhl - 16)
            payload = read_exact(handle, ((flow_bytes + 3 * nbases) + 7) // 8 * 8)
            flows = payload[:flow_bytes]
            swapped = bytearray(flow_bytes)
            swapped[0::2] = flows[1::2]
            swapped[1::2] = flows[0::2]
            out += swapped
            offset += rhl + len(payload)
        if offset != index_offset:
            fail(f"{path.name}: reads end at {offset}, index block starts at {index_offset}")
    return bytes(out), nreads


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sources", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    data_root = args.data_root
    manifest = tomllib.loads(args.manifest.read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID} or series[SERIES_ID]["role"] != "primary":
        fail("manifest series set changed")
    with args.sources.open(newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_source = {}
    for row in rows:
        missing = [k for k in REQUIRED_KEYS if k not in row]
        if missing:
            fail(f"index row missing {missing}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row type fields wrong: {row['sample_path']}")
        by_source[row["source_file"]] = row
    if sorted(by_source) != sorted(s["sff_file"] for s in sources) or len(rows) != len(sources):
        fail("index rows do not cover exactly the pinned SFF files")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contains unindexed or missing files")

    total_bytes = 0
    global_hist = Counter()
    for i, src in enumerate(sources, 1):
        row = by_source[src["sff_file"]]
        sff = data_root / "downloads" / DATASET_ID / src["sff_file"]
        md5 = hashlib.md5()
        with sff.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 22), b""):
                md5.update(chunk)
        if md5.hexdigest() != src["submitted_md5"].lower():
            fail(f"{src['sff_file']}: source md5 mismatch")
        expected, nreads = rederive(sff, int(src["number_of_reads"]))
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != expected:
            fail(f"{row['sample_path']}: emitted bytes differ from independent re-derivation")
        if len(sample) != row["sample_size_bytes"] or row["value_count"] != nreads * 400 \
                or len(sample) != 2 * row["value_count"]:
            fail(f"{row['sample_path']}: size/value_count mismatch")
        if row.get("shape") != [nreads, 400]:
            fail(f"{row['sample_path']}: shape mismatch")
        if hashlib.sha256(sample).hexdigest() != row["sha256"]:
            fail(f"{row['sample_path']}: sha256 mismatch")
        values = memoryview(sample).cast("H")  # host is little-endian (checked below)
        vmin, vmax = min(values), max(values)
        if (vmin, vmax) != (row["min"], row["max"]):
            fail(f"{row['sample_path']}: min/max mismatch")
        hist = Counter(values[::13])
        top_value, top_count = hist.most_common(1)[0]
        top_frac = top_count / sum(hist.values())
        if vmin == vmax or len(hist) < 200 or top_frac > 0.25:
            fail(f"{row['sample_path']}: degenerate distribution distinct={len(hist)} top={top_value}:{top_frac:.3f}")
        # 454 physics sanity: incorporation flows cluster near multiples of 100.
        incorporated = [v for v in values[::13] if v >= 50]
        near = sum(1 for v in incorporated if abs(v - 100 * round(v / 100)) <= 25) / max(1, len(incorporated))
        if near < 0.5:
            fail(f"{row['sample_path']}: flowgram values do not show homopolymer quantization ({near:.3f})")
        global_hist.update(hist)
        total_bytes += len(sample)
        print(f"[{i}/{len(sources)}] ok {src['sff_file']} reads={nreads} range={vmin}..{vmax} "
              f"distinct(sampled)={len(hist)} top={top_value}:{top_frac:.3f} near100={near:.3f}")

    s = series[SERIES_ID]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    values_sorted = sorted(r["value_count"] for r in rows)
    print(f"verify complete samples={len(rows)} total_size_bytes={total_bytes} "
          f"median_values={values_sorted[len(values_sorted) // 2]} distinct_sampled_global={len(global_hist)}")


if __name__ == "__main__":
    if struct.pack("=H", 1) != b"\x01\x00":
        fail("verifier assumes a little-endian host")
    main()
