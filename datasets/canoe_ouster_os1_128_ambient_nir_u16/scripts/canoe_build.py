#!/usr/bin/env python3
"""Build-side tool for the CANOE Ouster OS1-128 ambient recipe.

Subcommands:
  check-download DOWNLOAD_DIR  validate every pinned lidar .bin (exact size,
                               MD5 ETag, column-511 timestamp equal to the
                               file name); invalid files are deleted, exit 1
                               if any. Full layout checks are reported.
  build DATA_ROOT              check the stored layout of every pinned scan,
                               emit its 131,072 ambient values (byte offset 36
                               of each 38-byte record) as one raw little-endian
                               uint16 sample in stored point order, write the
                               sample index and ingest stats.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_common as cc  # noqa: E402

TS_FMT = f"<{cc.OFF_TIMESTAMP}xQ{cc.RECORD_SIZE - cc.OFF_TIMESTAMP - 8}x"
XYZ_FMT = f"<ddd{cc.RECORD_SIZE - 24}x"


class LayoutError(Exception):
    pass


def column_timestamps(data: bytes) -> list[int]:
    return [t for (t,) in struct.iter_unpack(TS_FMT, data)]


def check_layout(data: bytes, name_ts: int) -> None:
    """Raise LayoutError unless the scan has the documented staggered beam-major layout."""
    if len(data) != cc.FILE_SIZE:
        raise LayoutError(f"size {len(data)} != {cc.FILE_SIZE}")
    ts = column_timestamps(data)
    row0 = ts[:cc.COLS]
    if any(row0[c + 1] <= row0[c] for c in range(cc.COLS - 1)):
        raise LayoutError("row 0 column timestamps not strictly increasing")
    span = row0[-1] - row0[0]
    if not cc.REV_SPAN_MIN_US <= span <= cc.REV_SPAN_MAX_US:
        raise LayoutError(f"revolution span {span} us outside [{cc.REV_SPAN_MIN_US}, {cc.REV_SPAN_MAX_US}]")
    if row0[cc.NAME_COLUMN] != name_ts:
        raise LayoutError(f"column {cc.NAME_COLUMN} timestamp {row0[cc.NAME_COLUMN]} != file name {name_ts}")
    for r in range(1, cc.ROWS):
        if ts[r * cc.COLS:(r + 1) * cc.COLS] != row0:
            raise LayoutError(f"row {r} timestamps differ from row 0 (not staggered beam-major)")


def extract_ambient(data: bytes) -> bytes:
    """Little-endian uint16 ambient values in stored point order (byte slicing)."""
    out = bytearray(cc.SAMPLE_BYTES)
    out[0::2] = data[cc.OFF_AMBIENT::cc.RECORD_SIZE]
    out[1::2] = data[cc.OFF_AMBIENT + 1::cc.RECORD_SIZE]
    return bytes(out)


def u16_values(payload: bytes) -> array:
    a = array("H")
    a.frombytes(payload)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def scan_stats(payload: bytes) -> dict:
    vals = u16_values(payload)
    n = len(vals)
    tally = Counter(vals)
    modal, modal_count = max(tally.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": min(vals),
        "max": max(vals),
        "mean": round(sum(vals) / n, 4),
        "distinct_values": len(tally),
        "modal_value": modal,
        "modal_fraction": round(modal_count / n, 6),
        "zero_fraction": round(tally.get(0, 0) / n, 6),
        "saturated_fraction": round(tally.get(65535, 0) / n, 6),
    }


def no_return_fraction(data: bytes) -> float:
    zero = sum(1 for x, y, z in struct.iter_unpack(XYZ_FMT, data) if x == 0.0 and y == 0.0 and z == 0.0)
    return zero / cc.POINTS


def check_download(download_dir: Path) -> int:
    pins = cc.load_pins()
    bad = missing = layout_warn = 0
    total = 0
    for pin in pins:
        p = cc.local_bin(download_dir, pin)
        if not p.exists():
            missing += 1
            print(f"missing {p}")
            continue
        data = p.read_bytes()
        reason = None
        if len(data) != cc.FILE_SIZE:
            reason = f"size {len(data)} != {cc.FILE_SIZE}"
        elif hashlib.md5(data).hexdigest() != pin["md5"]:
            reason = "md5 mismatch"
        else:
            (t511,) = struct.unpack_from("<Q", data, cc.NAME_COLUMN * cc.RECORD_SIZE + cc.OFF_TIMESTAMP)
            if t511 != pin["timestamp_us"]:
                reason = f"column-511 timestamp {t511} != file name (not a CANOE lidar record array)"
        if reason:
            bad += 1
            print(f"INVALID {p}: {reason}; removed")
            p.unlink()
            continue
        try:
            check_layout(data, pin["timestamp_us"])
        except LayoutError as e:  # payload is the pinned object; build decides
            layout_warn += 1
            print(f"WARNING layout {pin['key']}: {e}")
        total += len(data)
    print(f"check_download scans={len(pins)} valid={len(pins) - bad - missing} invalid={bad} "
          f"missing={missing} layout_warnings={layout_warn} bytes={total}")
    return 1 if (bad or missing) else 0


def build(data_root: Path) -> int:
    pins = cc.load_pins()
    download_dir = data_root / "downloads" / cc.DATASET_ID
    out_dir = data_root / "samples" / cc.DATASET_ID / cc.SERIES_ID
    index_dir = data_root / "index" / cc.DATASET_ID
    filtered_dir = data_root / "filtered" / cc.DATASET_ID
    tmp_dir = out_dir.with_name(out_dir.name + ".tmp")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    skipped = []
    seen_payload: dict[str, str] = {}
    per_seq: dict[str, dict] = {}
    for i, pin in enumerate(pins):
        p = cc.local_bin(download_dir, pin)
        if not p.exists():
            raise SystemExit(f"FATAL: missing {p}; run download.sh first")
        data = p.read_bytes()
        if len(data) != pin["size_bytes"] or hashlib.md5(data).hexdigest() != pin["md5"]:
            raise SystemExit(f"FATAL: {p} does not match its pinned size/MD5")
        try:
            check_layout(data, pin["timestamp_us"])
        except LayoutError as e:
            raise SystemExit(f"FATAL: {pin['key']}: {e}")
        payload = extract_ambient(data)
        st = scan_stats(payload)
        if st["distinct_values"] < cc.MIN_DISTINCT or st["modal_fraction"] > cc.MAX_MODAL_FRACTION:
            skipped.append({"key": pin["key"], "distinct_values": st["distinct_values"],
                            "modal_value": st["modal_value"], "modal_fraction": st["modal_fraction"]})
            print(f"skip degenerate {pin['key']} distinct={st['distinct_values']} modal_fraction={st['modal_fraction']}")
            continue
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payload:
            raise SystemExit(f"FATAL: {pin['key']} payload duplicates {seen_payload[digest]}")
        seen_payload[digest] = pin["key"]
        name = cc.sample_name(pin)
        (tmp_dir / name).write_bytes(payload)
        nr = no_return_fraction(data)
        s = per_seq.setdefault(pin["sequence"], {"scans": 0, "mean": 0.0, "min": 65535, "max": 0,
                                                  "no_return": 0.0, "distinct": 0})
        s["scans"] += 1
        s["mean"] += st["mean"]
        s["min"] = min(s["min"], st["min"])
        s["max"] = max(s["max"], st["max"])
        s["no_return"] += nr
        s["distinct"] += st["distinct_values"]
        rows.append({
            "dataset_id": cc.DATASET_ID,
            "series_id": cc.SERIES_ID,
            "sample_path": f"samples/{cc.DATASET_ID}/{cc.SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": cc.POINTS,
            "sample_shape": [cc.ROWS, cc.COLS],
            "sample_axes": ["beam_row", "measurement_column"],
            "sequence": pin["sequence"],
            "source_key": pin["key"],
            "source_url": cc.BUCKET_URL + pin["key"],
            "source_md5": pin["md5"],
            "source_sha256": hashlib.sha256(data).hexdigest(),
            "timestamp_us": pin["timestamp_us"],
            **st,
            "sha256": digest,
        })
        if (i + 1) % 50 == 0:
            print(f"decoded {i + 1}/{len(pins)}")

    if len(skipped) > cc.MAX_SKIP_FRACTION * len(pins):
        raise SystemExit(f"FATAL: {len(skipped)} degenerate scans exceed {cc.MAX_SKIP_FRACTION:.0%} of {len(pins)}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.rename(out_dir)
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    seq_summary = {
        k: {"scans": v["scans"],
            "mean_ambient": round(v["mean"] / v["scans"], 2),
            "min_ambient": v["min"],
            "max_ambient": v["max"],
            "mean_distinct_values": round(v["distinct"] / v["scans"], 1),
            "mean_no_return_fraction": round(v["no_return"] / v["scans"], 4)}
        for k, v in sorted(per_seq.items())
    }
    stats = {
        "dataset_id": cc.DATASET_ID,
        "series_id": cc.SERIES_ID,
        "pinned_scans": len(pins),
        "emitted_samples": len(rows),
        "skipped_degenerate": skipped,
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "per_sequence": seq_summary,
        "aggregate_sha256": hashlib.sha256("".join(f"{Path(r['sample_path']).name}\t{r['sha256']}\n" for r in rows).encode()).hexdigest(),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps(stats, indent=1))
    print(f"build samples={len(rows)} skipped={len(skipped)} bytes={stats['total_bytes']}")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("check-download", "build"):
        print(__doc__)
        return 2
    if sys.argv[1] == "check-download":
        return check_download(Path(sys.argv[2]))
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    sys.exit(main())
