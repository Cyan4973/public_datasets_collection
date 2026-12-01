#!/usr/bin/env python3
"""Build channel-major int16 MMG samples from local mmgdb 1.0.0 downloads.

One sample = one complete recording: the WFDB format-16 .dat holds frames of
nsig interleaved little-endian int16 codes; the sample is the same codes
reordered channel-major, i.e. a [nsig, frames] array written row by row
(channel 0 frames 0..N-1, then channel 1, ...), in header signal order.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mmg_common as common  # noqa: E402

MIN_DISTINCT = 32
MIN_CHANGE_FRACTION = 0.05
MAX_RAIL_FRACTION = 0.5
MAX_DEGENERATE_CHANNEL_FRACTION = 0.10
LOW_GAIN_CODES_PER_PT = 100.0


def signed16(value: int) -> int:
    return ((value + 32768) & 0xFFFF) - 32768


def channel_stats(values: array) -> dict:
    n = len(values)
    changes = 0
    previous = values[0]
    for value in values:
        if value != previous:
            changes += 1
        previous = value
    invalid = values.count(-32768)
    pos = values.count(32767)
    neg = values.count(-32767)
    distinct = len(set(values))
    degenerate = (
        distinct < MIN_DISTINCT
        or changes < MIN_CHANGE_FRACTION * (n - 1)
        or (invalid + pos + neg) > MAX_RAIL_FRACTION * n
    )
    return {
        "min": min(values),
        "max": max(values),
        "distinct": distinct,
        "changes": changes,
        "invalid": invalid,
        "pos_full_scale": pos,
        "neg_full_scale": neg,
        "checksum": signed16(sum(values)),
        "degenerate": degenerate,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True, type=Path)
    args = parser.parse_args()
    data_root: Path = args.data_root
    download_dir = data_root / "downloads" / common.DATASET_ID
    sample_dir = data_root / "samples" / common.DATASET_ID / common.SERIES_ID
    index_dir = data_root / "index" / common.DATASET_ID
    filtered_dir = data_root / "filtered" / common.DATASET_ID

    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    records = common.read_records(download_dir / "RECORDS")
    if [item["record"] for item in inventory["records"]] != records:
        raise SystemExit("download_inventory.json does not match RECORDS; re-run download.sh")

    sample_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*"):
        stale.unlink()

    rows = []
    stats_out = []
    seen_hashes: dict[str, str] = {}
    total_values = total_bytes = 0
    for record in records:
        header = common.parse_header(download_dir / f"{record}.hea", record)
        nsig, frames = header["nsig"], header["frames"]
        raw = (download_dir / f"{record}.dat").read_bytes()
        if len(raw) != nsig * frames * 2:
            raise SystemExit(f"{record}: .dat size {len(raw)} != {nsig}*{frames}*2")
        interleaved = array("h")
        interleaved.frombytes(raw)
        if sys.byteorder == "big":
            interleaved.byteswap()
        out = array("h")
        channels = []
        for c, signal in enumerate(header["signals"]):
            values = interleaved[c::nsig]
            if len(values) != frames:
                raise SystemExit(f"{record}: channel {c} has {len(values)} values")
            st = channel_stats(values)
            if st["checksum"] != signal["checksum"]:
                raise SystemExit(f"{record} {signal['label']}: checksum {st['checksum']} != header {signal['checksum']}")
            st.update({"label": signal["label"], "gain_codes_per_pT": signal["gain"], "baseline_code": signal["baseline"]})
            channels.append(st)
            out.extend(values)
        degenerate = [ch["label"] for ch in channels if ch["degenerate"]]
        if len(degenerate) > MAX_DEGENERATE_CHANNEL_FRACTION * nsig:
            raise SystemExit(f"{record}: {len(degenerate)}/{nsig} degenerate channels exceed the minority limit: {degenerate}")
        if sys.byteorder == "big":
            out.byteswap()
        payload = out.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hashes:
            raise SystemExit(f"{record}: duplicate of {seen_hashes[digest]}")
        seen_hashes[digest] = record
        target = sample_dir / f"{record}.bin"
        tmp = target.with_suffix(".bin.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, target)
        value_count = nsig * frames
        total_values += value_count
        total_bytes += len(payload)
        rows.append(
            {
                "dataset_id": common.DATASET_ID,
                "series_id": common.SERIES_ID,
                "sample_path": str(target.relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": value_count,
                "record": record,
                "shape": [nsig, frames],
                "sample_axes": ["channel", "time_sample"],
                "sampling_frequency_hz": header["fs"],
                "channel_labels": [ch["label"] for ch in channels],
                "channel_gain_codes_per_pT": [ch["gain_codes_per_pT"] for ch in channels],
                "channel_baseline_codes": [ch["baseline_code"] for ch in channels],
                "min": min(ch["min"] for ch in channels),
                "max": max(ch["max"] for ch in channels),
                "invalid_count": sum(ch["invalid"] for ch in channels),
                "pos_full_scale_count": sum(ch["pos_full_scale"] for ch in channels),
                "neg_full_scale_count": sum(ch["neg_full_scale"] for ch in channels),
                "degenerate_channels": degenerate,
                "low_gain_channels": [ch["label"] for ch in channels if ch["gain_codes_per_pT"] < LOW_GAIN_CODES_PER_PT],
                "sha256": digest,
            }
        )
        stats_out.append({"record": record, "nsig": nsig, "frames": frames, "channels": channels})
        print(f"{record}: nsig={nsig} frames={frames} range={rows[-1]['min']}..{rows[-1]['max']} degenerate={degenerate} low_gain={rows[-1]['low_gain_channels']}")

    if total_values != common.EXPECTED_VALUES and len(records) == common.EXPECTED_RECORDS:
        raise SystemExit(f"total values {total_values} != pinned {common.EXPECTED_VALUES}")
    index_path = index_dir / "samples.jsonl"
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": common.DATASET_ID,
        "series_id": common.SERIES_ID,
        "samples": len(rows),
        "values": total_values,
        "bytes": total_bytes,
        "degenerate_channel_total": sum(len(row["degenerate_channels"]) for row in rows),
        "low_gain_channel_total": sum(len(row["low_gain_channels"]) for row in rows),
        "records": stats_out,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} samples, {total_values} values, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
