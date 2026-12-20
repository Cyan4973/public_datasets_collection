#!/usr/bin/env python3
"""Independent verifier for ncei_digisonde_bc840_mmm_ionogram_amplitude_u8.

Re-derives every sample from the local .MMM downloads with a parser written
separately from scripts/mmm.py (hex-string BCD decoding, bytes.translate for
the >> 4 high-nibble amplitude extraction), compares byte for byte, and checks the index, the
manifest totals, the selection/skip bookkeeping and degeneracy limits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

SIZE = 49152
SHIFT4 = bytes(x >> 4 for x in range(256))
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAIL: {msg}")


def rederive(data: bytes, fname: str) -> bytes:
    if len(data) != SIZE:
        fail(f"{fname}: size {len(data)}")
    if len(fname) != 23 or not fname.startswith("BC840_") or not fname.endswith(".MMM") or not fname[6:19].isdigit():
        fail(f"bad file name {fname}")
    stamp = fname[6:19]  # YYYYDDDHHMMSS
    want_date = stamp[2:4] + stamp[4:7]
    start = int(stamp[7:9]) * 3600 + int(stamp[9:11]) * 60 + int(stamp[11:13])
    parts = []
    freq_expected = 100
    for blk_no in range(12):
        blk = data[blk_no * 4096:(blk_no + 1) * 4096]
        if blk[1] != 60 or blk[0] != (9 if blk_no == 0 else 8):
            fail(f"{fname} block {blk_no}: preface lead {blk[:2].hex()}")
        if "".join(str(d) for d in blk[3:8]) != want_date:
            fail(f"{fname} block {blk_no}: preface date")
        if blk[38] != 1 or blk[39] != 9:
            fail(f"{fname} block {blk_no}: upper frequency field {blk[38]}{blk[39]} != 19")
        hh, mm, ss = (int("".join(str(d) for d in blk[i:i + 2])) for i in (8, 10, 12))
        t = hh * 3600 + mm * 60 + ss
        if not start <= t <= start + 900:
            fail(f"{fname} block {blk_no}: preface time")
        if blk[4080] != 0x0E or any(blk[4081:4096]):
            fail(f"{fname} block {blk_no}: tail")
        for grp in range(30):
            o = 60 + 134 * grp
            if blk[o] != 1 or blk[o + 5] != 0:
                fail(f"{fname} block {blk_no} group {grp}: header")
            hexfreq = blk[o + 1:o + 3].hex()
            if not hexfreq.isdigit() or int(hexfreq) != freq_expected:
                fail(f"{fname} block {blk_no} group {grp}: frequency {hexfreq} != {freq_expected}")
            freq_expected += 5
            parts.append(blk[o + 6:o + 134].translate(SHIFT4))
    if freq_expected != 1900:
        fail(f"{fname}: frequency plan ends at {freq_expected - 5}")
    return b"".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    for opt in ("manifest", "sources", "downloads", "index", "data-root", "dataset-id"):
        ap.add_argument("--" + opt, required=True)
    a = ap.parse_args()
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    s = series[0]
    for key in ("representation_class", "natural_record_kind", "source_format", "source_field"):
        if not s.get(key):
            fail(f"manifest series lacks {key}")
    data_root = Path(a.data_root)
    downloads = Path(a.downloads)

    lines = Path(a.sources).read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    sources = [{k: ("" if v == "-" else v) for k, v in zip(header, ln.split("\t"))} for ln in lines[1:] if ln.strip()]
    selected = {r["filename"]: r for r in sources if r["status"] == "selected"}
    rejected = {}
    rej = downloads / "rejected.tsv"
    if rej.exists():
        for ln in rej.read_text(encoding="utf-8").splitlines():
            f, why = ln.split("\t", 1)
            rejected[f] = why
    if not set(rejected) <= set(selected):
        fail("rejected.tsv lists files that are not selected")
    if len(rejected) > max(5, len(selected) // 20):
        fail(f"{len(rejected)} rejected files exceed 5% of {len(selected)}")
    recorded = {}
    for ln in (downloads / "sha256.tsv").read_text(encoding="utf-8").splitlines():
        sha, f = ln.split("\t")
        recorded[f] = sha
    expected_files = sorted(set(selected) - set(rejected))
    if sorted(recorded) != expected_files:
        fail("sha256.tsv does not cover exactly the selected minus rejected files")

    rows = [json.loads(ln) for ln in Path(a.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if [r["sample_path"] for r in rows] != sorted(r["sample_path"] for r in rows):
        fail("index not sorted by sample_path")
    seen_files = []
    digests = set()
    total = 0
    global_hist = [0] * 16
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (a.dataset_id, s["id"], "uint", 8, "little", 1):
            fail(f"index row fields wrong: {r['sample_path']}")
        if not r["sample_path"].startswith(s["output_path"]):
            fail(f"sample outside output_path: {r['sample_path']}")
        fname = r["source_file"]
        src = selected.get(fname)
        if src is None:
            fail(f"{fname} is not a selected source")
        raw = (downloads / src["doy"] / fname).read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != recorded[fname] or (src.get("sha256") and sha != src["sha256"]) or sha != r["source_sha256"]:
            fail(f"{fname}: sha256 mismatch")
        want = rederive(raw, fname)
        got = (data_root / r["sample_path"]).read_bytes()
        if got != want:
            fail(f"{r['sample_path']}: bytes differ from independent re-derivation")
        if len(got) != 46080 or r["sample_size_bytes"] != len(got) or r["value_count"] != len(got):
            fail(f"{r['sample_path']}: size/value_count")
        hist = [0] * 16
        for v in got:
            hist[v] += 1
        if min(i for i, h in enumerate(hist) if h) != r["min"] or max(i for i, h in enumerate(hist) if h) != r["max"]:
            fail(f"{r['sample_path']}: index min/max")
        if sum(1 for h in hist if h) < 5 or max(hist) > 0.6 * len(got) or hist[0] > 0.05 * len(got):
            fail(f"{r['sample_path']}: degenerate amplitude distribution")
        for i, h in enumerate(hist):
            global_hist[i] += h
        digests.add(hashlib.sha256(got).hexdigest())
        seen_files.append(fname)
        total += len(got)
    if sorted(seen_files) != expected_files:
        fail("index does not cover exactly the validated downloads")
    if len(digests) != len(rows):
        fail("duplicate samples")
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if sum(1 for h in global_hist if h) < 12:
        fail("fewer than 12 distinct amplitude codes overall")
    print(f"verify ok: {len(rows)} samples, {total} bytes, {len(rejected)} rejected downloads; histogram {global_hist}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
