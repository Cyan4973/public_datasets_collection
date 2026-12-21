#!/usr/bin/env python3
"""Independent verification of the ds002336 in-scanner EEG int16 channel streams.

Shares no code with bv_eeg.py: headers are re-read with plain regular
expressions, the multiplexed .eeg files are re-decoded with explicit
little-endian struct unpacking, every sample is compared byte-for-byte, and
all index statistics are recomputed with plain loops. Same stream policy:
>1% clipped values excludes a stream; <1000 distinct values, <1000 codes
peak-to-peak or a flat run >5000 samples is fatal.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16"
SERIES_ID = "brainamp_mr_inscanner_eeg_i16"
CHANNELS = ["Fp1", "F8", "T7", "C4", "Cz", "Pz", "P7", "O2"]
NCH = 64
CHUNK = 8192  # frames per struct.unpack call
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        while True:
            b = fh.read(1 << 22)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def header_channels(text: str) -> list[str]:
    for key, val in (("DataOrientation", "MULTIPLEXED"), ("NumberOfChannels", "64"), ("SamplingInterval", "200"),
                     ("BinaryFormat", "INT_16"), ("DataFormat", "BINARY")):
        if not re.search(rf"^{key}={val}\s*$", text, re.M):
            fail(f"header {key} != {val}")
    entries = re.findall(r"^Ch(\d+)=([^,\n]*),([^,\n]*),([^,\n]*),([^,\n]*)\s*$", text, re.M)
    if [int(e[0]) for e in entries] != list(range(1, NCH + 1)):
        fail("channel entries not Ch1..Ch64")
    if any(e[3] != "0.5" or e[4] != "µV" for e in entries):
        fail("a channel is not 0.5 µV")
    return [e[1] for e in entries]


def r128_points(text: str) -> list[int]:
    return [int(p) for p in re.findall(r"^Mk\d+=Response,R128,(\d+),", text, re.M)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir).resolve()
    data = Path(args.data_dir).resolve()
    dl = data / "downloads" / DATASET_ID

    desc = json.loads((dl / "dataset_description.json").read_text(encoding="utf-8"))
    if desc.get("License") != "CC0" or desc.get("DatasetDOI") != "10.18112/openneuro.ds002336.v2.0.2":
        fail("dataset_description license/DOI")

    lines = (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    selection = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    if len(selection) != 10 or len({r["subject"] for r in selection}) != 10:
        fail("selection must list 10 distinct subjects")

    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {}
    for row in index:
        missing = INDEX_KEYS - set(row)
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"index row typing {row['sample_path']}")
        by_key[(row["subject"], row["channel"])] = row

    expected_keys = set()
    excluded = []
    digests = set()
    total_bytes = 0
    for sel in selection:
        sub = sel["subject"]
        base = f"{sub}_task-{sel['task']}_eeg"
        vhdr = (dl / "eeg" / f"{base}.vhdr").read_text(encoding="utf-8")
        vmrk = (dl / "eeg" / f"{base}.vmrk").read_text(encoding="utf-8")
        names = header_channels(vhdr)
        if names.count("ECG") != 1:
            fail(f"{sub}: ECG channel count")
        cols = {c: names.index(c) for c in CHANNELS}
        if "ECG" in cols:
            fail("ECG selected")
        pts = r128_points(vmrk)
        if len(pts) != int(sel["r128_count"]) or any(b - a != 10000 for a, b in zip(pts, pts[1:])):
            fail(f"{sub}: R128 markers")
        eeg = dl / "eeg" / f"{base}.eeg"
        n = int(sel["n_frames"])
        if eeg.stat().st_size != n * NCH * 2 or eeg.stat().st_size != int(sel["eeg_size"]):
            fail(f"{sub}: eeg size")
        if md5(eeg) != sel["eeg_md5"]:
            fail(f"{sub}: eeg MD5")
        # Explicit little-endian re-decode, chunk by chunk.
        stores = {c: array.array("l") for c in CHANNELS}
        packed = {c: [] for c in CHANNELS}
        fmt_cache = {}
        with eeg.open("rb") as fh:
            left = n
            while left:
                k = min(CHUNK, left)
                raw = fh.read(k * NCH * 2)
                fmt = fmt_cache.setdefault(k, struct.Struct(f"<{k * NCH}h"))
                vals = fmt.unpack(raw)
                for c, col in cols.items():
                    piece = vals[col::NCH]
                    stores[c].extend(piece)
                    packed[c].append(struct.pack(f"<{k}h", *piece))
                left -= k
        for c, col in cols.items():
            values = stores[c]
            stores[c] = None
            lo = hi = values[0]
            clip = 0
            run = best = 1
            prev = None
            seen = set()
            for v in values:
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
                if v == 32767 or v == -32768:
                    clip += 1
                if v == prev:
                    run += 1
                    if run > best:
                        best = run
                else:
                    run = 1
                prev = v
                seen.add(v)
            if len(seen) < 1000 or hi - lo < 1000 or best > 5000:
                fail(f"{sub} {c}: degenerate (distinct {len(seen)}, p2p {hi - lo}, flat {best})")
            frac = clip / len(values)
            if frac > 0.01:
                excluded.append((sub, c))
                if (sub, c) in by_key:
                    fail(f"{sub} {c}: clipped stream ({frac:.4f}) present in index")
                continue
            expected_keys.add((sub, c))
            row = by_key.get((sub, c))
            if row is None:
                fail(f"{sub} {c}: missing from index")
            payload = b"".join(packed[c])
            packed[c] = None
            sample = data / row["sample_path"]
            if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{sub}_task-{sel['task']}_{c}.bin":
                fail(f"{sub} {c}: sample path {row['sample_path']}")
            if sample.read_bytes() != payload:
                fail(f"{sub} {c}: sample bytes differ from re-decode")
            digest = hashlib.sha256(payload).hexdigest()
            if digest in digests:
                fail(f"{sub} {c}: duplicate payload")
            digests.add(digest)
            checks = {
                "value_count": n, "sample_size_bytes": 2 * n, "min": lo, "max": hi,
                "distinct_values": len(seen), "clip_count": clip, "max_flat_run": best,
                "channel_number": col + 1, "r128_count": len(pts), "first_r128_point": pts[0],
                "last_r128_point": pts[-1], "sha256": digest, "source_version_id": sel["eeg_version"],
            }
            for key, val in checks.items():
                if row.get(key) != val:
                    fail(f"{sub} {c}: index {key}={row.get(key)!r}, recomputed {val!r}")
            total_bytes += 2 * n
        print(f"verified {sub}: {n} frames, R128 {len(pts)}")

    if set(by_key) != expected_keys or len(index) != len(expected_keys):
        fail("index rows do not match the re-derived stream set")
    on_disk = {p.name for p in (data / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != {Path(r["sample_path"]).name for r in index}:
        fail("sample directory holds files not in the index (or misses some)")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if primaries[0]["sample_count"] != len(index) or primaries[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {primaries[0]['sample_count']}/{primaries[0]['total_size_bytes']} != realised {len(index)}/{total_bytes}")
    stats = json.loads((data / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["sample_count"] != len(index) or stats["total_size_bytes"] != total_bytes:
        fail("ingest_stats totals")
    if sorted((e["subject"], e["channel"]) for e in stats["excluded_streams"]) != sorted(excluded):
        fail("ingest_stats excluded streams differ")
    print(f"verify ok: {len(index)} samples, {total_bytes} bytes, excluded {excluded}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
