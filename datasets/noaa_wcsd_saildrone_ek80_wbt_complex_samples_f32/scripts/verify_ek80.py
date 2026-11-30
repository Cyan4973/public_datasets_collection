#!/usr/bin/env python3
"""Independent verifier for noaa_wcsd_saildrone_ek80_wbt_complex_samples_f32.

Re-reads every pinned 4 MiB prefix with its own datagram walker (regex-based
XML attribute parsing instead of ElementTree, struct.iter_unpack instead of
array), re-derives the accepted 38 kHz pings under the same selection and
missing-value policy as build, and checks sample bytes, index rows, stats
and manifest totals. Shares only the pinned constants (FILES, REF_PARAMETER,
layout numbers) with ek80_raw.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ek80_raw import (  # noqa: E402  (pinned constants only)
    BURST_BINS,
    COUNT,
    DATASET_ID,
    DRONE_FOLDERS,
    FILES,
    MIN_BURST_DB,
    NCOMPLEX,
    PREFIX_BYTES,
    REF_PARAMETER,
    SERIES_ID,
    TAIL_BINS,
)

ATTR_RE = re.compile(r'(\w+)="([^"]*)"')


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def walk(data: bytes):
    pos = 0
    out = []
    while True:
        if len(data) - pos < 4:
            break
        size = int.from_bytes(data[pos : pos + 4], "little", signed=True)
        if size < 12:
            fail(f"bad length {size} at {pos}")
        if pos + size + 8 > len(data):
            break
        if data[pos + size + 4 : pos + size + 8] != data[pos : pos + 4]:
            fail(f"trailer mismatch at {pos}")
        kind = data[pos + 4 : pos + 8].decode("ascii")
        nt = int.from_bytes(data[pos + 8 : pos + 16], "little")
        out.append((kind, nt, pos + 16, pos + 4 + size))
        pos += size + 8
    return out, pos


def expected_pings(data: bytes):
    datagrams, tail = walk(data)
    if not datagrams or datagrams[0][0] != "XML0":
        fail("first datagram is not XML0")
    config = data[datagrams[0][2] : datagrams[0][3]].decode("utf-8")
    if "<Configuration" not in config or 'ApplicationName="EKauto"' not in config or 'FileFormatVersion="1.20"' not in config:
        fail("configuration header is not EKauto / format 1.20")
    split38 = []
    for block in re.findall(r"<Channel\s[^>]*>.*?</Channel>", config, re.S):
        cid = re.search(r'ChannelID="([^"]*)"', block).group(1)
        transducer = re.search(r"<Transducer\s[^>]*>", block)
        if transducer:
            attrs = dict(ATTR_RE.findall(transducer.group(0)))
            if attrs.get("Frequency") == "38000" and attrs.get("BeamType") == "17":
                split38.append(cid)
    if len(split38) != 1:
        fail(f"38 kHz split-beam channel not unique: {split38}")
    ch = split38[0]
    params = {}
    ordinal = 0
    drops = {"passive": 0, "mismatch": 0, "noparam": 0, "layout": 0, "bad": 0, "noburst": 0}
    pings = []
    for kind, nt, start, end in datagrams[1:]:
        if kind == "XML0":
            text = data[start:end].decode("utf-8")
            if "<Parameter" in text:
                attrs = dict(ATTR_RE.findall(text.split("<Channel", 1)[1]))
                params[attrs.pop("ChannelID")] = (nt, attrs)
            continue
        if kind != "RAW3":
            continue
        if data[start : start + 128].rstrip(b"\x00").decode("ascii") != ch:
            continue
        ordinal += 1
        datatype, _spare, offset, count = struct.unpack("<H2sii", data[start + 128 : start + 140])
        if datatype != 0x308 or count != COUNT or offset != 0 or end - start != 140 + COUNT * NCOMPLEX * 8:
            drops["layout"] += 1
            continue
        p = params.get(ch)
        if not p or p[0] != nt:
            drops["noparam"] += 1
            continue
        if p[1].get("ChannelMode") == "1":
            drops["passive"] += 1
            continue
        if p[1] != REF_PARAMETER:
            drops["mismatch"] += 1
            continue
        payload = data[start + 140 : end]
        values = [v for (v,) in struct.iter_unpack("<f", payload)]
        if any(v == 0.0 or math.isnan(v) or math.isinf(v) for v in values):
            drops["bad"] += 1
            continue
        k = NCOMPLEX * 2
        head = math.fsum(v * v for v in values[: BURST_BINS * k]) / BURST_BINS
        tailp = math.fsum(v * v for v in values[len(values) - TAIL_BINS * k :]) / TAIL_BINS
        if not 10 * math.log10(head / tailp) >= MIN_BURST_DB - 1e-6:
            drops["noburst"] += 1
            continue
        pings.append((ordinal, nt, payload, min(values), max(values)))
    return ch, pings, drops, ordinal, len(data) - tail


def main() -> int:
    ap = argparse.ArgumentParser()
    for flag in ("--download-dir", "--index", "--stats", "--data-root", "--manifest"):
        ap.add_argument(flag, required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest primary series missing")
    series = series[0]

    cursor = 0
    hashes = set()
    total_bytes = 0
    per_drone = {}
    drop_totals = {}
    if len(stats["per_file"]) != len(FILES):
        fail("stats per_file length differs from FILES")
    for (drone, name, _size, etag), fstats in zip(FILES, stats["per_file"]):
        path = Path(args.download_dir) / drone / f"{name}.head4MiB"
        data = path.read_bytes()
        if len(data) != PREFIX_BYTES:
            fail(f"{path} has {len(data)} bytes")
        ch, pings, drops, n38, tail_bytes = expected_pings(data)
        if fstats["name"] != name or fstats["emitted"] != len(pings) or fstats["raw3_38khz"] != n38:
            fail(f"{name}: stats disagree (emitted {fstats['emitted']} vs {len(pings)}, 38k {fstats['raw3_38khz']} vs {n38})")
        mapping = {
            "passive": "dropped_passive",
            "mismatch": "dropped_parameter_mismatch",
            "noparam": "dropped_no_parameter",
            "layout": "dropped_layout",
            "bad": "dropped_nonfinite_or_zero",
            "noburst": "dropped_no_transmit_burst",
        }
        for key, stat_key in mapping.items():
            if fstats[stat_key] != drops[key]:
                fail(f"{name}: {stat_key} {fstats[stat_key]} != re-derived {drops[key]}")
            drop_totals[key] = drop_totals.get(key, 0) + drops[key]
        if fstats["tail_bytes_dropped"] != tail_bytes:
            fail(f"{name}: tail bytes disagree")
        if len(pings) < 5:
            fail(f"{name}: only {len(pings)} pings")
        for ordinal, nt, payload, vmin, vmax in pings:
            if cursor >= len(rows):
                fail("index has fewer rows than re-derived pings")
            row = rows[cursor]
            cursor += 1
            stem = name[len("SD2019_WCS_v05-Phase0-") : -len("-0.raw")]
            expect_path = f"samples/{DATASET_ID}/{SERIES_ID}/{drone}_{stem}_ping{ordinal:03d}.f32"
            checks = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": expect_path,
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": COUNT * NCOMPLEX * 2,
                "drone": drone,
                "source_object": DRONE_FOLDERS[drone] + name,
                "source_etag": etag,
                "raw3_38khz_ordinal": ordinal,
                "ping_time_nt": nt,
                "channel_id": ch,
                "min": vmin,
                "max": vmax,
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    fail(f"index row {cursor}: {key} {row.get(key)!r} != {value!r}")
            sample = (data_root / expect_path).read_bytes()
            if sample != payload:
                fail(f"{expect_path}: bytes differ from source RAW3 payload")
            digest = hashlib.sha256(sample).hexdigest()
            if row.get("sha256") != digest or digest in hashes:
                fail(f"{expect_path}: hash mismatch or duplicate")
            hashes.add(digest)
            if sample == sample[:4] * (len(sample) // 4):
                fail(f"{expect_path}: constant sample")
            total_bytes += len(sample)
            per_drone[drone] = per_drone.get(drone, 0) + 1
    if cursor != len(rows):
        fail(f"index has {len(rows)} rows, re-derived {cursor}")
    present = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if len(present) != len(rows):
        fail(f"sample directory holds {len(present)} files, index {len(rows)}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if stats["samples"] != len(rows) or stats["total_size_bytes"] != total_bytes:
        fail("stats totals disagree")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: {len(rows)} pings, {total_bytes} bytes, per drone {per_drone}, drops {drop_totals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
