#!/usr/bin/env python3
"""Build Home HAR ESP32-C6 CSI int8 samples from the pinned local CSV files.

One sample per CSV recording: the 128 signed 8-bit values of the `data`
column (ESP-IDF wifi_csi_info_t buf, [I0,Q0,...,I63,Q63]) of every valid
CSI_DATA row, in file order, packet-major (packets x 128).

Row validity (rows failing any rule are counted and skipped, never repaired):
  * the physical line parses as exactly 15 CSV fields (csv module, strict)
  * type == CSI_DATA, len == 128
  * seq and local_timestamp are unsigned decimal integers and equal
  * mac is a colon-separated 6-octet lowercase hex address
  * rssi, rate, noise_floor, fft_gain, agc_gain, channel, sig_len, rx_state,
    first_word are decimal integers
  * data is "[v0,...,v127]": exactly 128 decimal integers, each in [-128, 127]
A recording whose rejected-line fraction exceeds MAX_REJECT_FRACTION fails
the build. Pure standard library.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing
import os
import re
import sys
from pathlib import Path

DATASET_ID = "hf_homehar_esp32c6_wifi_csi_i8"
SERIES_ID = "homehar_esp32c6_csi_iq_i8"
HEADER = "type,seq,mac,rssi,rate,noise_floor,fft_gain,agc_gain,channel,local_timestamp,sig_len,rx_state,len,first_word,data"
VALUES_PER_PACKET = 128
MAX_REJECT_FRACTION = 0.05
GUARD_POSITIONS = tuple(range(0, 8)) + (64, 65) + tuple(range(122, 128))

INT_RE = re.compile(r"-?[0-9]+")
UINT_RE = re.compile(r"[0-9]+")
MAC_RE = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
DATA_RE = re.compile(r"\[(-?[0-9]{1,3}(?:,-?[0-9]{1,3}){127})\]")
INT_FIELDS = (3, 4, 5, 6, 7, 8, 10, 11, 13)


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows.append(row)
    if len(rows) != 28:
        raise SystemExit(f"sources.tsv lists {len(rows)} recordings, expected 28")
    return rows


def sample_name(rel: str) -> str:
    session, fname = rel.split("/")
    return f"{session}__{fname[:-4]}.bin"


def classify(line: str) -> tuple[str, bytes | None]:
    try:
        fields = next(csv.reader([line], strict=True))
    except (csv.Error, StopIteration):
        return "csv_error", None
    if len(fields) != 15:
        return "field_count", None
    if fields[0] != "CSI_DATA":
        return "type", None
    if fields[12] != "128":
        return "len", None
    if not (UINT_RE.fullmatch(fields[1]) and UINT_RE.fullmatch(fields[9])):
        return "timestamp_syntax", None
    if fields[1] != fields[9]:
        return "seq_timestamp_mismatch", None
    if not MAC_RE.fullmatch(fields[2]):
        return "mac", None
    for k in INT_FIELDS:
        if not INT_RE.fullmatch(fields[k]):
            return "metadata_int", None
    m = DATA_RE.fullmatch(fields[14])
    if not m:
        return "data_syntax", None
    values = [int(tok) for tok in m.group(1).split(",")]
    if len(values) != VALUES_PER_PACKET:
        return "data_count", None
    if min(values) < -128 or max(values) > 127:
        return "data_range", None
    return "ok", bytes(v & 0xFF for v in values)


def build_one(args: tuple[str, str, str]) -> dict:
    src, out, rel = args
    raw = Path(src).read_bytes()
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    header = lines[0].rstrip(b"\r").decode("ascii", errors="strict")
    if header != HEADER:
        raise RuntimeError(f"{rel}: unexpected header {header!r}")
    payload = bytearray()
    reasons: dict[str, int] = {}
    data_lines = 0
    guard_nonzero_packets = 0
    for bline in lines[1:]:
        bline = bline.rstrip(b"\r")
        if not bline:
            continue
        data_lines += 1
        try:
            line = bline.decode("ascii")
        except UnicodeDecodeError:
            reasons["non_ascii"] = reasons.get("non_ascii", 0) + 1
            continue
        status, packet = classify(line)
        if status != "ok":
            reasons[status] = reasons.get(status, 0) + 1
            continue
        if any(packet[i] for i in GUARD_POSITIONS):
            guard_nonzero_packets += 1
        payload += packet
    packets = len(payload) // VALUES_PER_PACKET
    rejected = data_lines - packets
    frac = rejected / data_lines if data_lines else 1.0
    if frac > MAX_REJECT_FRACTION:
        raise RuntimeError(f"{rel}: rejected {rejected}/{data_lines} lines ({frac:.4%}) > {MAX_REJECT_FRACTION:.0%}: {reasons}")
    if packets < 1000:
        raise RuntimeError(f"{rel}: only {packets} valid packets")
    tmp = Path(out + ".part")
    tmp.write_bytes(payload)
    os.replace(tmp, out)
    signed = [b - 256 if b > 127 else b for b in set(payload)]
    return {
        "rel": rel,
        "data_lines": data_lines,
        "packets": packets,
        "rejected_lines": rejected,
        "reject_fraction": round(frac, 6),
        "reject_reasons": dict(sorted(reasons.items())),
        "guard_nonzero_packets": guard_nonzero_packets,
        "min": min(signed),
        "max": max(signed),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    data_root = Path(a.data_root)
    downloads = Path(a.downloads)
    sources = read_sources(Path(a.sources))
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    expected_names = {sample_name(s["path"]) for s in sources}
    for stale in sample_dir.glob("*"):
        if stale.name not in expected_names:
            stale.unlink()
    jobs = []
    for s in sources:
        src = downloads / s["path"]
        if not src.is_file() or src.stat().st_size != int(s["size_bytes"]):
            raise SystemExit(f"missing or wrong-size local file {src}; run download.sh")
        jobs.append((str(src), str(sample_dir / sample_name(s["path"])), s["path"]))
    with multiprocessing.Pool(a.workers) as pool:
        results = pool.map(build_one, jobs, chunksize=1)
    by_rel = {r["rel"]: r for r in results}
    rows = []
    for s in sources:
        r = by_rel[s["path"]]
        rel_sample = (sample_dir / sample_name(s["path"])).relative_to(data_root).as_posix()
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel_sample,
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": r["bytes"],
            "value_count": r["bytes"],
            "shape": [r["packets"], VALUES_PER_PACKET],
            "axes": ["packet", "csi_buf_index_i_q_interleaved"],
            "source_path": s["path"],
            "source_sha256": s["sha256"],
            "session": s["session"],
            "activity_label": s["activity_label"],
            "split": s["split"],
            "packet_count": r["packets"],
            "rejected_line_count": r["rejected_lines"],
            "min": r["min"],
            "max": r["max"],
            "sha256": r["sha256"],
        })
        print(f"sample {rel_sample} packets={r['packets']} rejected={r['rejected_lines']} "
              f"({r['reject_fraction']:.4%}) reasons={r['reject_reasons']} range=[{r['min']},{r['max']}]")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["bytes"] for r in results)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total,
        "total_packets": sum(r["packets"] for r in results),
        "total_rejected_lines": sum(r["rejected_lines"] for r in results),
        "max_reject_fraction": MAX_REJECT_FRACTION,
        "recordings": [by_rel[s["path"]] for s in sources],
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} bytes exceeds 1,000,000,000")
    print(f"samples={len(rows)} total_size_bytes={total} packets={stats['total_packets']} "
          f"rejected_lines={stats['total_rejected_lines']}")


if __name__ == "__main__":
    sys.exit(main())
