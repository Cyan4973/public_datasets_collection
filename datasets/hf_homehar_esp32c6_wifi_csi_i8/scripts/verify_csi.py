#!/usr/bin/env python3
"""Independently verify the Home HAR ESP32-C6 CSI int8 samples.

Re-derives every sample from the local CSV with a single whole-line byte
regular expression (no csv module, no shared code with build_csi.py),
applying the same row-validity policy, and checks byte equality, the index,
ingest stats, manifest totals, value range and non-degeneracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_homehar_esp32c6_wifi_csi_i8"
SERIES_ID = "homehar_esp32c6_csi_iq_i8"
HEADER = b"type,seq,mac,rssi,rate,noise_floor,fft_gain,agc_gain,channel,local_timestamp,sig_len,rx_state,len,first_word,data"
ROW_RE = re.compile(
    rb"CSI_DATA,([0-9]+),[0-9a-f]{2}(?::[0-9a-f]{2}){5},"
    rb"(?:-?[0-9]+,){6}([0-9]+),-?[0-9]+,-?[0-9]+,128,-?[0-9]+,"
    rb"\"\[(-?[0-9]{1,3}(?:,-?[0-9]{1,3}){127})\]\""
)
MAX_REJECT_FRACTION = 0.05
DATA_POSITIONS = tuple(range(8, 64)) + tuple(range(66, 122))
GUARD_POSITIONS = tuple(range(0, 8)) + (64, 65) + tuple(range(122, 128))


class VerifyError(Exception):
    pass


def fail(msg: str) -> None:
    raise VerifyError(f"VERIFY FAIL: {msg}")


def rederive(args: tuple[str, str]) -> dict:
    src, sample = args
    raw = Path(src).read_bytes()
    lines = raw.split(b"\n")
    if lines[0].rstrip(b"\r") != HEADER:
        fail(f"{src}: header mismatch")
    out = bytearray()
    total = 0
    for line in lines[1:]:
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line:
            continue
        total += 1
        m = ROW_RE.fullmatch(line)
        if not m or m.group(1) != m.group(2):
            continue
        vals = [int(t) for t in m.group(3).split(b",")]
        if len(vals) != 128 or min(vals) < -128 or max(vals) > 127:
            continue
        out += bytes(v % 256 for v in vals)
    stored = Path(sample).read_bytes()
    if stored != bytes(out):
        fail(f"{sample}: stored bytes differ from independent re-derivation "
             f"({len(stored)} vs {len(out)} bytes)")
    n = len(stored)
    if n % 128:
        fail(f"{sample}: size {n} not a multiple of 128")
    packets = n // 128
    hist = [0] * 256
    for b in stored:
        hist[b] += 1
    present = [i - 256 if i > 127 else i for i in range(256) if hist[i]]
    # Per-position zero fraction on a strided subset of packets.
    step = max(1, packets // 20000)
    sampled = range(0, packets, step)
    zero_pos = [0] * 128
    for p in sampled:
        base = p * 128
        row = stored[base:base + 128]
        for i in range(128):
            if row[i] == 0:
                zero_pos[i] += 1
    ns = len(sampled)
    return {
        "sample": sample,
        "data_lines": total,
        "packets": packets,
        "bytes": n,
        "sha256": hashlib.sha256(stored).hexdigest(),
        "min": min(present),
        "max": max(present),
        "distinct": len(present),
        "top_value_fraction": max(hist) / n,
        "guard_zero_fraction": sum(zero_pos[i] for i in GUARD_POSITIONS) / (ns * len(GUARD_POSITIONS)),
        "data_zero_fraction": sum(zero_pos[i] for i in DATA_POSITIONS) / (ns * len(DATA_POSITIONS)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    data_root = Path(a.data_root)
    sources = [ln.split("\t") for ln in Path(a.sources).read_text(encoding="utf-8").splitlines()[1:] if ln]
    if len(sources) != 28:
        fail(f"sources.tsv has {len(sources)} rows")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    rows = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != 28:
        fail(f"index has {len(rows)} rows, expected 28")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if len(on_disk) != 28:
        fail(f"{sample_dir} holds {len(on_disk)} files, expected 28")
    jobs = []
    for (rel, size, sha, session, label, split), row in zip(sources, rows):
        if row["source_path"] != rel:
            fail(f"index order mismatch: {row['source_path']} vs {rel}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                  "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                  "session": session, "activity_label": label, "split": split, "source_sha256": sha}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r}, expected {v!r}")
        src = Path(a.downloads) / rel
        if src.stat().st_size != int(size):
            fail(f"{src}: size mismatch")
        jobs.append((str(src), str(data_root / row["sample_path"])))
    with multiprocessing.Pool(a.workers) as pool:
        results = pool.map(rederive, jobs, chunksize=1)
    total_bytes = 0
    for row, res, rec in zip(rows, results, stats["recordings"]):
        rel = row["source_path"]
        if rec["rel"] != rel:
            fail(f"stats order mismatch at {rel}")
        checks = {
            "sample_size_bytes": res["bytes"], "value_count": res["bytes"],
            "packet_count": res["packets"], "sha256": res["sha256"],
            "min": res["min"], "max": res["max"],
            "rejected_line_count": res["data_lines"] - res["packets"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r}, re-derived {v!r}")
        if row["shape"] != [res["packets"], 128]:
            fail(f"{rel}: shape {row['shape']}")
        if rec["data_lines"] != res["data_lines"]:
            fail(f"{rel}: stats data_lines {rec['data_lines']} vs {res['data_lines']}")
        frac = (res["data_lines"] - res["packets"]) / res["data_lines"]
        if frac > MAX_REJECT_FRACTION:
            fail(f"{rel}: reject fraction {frac:.4%}")
        if res["packets"] < 10000:
            fail(f"{rel}: only {res['packets']} packets")
        if res["distinct"] < 32 or res["max"] - res["min"] < 32:
            fail(f"{rel}: degenerate value set distinct={res['distinct']} range=[{res['min']},{res['max']}]")
        if res["top_value_fraction"] > 0.5:
            fail(f"{rel}: one value covers {res['top_value_fraction']:.2%} of bytes")
        if res["guard_zero_fraction"] < 0.99:
            fail(f"{rel}: null/guard positions not structurally zero ({res['guard_zero_fraction']:.4f})")
        if res["data_zero_fraction"] > 0.5:
            fail(f"{rel}: data subcarriers mostly zero ({res['data_zero_fraction']:.4f})")
        total_bytes += res["bytes"]
        print(f"ok {rel} packets={res['packets']} rejected={res['data_lines'] - res['packets']} ({frac:.4%}) "
              f"range=[{res['min']},{res['max']}] distinct={res['distinct']} top={res['top_value_fraction']:.3f} "
              f"guard0={res['guard_zero_fraction']:.4f} data0={res['data_zero_fraction']:.4f}")
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        fail("duplicate samples")
    if stats["total_size_bytes"] != total_bytes or stats["sample_count"] != 28:
        fail("ingest_stats totals disagree")
    if total_bytes > 1_000_000_000:
        fail(f"total {total_bytes} exceeds 1 GB")
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != 28 or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized 28/{total_bytes}")
    print(f"verify ok samples=28 total_size_bytes={total_bytes} packets={total_bytes // 128}")


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
