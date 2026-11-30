#!/usr/bin/env python3
"""UAV-SEAD PX4 ULog -> actuator_controls_0 control[0..3] float32 samples.

Subcommands:
  select    build the pinned file selection from saved HF tree-API pages
  build     decode the downloaded .ulg files into per-flight samples + index
  selftest  round-trip the ULog decoder on synthetic logs (no network, no data)

Pure standard library. The decoder reads ULog definitions ('F' formats,
'A' subscriptions) dynamically, so the control[] offset is derived from the
format string instead of being hard-coded (older PX4 releases omit
timestamp_sample, and the legacy topic name is 'actuator_controls').
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "hf_uavsead_px4_actuator_controls_f32"
HF_REPO = "jzx5496/uav-flight-anomaly-dataset"
HF_REVISION = "b82785102cd780dc3b36e7d9053c2560fa606b09"
ULOG_MAGIC = b"ULog\x01\x12\x35"
SYNC_MAGIC = bytes([0x2F, 0x73, 0x13, 0x20, 0x25, 0x0C, 0xBB, 0x12])

TOPIC_NAMES = ("actuator_controls_0", "actuator_controls")
CHANNELS = (
    ("px4_actuator_roll_torque_f32", 0),
    ("px4_actuator_pitch_torque_f32", 1),
    ("px4_actuator_yaw_torque_f32", 2),
    ("px4_actuator_thrust_f32", 3),
)
MIN_RECORDS = 1000
MIN_PARSED_FRACTION = 0.90
# full-rate rate-controller logging only: reject flights whose median
# actuator_controls timestamp step exceeds 10 ms (< 100 Hz; the ~10 Hz
# low-rate logger profile is a different temporal regime)
MAX_MEDIAN_INTERVAL_US = 10000
# disarmed ground logs: thrust never reaches 0.01 (values +/-0.0 or denormal-tiny)
MIN_THRUST_MAX = 0.01

# selection parameters (documented in manifest/README)
SELECT_MIN_BYTES = 1_000_000
SELECT_COUNT = 400
SAFE_PATH = re.compile(r"ulg_files/[A-Za-z0-9_./-]+\.ulg")

TYPE_SIZES = {
    "int8_t": 1, "uint8_t": 1, "bool": 1, "char": 1,
    "int16_t": 2, "uint16_t": 2,
    "int32_t": 4, "uint32_t": 4, "float": 4,
    "int64_t": 8, "uint64_t": 8, "double": 8,
}
KNOWN_TYPES = set(b"FIMPQABDLCOSR")  # ULog v1 message types


# ---------------------------------------------------------------- selection
def cmd_select(args: argparse.Namespace) -> int:
    pages = sorted(Path(args.pages_dir).glob("page_*.json"), key=lambda p: int(p.stem.split("_")[1]))
    if not pages:
        raise SystemExit("no tree pages found")
    items = []
    for page in pages:
        items.extend(json.loads(page.read_text()))
    ulg = [x for x in items if x.get("type") == "file" and x["path"].endswith(".ulg")]
    stats = {"tree_entries": len(items), "ulg_files": len(ulg), "ulg_bytes": sum(x["size"] for x in ulg)}
    lfs = [x for x in ulg if "lfs" in x]
    stats["ulg_non_lfs_small"] = len(ulg) - len(lfs)
    first_by_oid: dict[str, dict] = {}
    for x in sorted(lfs, key=lambda x: x["path"]):
        first_by_oid.setdefault(x["lfs"]["oid"], x)
    stats["ulg_duplicate_content_dropped"] = len(lfs) - len(first_by_oid)
    unique = list(first_by_oid.values())
    unsafe = [x for x in unique if not SAFE_PATH.fullmatch(x["path"])]
    stats["ulg_non_ascii_path_dropped"] = len(unsafe)
    small = [x for x in unique if SAFE_PATH.fullmatch(x["path"]) and x["size"] < SELECT_MIN_BYTES]
    stats["ulg_below_min_bytes_dropped"] = len(small)
    eligible = sorted(
        (x for x in unique if SAFE_PATH.fullmatch(x["path"]) and x["size"] >= SELECT_MIN_BYTES),
        key=lambda x: (x["size"], x["path"]),
    )
    n = len(eligible)
    stats["eligible"] = n
    stats["eligible_bytes"] = sum(x["size"] for x in eligible)
    idx = sorted({round(i * (n - 1) / (SELECT_COUNT - 1)) for i in range(SELECT_COUNT)})
    chosen = sorted((eligible[i] for i in idx), key=lambda x: x["path"])
    stats["selected"] = len(chosen)
    stats["selected_bytes"] = sum(x["size"] for x in chosen)
    out = Path(args.out)
    with out.open("w") as fh:
        fh.write("flight_key\trepo_path\tsize_bytes\tsha256\turl\n")
        for x in chosen:
            key = x["path"][len("ulg_files/"):-len(".ulg")].replace("/", "__")
            url = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{HF_REVISION}/{x['path']}"
            fh.write(f"{key}\t{x['path']}\t{x['size']}\t{x['lfs']['oid']}\t{url}\n")
    print(json.dumps(stats, indent=1))
    if args.stats:
        Path(args.stats).write_text(json.dumps(stats, indent=1) + "\n")
    return 0


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


# ---------------------------------------------------------------- decoder
def format_size(fmt: str, formats: dict[str, str], depth: int = 0) -> int:
    if depth > 8:
        raise ValueError("format nesting too deep")
    total = 0
    for field in fmt.split(";"):
        field = field.strip()
        if not field:
            continue
        ftype, _name = field.rsplit(" ", 1)
        count = 1
        m = re.fullmatch(r"(.+)\[(\d+)\]", ftype)
        if m:
            ftype, count = m.group(1), int(m.group(2))
        if ftype in TYPE_SIZES:
            size = TYPE_SIZES[ftype]
        elif ftype in formats:
            size = format_size(formats[ftype], formats, depth + 1)
        else:
            raise ValueError(f"unknown ULog type {ftype!r}")
        total += size * count
    return total


def control_offset(fmt: str, formats: dict[str, str]) -> tuple[int, int, int]:
    """Return (byte offset of control[0], array length, logged payload size)."""
    offset = 0
    found = None
    fields = [f.strip() for f in fmt.split(";") if f.strip()]
    for field in fields:
        ftype, name = field.rsplit(" ", 1)
        count = 1
        m = re.fullmatch(r"(.+)\[(\d+)\]", ftype)
        if m:
            ftype, count = m.group(1), int(m.group(2))
        if ftype in TYPE_SIZES:
            size = TYPE_SIZES[ftype]
        else:
            size = format_size(formats[ftype], formats)
        if name == "control":
            if ftype != "float" or count < 4:
                raise ValueError(f"control field has unexpected type {field!r}")
            found = (offset, count)
        offset += size * count
    if found is None:
        raise ValueError("format has no 'control' field")
    # trailing _padding fields are not written to the log
    logged = offset
    for field in reversed(fields):
        ftype, name = field.rsplit(" ", 1)
        if not name.startswith("_padding"):
            break
        m = re.fullmatch(r"(.+)\[(\d+)\]", ftype)
        logged -= TYPE_SIZES[m.group(1) if m else ftype] * (int(m.group(2)) if m else 1)
    return found[0], found[1], logged


def field_offset(fmt: str, formats: dict[str, str], want: str) -> tuple[int, str]:
    """Return (byte offset, type) of the scalar field named `want`."""
    offset = 0
    for field in (f.strip() for f in fmt.split(";")):
        if not field:
            continue
        ftype, name = field.rsplit(" ", 1)
        count = 1
        m = re.fullmatch(r"(.+)\[(\d+)\]", ftype)
        if m:
            ftype, count = m.group(1), int(m.group(2))
        if name == want:
            return offset, ftype
        size = TYPE_SIZES[ftype] if ftype in TYPE_SIZES else format_size(formats[ftype], formats)
        offset += size * count
    raise ValueError(f"format has no {want!r} field")


def median_interval(ts: list[int]) -> float | None:
    if len(ts) < 2:
        return None
    d = sorted(b - a for a, b in zip(ts, ts[1:]))
    n = len(d)
    return (d[n // 2] + d[(n - 1) // 2]) / 2


def decode_controls(blob: bytes) -> dict:
    """Decode a complete ULog file; return control[0..3] channel bytes + stats."""
    if blob[:7] != ULOG_MAGIC:
        raise ValueError("bad ULog magic")
    version = blob[7]
    end = len(blob)
    pos = 16
    formats: dict[str, str] = {}
    subs: dict[int, tuple[str, int]] = {}
    target_ids: dict[int, str] = {}
    chans = [bytearray() for _ in range(4)]
    records = 0
    stop_reason = "eof"
    appended = 0
    size_mismatch = 0
    layout = None
    ts_off = None
    timestamps: list[int] = []
    topic_seen = None
    while pos + 3 <= end:
        size, mtype = struct.unpack_from("<HB", blob, pos)
        if mtype not in KNOWN_TYPES:
            stop_reason = f"unknown_type_0x{mtype:02x}"
            break
        if pos + 3 + size > end:
            stop_reason = "truncated_tail"
            break
        body = blob[pos + 3: pos + 3 + size]
        if mtype == 0x42:  # 'B' flag bits
            if size >= 40:
                incompat = body[8:16]
                if incompat[0] & ~0x01 or any(incompat[1:]):
                    raise ValueError("unsupported incompat ULog flags")
                if incompat[0] & 0x01:
                    appended = struct.unpack_from("<Q", body, 16)[0]
        elif mtype == 0x46:  # 'F'
            text = body.decode("ascii", errors="strict")
            name, fmt = text.split(":", 1)
            formats[name] = fmt
        elif mtype == 0x41:  # 'A'
            multi_id = body[0]
            msg_id = struct.unpack_from("<H", body, 1)[0]
            name = body[3:].decode("ascii", errors="strict")
            subs[msg_id] = (name, multi_id)
            if name in TOPIC_NAMES and multi_id == 0:
                fmt_name = name
                this_layout = control_offset(formats[fmt_name], formats)
                if layout is not None and layout != this_layout:
                    raise ValueError("conflicting actuator_controls layouts")
                if target_ids and name not in target_ids.values():
                    raise ValueError("both legacy and current actuator_controls topics subscribed")
                this_ts_off, ts_type = field_offset(formats[fmt_name], formats, "timestamp")
                if ts_type != "uint64_t":
                    raise ValueError(f"timestamp field has type {ts_type!r}")
                if ts_off is not None and ts_off != this_ts_off:
                    raise ValueError("conflicting actuator_controls timestamp offsets")
                ts_off = this_ts_off
                layout = this_layout
                target_ids[msg_id] = name
                topic_seen = name
        elif mtype == 0x52:  # 'R' remove logged
            msg_id = struct.unpack_from("<H", body, 0)[0]
            target_ids.pop(msg_id, None)
        elif mtype == 0x44:  # 'D'
            msg_id = struct.unpack_from("<H", body, 0)[0]
            if msg_id in target_ids:
                off, _count, logged = layout
                payload = body[2:]
                if len(payload) != logged:
                    size_mismatch += 1
                if len(payload) < off + 16:
                    raise ValueError("actuator_controls payload shorter than control[0..3]")
                for ch in range(4):
                    chans[ch] += payload[off + 4 * ch: off + 4 * ch + 4]
                timestamps.append(struct.unpack_from("<Q", payload, ts_off)[0])
                records += 1
        pos += 3 + size
    return {
        "ulog_version": version,
        "records": records,
        "channels": [bytes(c) for c in chans],
        "parsed_bytes": pos,
        "file_bytes": end,
        "stop_reason": stop_reason,
        "appended_offset": appended,
        "payload_size_mismatch": size_mismatch,
        "layout": list(layout) if layout else None,
        "timestamp_offset": ts_off,
        "median_interval_us": median_interval(timestamps),
        "format": formats.get(topic_seen) if topic_seen else None,
        "topic": topic_seen,
    }


def channel_stats(raw: bytes) -> dict:
    n = len(raw) // 4
    vals = struct.unpack(f"<{n}f", raw)
    finite = [v for v in vals if math.isfinite(v)]
    stored = [struct.unpack("<f", struct.pack("<f", v))[0] for v in finite]
    return {
        "values": n,
        "non_finite": n - len(finite),
        "unique": len(set(raw[i:i + 4] for i in range(0, len(raw), 4))),
        "min": min(stored) if stored else None,
        "max": max(stored) if stored else None,
    }


# ---------------------------------------------------------------- build
def cmd_build(args: argparse.Namespace) -> int:
    root = Path(args.repo_root) / args.data_dir
    src_dir = root / "downloads" / DATASET_ID / "ulg"
    sample_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, _ in CHANNELS:
        d = sample_root / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.f32"):
            old.unlink()
    sources = read_sources(Path(args.sources))
    rows = []
    flights = []
    seen_hash: dict[str, str] = {}
    for src in sources:
        key = src["flight_key"]
        path = src_dir / src["repo_path"][len("ulg_files/"):]
        rec = {"flight_key": key, "repo_path": src["repo_path"], "size_bytes": int(src["size_bytes"])}
        blob = path.read_bytes()
        if len(blob) != int(src["size_bytes"]):
            raise SystemExit(f"size mismatch for {path}")
        try:
            dec = decode_controls(blob)
        except (ValueError, KeyError, UnicodeDecodeError, struct.error) as exc:
            rec.update(status="rejected", reason=f"decode_error: {exc}")
            flights.append(rec)
            print(f"reject {key}: {rec['reason']}")
            continue
        rec.update({k: dec[k] for k in ("ulog_version", "records", "parsed_bytes", "stop_reason",
                                        "appended_offset", "payload_size_mismatch", "layout", "topic", "format",
                                        "timestamp_offset", "median_interval_us")})
        reason = None
        if dec["topic"] is None:
            reason = "no_actuator_controls_topic"
        elif dec["records"] < MIN_RECORDS:
            reason = f"too_few_records({dec['records']})"
        elif dec["parsed_bytes"] < MIN_PARSED_FRACTION * dec["file_bytes"]:
            reason = f"corrupt_stream({dec['stop_reason']}@{dec['parsed_bytes']})"
        elif dec["median_interval_us"] > MAX_MEDIAN_INTERVAL_US:
            reason = f"low_rate_logging({dec['median_interval_us']})"
        stats = [channel_stats(c) for c in dec["channels"]] if reason is None else []
        if reason is None:
            for (sid, _), st in zip(CHANNELS, stats):
                if st["non_finite"]:
                    reason = f"non_finite_values({sid}:{st['non_finite']})"
                    break
                if st["unique"] < 2:
                    reason = f"constant_channel({sid})"
                    break
        if reason is None and not stats[3]["max"] >= MIN_THRUST_MAX:
            # thrust never reaches 0.01: a disarmed ground log (values +/-0.0, denormal-tiny or negative)
            reason = f"no_positive_thrust(max={stats[3]['max']!r})"
        if reason is None:
            digest = hashlib.sha256(b"".join(dec["channels"])).hexdigest()
            if digest in seen_hash:
                reason = f"duplicate_controls_of({seen_hash[digest]})"
            else:
                seen_hash[digest] = key
        if reason:
            rec.update(status="rejected", reason=reason)
            flights.append(rec)
            print(f"reject {key}: {reason}")
            continue
        rec["status"] = "kept"
        rec["channel_stats"] = {}
        for (sid, ch), raw, st in zip(CHANNELS, dec["channels"], stats):
            rel = f"samples/{DATASET_ID}/{sid}/{key}.f32"
            (root / rel).write_bytes(raw)
            rec["channel_stats"][sid] = st
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": st["values"],
                "min": st["min"],
                "max": st["max"],
                "unique_values": st["unique"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                "source_file": src["repo_path"],
                "source_sha256": src["sha256"],
                "source_topic": dec["topic"],
                "source_field": f"control[{ch}]",
                "median_interval_us": dec["median_interval_us"],
            })
        flights.append(rec)
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with (index_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with (filtered / "flights.jsonl").open("w") as fh:
        for r in flights:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(rows, flights)
    (filtered / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=1, sort_keys=True))
    if summary["kept_flights"] < 20:
        raise SystemExit("fewer than 20 usable flights")
    return 0


def summarize(rows: list[dict], flights: list[dict]) -> dict:
    out = {
        "source_files": len(flights),
        "kept_flights": sum(1 for f in flights if f["status"] == "kept"),
        "rejected": {},
        "series": {},
    }
    for f in flights:
        if f["status"] != "kept":
            r = f["reason"].split("(")[0].split(":")[0]
            out["rejected"][r] = out["rejected"].get(r, 0) + 1
    for sid, _ in CHANNELS:
        rs = [r for r in rows if r["series_id"] == sid]
        counts = sorted(r["value_count"] for r in rs)
        out["series"][sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "value_count": sum(counts),
            "median_values": (counts[len(counts) // 2] + counts[(len(counts) - 1) // 2]) / 2 if counts else 0,
            "min_values": counts[0] if counts else 0,
            "max_values": counts[-1] if counts else 0,
        }
    kept_iv = [f["median_interval_us"] for f in flights if f["status"] == "kept"]
    if kept_iv:
        out["kept_median_interval_us"] = {"min": min(kept_iv), "max": max(kept_iv)}
        out["kept_rate_hz"] = {"min": round(1e6 / max(kept_iv), 2), "max": round(1e6 / min(kept_iv), 2)}
    out["primary_bytes"] = sum(v["total_size_bytes"] for v in out["series"].values())
    out["topics"] = sorted({f.get("topic") or "none" for f in flights})
    out["formats"] = sorted({f.get("format") or "none" for f in flights})
    out["stop_reasons"] = {}
    for f in flights:
        s = f.get("stop_reason", "n/a")
        out["stop_reasons"][s] = out["stop_reasons"].get(s, 0) + 1
    return out


# ---------------------------------------------------------------- selftest
def _msg(mtype: str, body: bytes) -> bytes:
    return struct.pack("<HB", len(body), ord(mtype)) + body


def synth_ulog(legacy: bool, values: list[tuple[float, ...]], truncate: bool = False) -> bytes:
    out = bytearray(ULOG_MAGIC + b"\x01" + struct.pack("<Q", 123456))
    out += _msg("B", bytes(8) + bytes(8) + bytes(24))
    topic = "actuator_controls" if legacy else "actuator_controls_0"
    if legacy:
        fmt = "uint64_t timestamp;float[8] control;uint8_t _padding0[4];"
    else:
        fmt = "uint64_t timestamp;uint64_t timestamp_sample;float[8] control;"
    out += _msg("F", f"{topic}:{fmt}".encode())
    out += _msg("F", b"sensor_combined:uint64_t timestamp;float[3] gyro_rad;uint8_t _padding0[4];")
    out += _msg("I", bytes([len("char[3] sys_name")]) + b"char[3] sys_name" + b"PX4")
    out += _msg("A", bytes([0]) + struct.pack("<H", 0) + b"sensor_combined")
    out += _msg("A", bytes([0]) + struct.pack("<H", 1) + topic.encode())
    out += _msg("A", bytes([1]) + struct.pack("<H", 2) + topic.encode())  # multi-instance 1: ignored
    for i, v in enumerate(values):
        out += _msg("D", struct.pack("<H", 0) + struct.pack("<Q3f", i, 0.1, 0.2, 0.3))
        head = struct.pack("<Q", 1000 * i) if legacy else struct.pack("<QQ", 1000 * i + 7, 1000 * i)
        ctrl = struct.pack("<8f", *v, 0.0, 0.0, 0.0, -1.0)
        out += _msg("D", struct.pack("<H", 1) + head + ctrl)
        out += _msg("D", struct.pack("<H", 2) + head + struct.pack("<8f", *([9.0] * 8)))
        if i % 3 == 0:
            out += _msg("L", bytes([6]) + struct.pack("<Q", i) + b"hello")
    if truncate:
        out += struct.pack("<HB", 50, ord("D")) + b"\x01\x00" + b"\x00" * 10
    return bytes(out)


def cmd_selftest(_args: argparse.Namespace) -> int:
    import random
    rng = random.Random(7)
    for legacy in (False, True):
        for truncate in (False, True):
            vals = [tuple(struct.unpack("<f", struct.pack("<f", rng.uniform(-1, 1)))[0] for _ in range(4))
                    for _ in range(257)]
            dec = decode_controls(synth_ulog(legacy, vals, truncate))
            assert dec["records"] == 257, dec["records"]
            assert dec["topic"] == ("actuator_controls" if legacy else "actuator_controls_0")
            assert dec["layout"][0] == (8 if legacy else 16), dec["layout"]
            assert dec["payload_size_mismatch"] == 0
            assert dec["stop_reason"] == ("truncated_tail" if truncate else "eof")
            assert dec["timestamp_offset"] == 0, dec["timestamp_offset"]
            assert dec["median_interval_us"] == 1000, dec["median_interval_us"]
            for ch in range(4):
                got = struct.unpack(f"<{len(vals)}f", dec["channels"][ch])
                assert list(got) == [v[ch] for v in vals], (legacy, ch)
    try:
        decode_controls(b"NOTULOG" + bytes(20))
        raise AssertionError("bad magic accepted")
    except ValueError:
        pass
    print("selftest ok: current+legacy layouts, multi-instance filtering, truncated tail")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--pages-dir", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--stats")
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"select": cmd_select, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
