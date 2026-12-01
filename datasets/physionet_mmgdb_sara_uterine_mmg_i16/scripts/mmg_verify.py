#!/usr/bin/env python3
"""Independently re-derive and check the mmgdb channel-major int16 output.

Shares no code with the build: its own regex header parser, explicit
little-endian struct decoding, its own statistics, and a field-by-field
comparison of every index row plus a byte comparison of every sample.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import tomllib
from pathlib import Path

DATASET_ID = "physionet_mmgdb_sara_uterine_mmg_i16"
SERIES_ID = "mmgdb_sara_uterine_mmg_codes_i16"
PINNED_RECORDS = 25
PINNED_VALUES = 112_921_920
SIGNAL_RE = re.compile(
    r"^(?P<file>\S+)\s+16\s+(?P<gain>[0-9.eE+-]+)\((?P<base>-?\d+)\)/pT\s+0\s+0\s+(?P<init>-?\d+)\s+(?P<cksum>-?\d+)\s+0\s+(?P<label>M[A-Z0-9]+)$"
)
RECORD_RE = re.compile(r"^(?P<name>\S+)\s+(?P<nsig>\d+)\s+(?P<fs>\S+)\s+(?P<frames>\d+)$")
INDEX_REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(1 << 20)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def header(path: Path, record: str) -> tuple[int, str, int, list[dict]]:
    lines = [l.strip() for l in path.read_text(encoding="ascii").split("\n")]
    lines = [l for l in lines if l and not l.startswith("#")]
    m = RECORD_RE.match(lines[0])
    if not m or m["name"] != record or m["fs"] != "32":
        fail(f"{path}: bad record line {lines[0]!r}")
    nsig, frames = int(m["nsig"]), int(m["frames"])
    if nsig not in (147, 148) or len(lines) - 1 != nsig:
        fail(f"{path}: nsig {nsig} / {len(lines) - 1} signal lines")
    signals = []
    for line in lines[1:]:
        s = SIGNAL_RE.match(line)
        if not s or s["file"] != record + ".dat":
            fail(f"{path}: bad signal line {line!r}")
        signals.append({"label": s["label"], "gain": float(s["gain"]), "base": int(s["base"]), "cksum": int(s["cksum"])})
    if len({s["label"] for s in signals}) != nsig:
        fail(f"{path}: duplicate labels")
    return nsig, m["fs"], frames, signals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--allow-unpinned", action="store_true", help="self-test only: skip pinned totals")
    a = ap.parse_args()
    root: Path = a.data_root
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID

    sums = {}
    for line in (dl / "SHA256SUMS.txt").read_text(encoding="ascii").split("\n"):
        if line.strip():
            digest, name = line.split()
            sums[name] = digest
    if file_sha(dl / "RECORDS") != sums["RECORDS"]:
        fail("RECORDS checksum")
    records = [r.strip() for r in (dl / "RECORDS").read_text(encoding="ascii").split("\n") if r.strip() and r.strip() != "sensorpositions"]
    if not a.allow_unpinned and len(records) != PINNED_RECORDS:
        fail(f"{len(records)} records != {PINNED_RECORDS}")

    index_rows = []
    for n, line in enumerate((root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").split("\n"), 1):
        if line.strip():
            index_rows.append(json.loads(line))
    if [r.get("record") for r in index_rows] != records:
        fail("index rows are not one per RECORDS entry in order")

    total_values = total_bytes = degenerate_total = 0
    hashes = set()
    for record, row in zip(records, index_rows):
        for suffix in (".hea", ".dat"):
            if file_sha(dl / (record + suffix)) != sums.get(record + suffix):
                fail(f"{record}{suffix} does not match SHA256SUMS.txt")
        nsig, fs, frames, signals = header(dl / (record + ".hea"), record)
        raw = (dl / (record + ".dat")).read_bytes()
        if len(raw) != 2 * nsig * frames:
            fail(f"{record}: dat size")
        flat = struct.unpack("<%dh" % (nsig * frames), raw)
        channel_major = []
        labels, gains, bases = [], [], []
        degenerate = []
        invalid = pos = neg = 0
        lo, hi = 32767, -32768
        for c, sig in enumerate(signals):
            ch = flat[c::nsig]
            if (sum(ch) + 32768) % 65536 - 32768 != sig["cksum"]:
                fail(f"{record} {sig['label']}: WFDB checksum mismatch")
            steps = sum(1 for i in range(1, frames) if ch[i] != ch[i - 1])
            ci, cp, cn = ch.count(-32768), ch.count(32767), ch.count(-32767)
            if len(set(ch)) < 32 or steps < 0.05 * (frames - 1) or ci + cp + cn > 0.5 * frames:
                degenerate.append(sig["label"])
            invalid += ci
            pos += cp
            neg += cn
            lo = min(lo, min(ch))
            hi = max(hi, max(ch))
            channel_major.extend(ch)
            labels.append(sig["label"])
            gains.append(sig["gain"])
            bases.append(sig["base"])
        if len(degenerate) > 0.10 * nsig:
            fail(f"{record}: degenerate channels are not a minority: {degenerate}")
        degenerate_total += len(degenerate)
        expected_bytes = struct.pack("<%dh" % len(channel_major), *channel_major)
        if len(set(channel_major)) < 2:
            fail(f"{record}: constant sample")
        sample_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{record}.bin"
        actual_bytes = (root / sample_rel).read_bytes()
        if actual_bytes != expected_bytes:
            fail(f"{record}: sample bytes differ from re-derived channel-major codes")
        digest = hashlib.sha256(expected_bytes).hexdigest()
        if digest in hashes:
            fail(f"{record}: duplicate sample")
        hashes.add(digest)
        expected_row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(expected_bytes),
            "value_count": nsig * frames,
            "record": record,
            "shape": [nsig, frames],
            "sample_axes": ["channel", "time_sample"],
            "sampling_frequency_hz": fs,
            "channel_labels": labels,
            "channel_gain_codes_per_pT": gains,
            "channel_baseline_codes": bases,
            "min": lo,
            "max": hi,
            "invalid_count": invalid,
            "pos_full_scale_count": pos,
            "neg_full_scale_count": neg,
            "degenerate_channels": degenerate,
            "low_gain_channels": [l for l, g in zip(labels, gains) if g < 100.0],
            "sha256": digest,
        }
        if not INDEX_REQUIRED <= set(row):
            fail(f"{record}: index row lacks required keys")
        if row != expected_row:
            diff = sorted(k for k in set(row) | set(expected_row) if row.get(k) != expected_row.get(k))
            fail(f"{record}: index row differs in {diff}")
        total_values += nsig * frames
        total_bytes += len(expected_bytes)
        print(f"ok {record}: [{nsig} x {frames}] range {lo}..{hi} degenerate={degenerate}")

    present = sorted(p.name for p in sdir.iterdir())
    if present != sorted(f"{r}.bin" for r in records):
        fail(f"unexpected files in {sdir}: {sorted(set(present) - {r + '.bin' for r in records})}")
    if not a.allow_unpinned and total_values != PINNED_VALUES:
        fail(f"total values {total_values} != {PINNED_VALUES}")

    manifest = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series")
    if not a.allow_unpinned and (series[0]["sample_count"] != len(records) or series[0]["total_size_bytes"] != total_bytes):
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} != {len(records)}/{total_bytes}")
    print(f"verify ok: {len(records)} samples, {total_values} values, {total_bytes} bytes, {degenerate_total} degenerate channels kept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
