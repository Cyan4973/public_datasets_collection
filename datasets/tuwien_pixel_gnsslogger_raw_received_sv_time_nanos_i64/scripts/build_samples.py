#!/usr/bin/env python3
"""Build int64 ReceivedSvTimeNanos samples from range-fetched GnssLogger members.

One sample per gnss_log_*.txt (one phone in one measurement session): the
ReceivedSvTimeNanos column of every qualifying 'Raw' record, in file order,
as raw little-endian int64.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gnss_zip import die, inflate_member, load_table  # noqa: E402

DATASET_ID = "tuwien_pixel_gnsslogger_raw_received_sv_time_nanos_i64"
SERIES_ID = "received_sv_time_nanos_i64"
WEEK_NS = 604800 * 10**9
BDS_GPS_OFFSET_NS = 14 * 10**9
KEEP_CONSTELLATIONS = {1: "gps", 4: "qzss", 5: "beidou", 6: "galileo"}
TOW_MASK = 8 | 16384  # STATE_TOW_DECODED | STATE_TOW_KNOWN
MAX_TRAVEL_NS = 300_000_000  # 0.3 s; genuine values measure 60-135 ms
MAX_DROP_FRACTION = 0.01
MIN_VALUES_PER_LOG = 1000
INT_RE = re.compile(r"^-?\d+$")
REQUIRED = ["TimeNanos", "TimeOffsetNanos", "FullBiasNanos", "BiasNanos", "State",
            "ReceivedSvTimeNanos", "ConstellationType", "Svid"]
DEVICE = {"Pixel_7pro": ("Model: Pixel 7 Pro", "GNSS Hardware Model Name: Broadcom, BCM4776"),
          "Pixel_9a": ("Model: Pixel 9a", "GNSS Hardware Model Name: S.LSI")}


def iter_lines(blocks):
    rest = b""
    for block in blocks:
        buf = rest + block
        lines = buf.split(b"\n")
        rest = lines.pop()
        for line in lines:
            yield line.rstrip(b"\r").decode("utf-8")
    if rest:
        yield rest.rstrip(b"\r").decode("utf-8")


def parse_float(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


def detect_device(version_line: str) -> str | None:
    """Return the device key whose model and chipset strings both occur in the header."""
    hits = [k for k, (model, hw) in DEVICE.items() if model in version_line and hw in version_line]
    return hits[0] if len(hits) == 1 else None


def extract(lines, member: str) -> tuple[array.array, dict]:
    version_line = ""
    col = None
    ncols = 0
    values = array.array("q")
    stats = collections.Counter()
    per_const = collections.Counter()
    epochs = set()
    for line in lines:
        if line.startswith("#"):
            if line.startswith("# Version:"):
                version_line = line[2:]
            elif line.startswith("# Raw,"):
                header = line[2:].split(",")
                col = {name: i for i, name in enumerate(header)}
                ncols = len(header)
                missing = [k for k in REQUIRED if k not in col]
                if missing:
                    die(f"{member}: Raw header lacks {missing}")
            continue
        if not line.startswith("Raw,"):
            continue
        if col is None:
            die(f"{member}: Raw record before '# Raw' header")
        stats["raw_rows"] += 1
        f = line.split(",")
        if len(f) != ncols:
            stats["malformed_rows"] += 1
            continue
        ct_s, st_s = f[col["ConstellationType"]], f[col["State"]]
        if not INT_RE.match(ct_s) or not INT_RE.match(st_s):
            stats["malformed_rows"] += 1
            continue
        ct, st = int(ct_s), int(st_s)
        if ct not in KEEP_CONSTELLATIONS:
            stats["other_constellation_rows"] += 1
            continue
        if not st & TOW_MASK:
            stats["tow_unknown_rows"] += 1
            continue
        stats["candidate_rows"] += 1
        v_s = f[col["ReceivedSvTimeNanos"]]
        if not INT_RE.match(v_s):
            stats["dropped_non_integer"] += 1
            continue
        v = int(v_s)
        if not 0 <= v < WEEK_NS:
            stats["dropped_out_of_week"] += 1
            continue
        tn_s, fb_s = f[col["TimeNanos"]], f[col["FullBiasNanos"]]
        bb = parse_float(f[col["BiasNanos"]])
        to = parse_float(f[col["TimeOffsetNanos"]])
        if not INT_RE.match(tn_s) or not INT_RE.match(fb_s) or bb is None or to is None:
            stats["dropped_no_receiver_clock"] += 1
            continue
        t_rx = int(tn_s) - int(fb_s) + round(to - bb)
        if ct == 5:
            t_rx -= BDS_GPS_OFFSET_NS
        travel = (t_rx - v) % WEEK_NS
        if not 0 < travel < MAX_TRAVEL_NS:
            stats["dropped_implausible_travel_time"] += 1
            continue
        values.append(v)
        per_const[KEEP_CONSTELLATIONS[ct]] += 1
        epochs.add(tn_s)
    device = detect_device(version_line)
    if device is None:
        die(f"{member}: device line {version_line!r} matches neither Pixel 7 Pro/BCM4776 nor Pixel 9a/S.LSI")
    if "Version: v3.1.1.1" not in version_line:
        die(f"{member}: unexpected GnssLogger version {version_line!r}")
    dropped = sum(n for k, n in stats.items() if k.startswith("dropped_"))
    if stats["candidate_rows"] == 0 or dropped > MAX_DROP_FRACTION * stats["candidate_rows"]:
        die(f"{member}: dropped {dropped} of {stats['candidate_rows']} candidate rows")
    if len(values) < MIN_VALUES_PER_LOG:
        die(f"{member}: only {len(values)} values")
    info = {"device": device, "version_line": version_line, "stats": dict(stats), "constellation_counts": dict(per_const),
            "epoch_count": len(epochs), "dropped_rows": dropped}
    return values, info


def sample_name(member: str) -> tuple[str, str, str]:
    parts = member.split("/")
    dd, mm, yyyy = parts[1].split("_")
    return f"{yyyy}-{mm}-{dd}", parts[2], parts[3]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--members-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    table = load_table(a.table)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = root / "filtered" / DATASET_ID
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    totals = collections.Counter()
    seen_devices: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for member in sorted(table):
        meta = table[member]
        date, dataset, phone = sample_name(member)
        local = Path(a.members_dir) / f"{date}_{dataset}_{phone}.zipmember"
        if not local.is_file():
            die(f"missing {local}; run download.sh")
        raw = local.read_bytes()
        values, info = extract(iter_lines(inflate_member(raw, member, meta)), member)
        # The deposit swaps the Pixel_7pro/Pixel_9a directories in two sessions
        # (dataset_10, dataset_23); the log's own '# Version:' header is
        # authoritative, so the sample is named after the device it records.
        device = info["device"]
        seen_devices[(date, dataset)].append(device)
        if device != phone:
            totals["device_dir_mismatch"] += 1
            print(f"note {member}: directory {phone} but header says {device}; naming by header")
        if sys.byteorder != "little":
            values.byteswap()
        payload = values.tobytes()
        name = f"{date}_{dataset}_{device.lower()}.bin"
        path = out_dir / name
        path.write_bytes(payload)
        vals = values if sys.byteorder == "little" else array.array("q", payload)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(root)),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(values),
            "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_member": member, "session_date": date, "session": dataset, "device": device, "device_dir": phone,
            "device_line": info["version_line"], "epoch_count": info["epoch_count"],
            "constellation_counts": info["constellation_counts"], "row_stats": info["stats"],
        }
        rows.append(row)
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["dropped_rows"] += info["dropped_rows"]
        totals["candidate_rows"] += info["stats"]["candidate_rows"]
        totals["raw_rows"] += info["stats"]["raw_rows"]
        print(f"sample {name} values={len(values)} epochs={info['epoch_count']} "
              f"const={info['constellation_counts']} dropped={info['dropped_rows']}")
    for key, devs in sorted(seen_devices.items()):
        if sorted(devs) != sorted(DEVICE):
            die(f"session {key}: devices {devs}, expected one log per phone")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    summary = {"samples": len(rows), "total_values": totals["values"], "total_bytes": totals["bytes"],
               "raw_rows": totals["raw_rows"], "candidate_rows": totals["candidate_rows"],
               "dropped_rows": totals["dropped_rows"],
               "device_dir_mismatches": totals["device_dir_mismatch"], "min_values": counts[0], "median_values": median,
               "max_values": counts[-1]}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("summary " + json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
