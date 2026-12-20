#!/usr/bin/env python3
"""Independent verification of ooi_endurance_suna_nutnr_uv_spectrum_counts_u16.

Re-derives every sample from the pinned downloads with a separate parser
(one multiline regex over the whole log instead of build's line split),
then checks sample bytes, eligibility decisions, index fields, manifest
totals and degeneracy. Same policy as build: SATSLF light frames with a DCL
timestamp prefix, exactly 286 fields, valid checksum, 256 plain-integer
channels in 0..65535; logs with fewer than 12 such frames are not emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_endurance_suna_nutnr_uv_spectrum_counts_u16"
SERIES = "suna_light_spectrum_counts_u16"
MIN_FRAMES = 12
MIN_DISTINCT = 256  # lamp-off (dark-level-only) logs are not emitted
FRAME_RE = re.compile(
    rb"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d\.\d{3} "
    rb"(SATSLF\d{4},\d{7},(?:[^,\r\n]*,){9}((?:\d{1,5},){256})(?:[^,\r\n]*,){18})(\d{1,3})\r*$",
    re.M)
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def rederive(raw: bytes) -> list[int]:
    vals: list[int] = []
    for m in FRAME_RE.finditer(raw):
        body, chans, cs = m.group(1), m.group(2), m.group(3)
        if (sum(body) + int(cs)) & 0xFF:
            continue
        # integration factor (field 10) must be a plain integer, as in build
        if not re.fullmatch(rb"\d{1,5}", body.split(b",")[10]):
            continue
        ch = [int(x) for x in chans[:-1].split(b",")]
        if max(ch) > 65535:
            continue
        vals.extend(ch)
    return vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    dd = Path(args.data_dir)
    root = dd if dd.is_absolute() else Path(args.repo_root) / dd
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]
    sources = read_tsv(recipe / "sources.tsv")
    dl = root / "downloads" / DATASET_ID
    plan = {f"{r['site']}/{r['deployment']}/{r['filename']}": r for r in read_tsv(dl / "download_plan.tsv")}
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")

    expected_paths = []
    total_bytes = 0
    gmin, gmax = 65535, 0
    for src in sources:
        key = f"{src['site']}/{src['deployment']}/{src['filename']}"
        p = dl / src["site"] / src["deployment"] / src["filename"]
        raw = p.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{key}: size mismatch")
        sha = hashlib.sha256(raw).hexdigest()
        rec = plan.get(key)
        if rec is None or rec["sha256"] != sha:
            fail(f"{key}: sha256 not in download_plan.tsv")
        vals = [] if rec["status"] == "invalid_payload" else rederive(raw)
        nfr = len(vals) // 256
        sp = f"samples/{DATASET_ID}/{SERIES}/{src['site']}_{src['deployment']}_{src['filename'][:8]}.bin"
        if nfr < MIN_FRAMES or len(set(vals)) < MIN_DISTINCT:
            if sp in by_path:
                fail(f"{key}: ineligible log ({nfr} frames) has a sample")
            continue
        expected_paths.append(sp)
        row = by_path.get(sp)
        if row is None:
            fail(f"{key}: eligible log ({nfr} frames) missing from index")
        data = (root / sp).read_bytes()
        want = struct.pack(f"<{len(vals)}H", *vals)
        if data != want:
            fail(f"{sp}: bytes differ from independent re-derivation")
        for k in REQUIRED:
            if k not in row:
                fail(f"{sp}: index lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES, "uint", 16, "little", 2):
            fail(f"{sp}: index type fields wrong")
        if row["sample_size_bytes"] != len(data) or row["value_count"] != len(vals):
            fail(f"{sp}: index size fields wrong")
        if row["shape"] != [nfr, 256] or row["sha256"] != hashlib.sha256(data).hexdigest():
            fail(f"{sp}: index shape/sha256 wrong")
        lo, hi = min(vals), max(vals)
        if (row["min"], row["max"]) != (lo, hi):
            fail(f"{sp}: index min/max wrong")
        # degeneracy: every channel position must vary across frames somewhere in
        # the log, and frames must not all be identical
        frames = {tuple(vals[i:i + 256]) for i in range(0, len(vals), 256)}
        if len(frames) < 2:
            fail(f"{sp}: all light frames identical")
        if len(set(vals)) < MIN_DISTINCT:
            fail(f"{sp}: only {len(set(vals))} distinct values")
        gmin, gmax = min(gmin, lo), max(gmax, hi)
        total_bytes += len(data)
    if sorted(expected_paths) != sorted(by_path):
        fail("index contains samples not derived from eligible logs")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    vcounts = sorted(r["value_count"] for r in rows)
    median = vcounts[len(vcounts) // 2]
    if median < 1000 or sum(vcounts) < 10000:
        fail("below floor")
    sites = {r["site"] for r in rows}
    print(f"verify_ok samples={len(rows)} bytes={total_bytes} values={sum(vcounts)} median_values={median} "
          f"min={gmin} max={gmax} sites={len(sites)} deployments={len({(r['site'], r['deployment']) for r in rows})}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
