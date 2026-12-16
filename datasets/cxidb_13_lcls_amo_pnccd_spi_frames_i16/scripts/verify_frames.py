#!/usr/bin/env python3
"""Independent verification of cxidb_13_lcls_amo_pnccd_spi_frames_i16.

Differs from the build path where it can:
  * tar members are extracted with the stdlib tarfile module (not the manual
    ustar walk) and matched against the pinned names, offsets and sizes;
  * the decoded half-frames are cross-checked against each file's own stored
    /entry_1/instrument_1/detector_N/data_sum (congruent modulo 2**16);
  * the per-frame statistics and degeneracy rules are recomputed here with
    their own code (same thresholds as build), from the sample file bytes;
  * samples are byte-compared to the re-derived frames, and the sample
    directory, index rows, realized pins and manifest totals are checked.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cxi_h5 import H5File  # noqa: E402

DATASET_ID = "cxidb_13_lcls_amo_pnccd_spi_frames_i16"
SERIES_ID = "back_pnccd_frame_i16"
ROWS, COLS = 512, 1024
N = 2 * ROWS * COLS
DESCR = {3: "back pnCCD top half", 4: "back pnCCD bottom half"}
EXPECTED = 69


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    out = []
    for ln in lines[1:]:
        if ln.strip():
            out.append(dict(zip(head, ln.split("\t"))))
    return out


def stats(frame: bytes) -> dict:
    vals = struct.unpack(f"<{N}h", frame)
    hist: dict[int, int] = {}
    for v in vals:
        hist[v] = hist.get(v, 0) + 1
    mode_v = max(sorted(hist), key=lambda k: hist[k])
    ent = 0.0
    for c in hist.values():
        p = c / N
        ent -= p * math.log2(p)
    const_rows = sum(1 for r in range(2 * ROWS) if len(set(vals[r * COLS:(r + 1) * COLS])) == 1)
    return {
        "min": min(vals), "max": max(vals), "distinct": len(hist),
        "mode_fraction": round(hist[mode_v] / N, 6), "entropy_bits": round(ent, 4),
        "frac_abs_gt20": round(sum(c for k, c in hist.items() if k > 20 or k < -20) / N, 6),
        "constant_rows": const_rows, "mean": round(sum(vals) / N, 4),
    }


def degenerate(s: dict) -> list[str]:
    bad = []
    if s["min"] == s["max"]:
        bad.append("constant")
    if s["distinct"] < 32:
        bad.append("distinct<32")
    if s["mode_fraction"] > 0.5:
        bad.append("mode>0.5")
    if s["constant_rows"] > 64:
        bad.append("constant_rows>64")
    if s["max"] < 50:
        bad.append("max<50")
    return bad


def rederive(member: bytes) -> bytes:
    f = H5File(member)
    parts = []
    for k in (3, 4):
        base = f"entry_1/instrument_1/detector_{k}"
        if f.read_string(f"{base}/description") != DESCR[k]:
            fail(f"detector_{k} description mismatch")
        raw = f.read_int16_2d(f"{base}/data", (ROWS, COLS), (64, 128))
        total = sum(struct.unpack(f"<{ROWS * COLS}h", raw))
        if (total - f.read_int64_scalar(f"{base}/data_sum")) % 65536:
            fail(f"detector_{k} pixel sum not congruent to stored data_sum")
        parts.append(raw)
    return parts[0] + parts[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    sources = read_sources(Path(__file__).resolve().parent / "sources.tsv")
    if len(sources) != 23:
        fail(f"{len(sources)} pinned tars, expected 23")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_member = {(r["source_tar"], r["source_member"]): r for r in rows}
    if len(rows) != EXPECTED or len(by_member) != EXPECTED:
        fail(f"index has {len(rows)} rows ({len(by_member)} unique), expected {EXPECTED}")
    realized = {}
    rp = root / "filtered" / DATASET_ID / "realized_pins.tsv"
    for ln in rp.read_text().splitlines()[1:]:
        t, n, s = ln.split("\t")
        realized[t] = (int(n), s)
    seen_sha = set()
    checked = 0
    for src in sources:
        tar = src["tar"]
        prefix = (a.download_dir / f"{tar}.prefix").read_bytes()
        sha = hashlib.sha256(prefix).hexdigest()
        if len(prefix) != int(src["prefix_bytes"]):
            fail(f"{tar}: prefix length {len(prefix)} != pinned {src['prefix_bytes']}")
        if src["prefix_sha256"] not in ("-", sha):
            fail(f"{tar}: prefix sha256 != pinned")
        if realized.get(tar) != (len(prefix), sha):
            fail(f"{tar}: realized_pins.tsv disagrees with the prefix on disk")
        pinned = [m.rsplit(":", 2) for m in src["member_list"].split(";")]
        if src["half_rows"].split(",") != [str(ROWS)] * len(pinned):
            fail(f"{tar}: pinned half_rows {src['half_rows']} not all {ROWS}")
        tf = tarfile.open(fileobj=io.BytesIO(prefix), mode="r:")
        for name, off, size in pinned:
            ti = tf.next()
            if ti is None or not ti.isreg():
                fail(f"{tar}: tarfile found no regular member for {name}")
            if ti.name != f"{tar[:-4]}/{name}" or ti.size != int(size) or ti.offset != int(off):
                fail(f"{tar}: tarfile member {ti.name}@{ti.offset}/{ti.size} != pinned {name}@{off}/{size}")
            member = tf.extractfile(ti).read()
            if len(member) != int(size):
                fail(f"{tar}: member {name} truncated")
            frame = rederive(member)
            row = by_member.get((tar, name))
            if row is None:
                fail(f"{tar}:{name} missing from index")
            sample = root / row["sample_path"]
            data = sample.read_bytes()
            if data != frame:
                fail(f"{row['sample_path']} differs from the re-derived frame")
            fsha = hashlib.sha256(data).hexdigest()
            if fsha != row["frame_sha256"] or fsha in seen_sha:
                fail(f"{row['sample_path']}: sha mismatch or duplicate frame")
            seen_sha.add(fsha)
            s = stats(data)
            bad = degenerate(s)
            if bad:
                fail(f"{row['sample_path']}: degenerate ({', '.join(bad)})")
            for k, v in s.items():
                if row.get(k) != v:
                    fail(f"{row['sample_path']}: index {k}={row.get(k)} != recomputed {v}")
            expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                      "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                      "sample_size_bytes": 2 * N, "value_count": N}
            for k, v in expect.items():
                if row.get(k) != v:
                    fail(f"{row['sample_path']}: index {k}={row.get(k)} != {v}")
            if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
                fail(f"bad sample_path {row['sample_path']}")
            checked += 1
            print(f"ok {row['sample_path'].rsplit('/', 1)[1]} H={s['entropy_bits']} "
                  f"|v|>20={s['frac_abs_gt20']} range=[{s['min']},{s['max']}]")
    if checked != EXPECTED:
        fail(f"checked {checked} frames, expected {EXPECTED}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    indexed = sorted(r["sample_path"].rsplit("/", 1)[1] for r in rows)
    if on_disk != indexed:
        fail("sample directory does not match index")
    man = tomllib.loads(a.manifest.read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series back_pnccd_frame_i16")
    if prim[0]["sample_count"] != EXPECTED or prim[0]["total_size_bytes"] != EXPECTED * 2 * N:
        fail("manifest sample_count/total_size_bytes do not match realized output")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"verify ok: {checked} frames, {total} bytes, {len(seen_sha)} distinct")


if __name__ == "__main__":
    main()
