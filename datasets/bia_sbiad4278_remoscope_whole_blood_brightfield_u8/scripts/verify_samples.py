#!/usr/bin/env python3
"""Independent verification of the Remoscope frame samples.

Re-implements the central-directory walk and local-header strip (it does not
call the build's parser), re-extracts each frame from the downloaded member
range, byte-compares it with the emitted sample, recomputes CRC-32, SHA-256
and the frame statistics, and checks the index rows, the sample directory and
the manifest totals.  Applies the same frame acceptance thresholds as build
and download (>= 50 distinct values, value range >= 64, modal value <= 50 %).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "bia_sbiad4278_remoscope_whole_blood_brightfield_u8"
SERIES_ID = "remoscope_frame_u8"
H, W = 772, 1032
N = H * W
MIN_DISTINCT, MIN_RANGE, MAX_MODE_FRACTION = 50, 64, 0.5


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def cd_entries(cd: bytes):
    p = 0
    while p < len(cd):
        if cd[p:p + 4] != b"PK\x01\x02":
            fail(f"bad CD signature at {p}")
        flags, method = struct.unpack_from("<HH", cd, p + 8)
        crc, cs, us = struct.unpack_from("<3I", cd, p + 16)
        nl, el, cl = struct.unpack_from("<3H", cd, p + 28)
        lho = struct.unpack_from("<I", cd, p + 42)[0]
        name = cd[p + 46:p + 46 + nl].decode()
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, dl = struct.unpack_from("<HH", extra, q)
            if hid == 1:
                vals = [struct.unpack_from("<Q", extra, q + 4 + 8 * i)[0] for i in range(dl // 8)]
                it = iter(vals)
                if us == 0xFFFFFFFF:
                    us = next(it)
                if cs == 0xFFFFFFFF:
                    cs = next(it)
                if lho == 0xFFFFFFFF:
                    lho = next(it)
            q += 4 + dl
        yield name, flags, method, crc, cs, us, lho
        p += 46 + nl + el + cl


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe_dir), Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())

    pins = {}
    lines = (recipe / "stores_pinned.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        r = dict(zip(head, line.split("\t")))
        pins[r["experiment"]] = {k: int(v) for k, v in r.items() if k != "experiment"}
    frame_pins = {}
    fp = recipe / "frames_pinned.tsv"
    if fp.exists():
        for line in fp.read_text().splitlines()[1:]:
            if line.strip():
                exp, k, sha = line.split("\t")[:3]
                frame_pins[exp] = (int(k), sha)
        if set(frame_pins) != set(pins):
            fail("frames_pinned.tsv does not cover exactly the pinned stores")

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows, expected {len(pins)}")
    by_exp = {r["experiment"]: r for r in rows}
    if set(by_exp) != set(pins):
        fail("index experiments differ from pinned stores")
    listed = {Path(r["sample_path"]).name for r in rows}
    on_disk = {p.name for p in sample_dir.iterdir()}
    if listed != on_disk:
        fail(f"sample directory differs from index: extra={sorted(on_disk - listed)[:5]} missing={sorted(listed - on_disk)[:5]}")

    total = 0
    shas = set()
    means = []
    for exp in sorted(pins):
        pin, r = pins[exp], by_exp[exp]
        cd = (dl / "cd" / f"{exp}.cd.bin").read_bytes()
        if len(cd) != pin["cd_size"]:
            fail(f"{exp}: CD size")
        ents = list(cd_entries(cd))
        if len(ents) != pin["zip_entries"]:
            fail(f"{exp}: CD entry count")
        chunk_names = sorted(int(e[0].split(".")[2]) for e in ents if e[0].startswith("0.0."))
        if len(chunk_names) != pin["chunk_count"] or chunk_names[len(chunk_names) // 2] != pin["mid_chunk_index"]:
            fail(f"{exp}: chunk inventory differs from pins")
        k = r["chunk_index"]
        if abs(chunk_names.index(k) - len(chunk_names) // 2) > 4:
            fail(f"{exp}: chunk {k} too far from the middle present chunk")
        if exp in frame_pins and frame_pins[exp][0] != k:
            fail(f"{exp}: chunk {k} != pinned {frame_pins[exp][0]}")
        ent = next(e for e in ents if e[0] == f"0.0.{k}")
        _, flags, method, crc, cs, us, lho = ent
        if method != 0 or cs != N or us != N or flags & 9:
            fail(f"{exp}: chunk member not STORED {N} bytes")
        buf = (dl / "member" / f"{exp}.member.bin").read_bytes()
        if buf[:4] != b"PK\x03\x04":
            fail(f"{exp}: local signature")
        nl, el = struct.unpack_from("<HH", buf, 26)
        if buf[30:30 + nl].decode() != f"0.0.{k}" or struct.unpack_from("<H", buf, 8)[0] != 0:
            fail(f"{exp}: local name/method")
        data = buf[30 + nl + el:30 + nl + el + N]
        if len(data) != N or zlib.crc32(data) & 0xFFFFFFFF != crc:
            fail(f"{exp}: payload length/CRC")
        sample = (root / r["sample_path"]).read_bytes()
        if sample != data:
            fail(f"{exp}: sample bytes differ from the re-extracted chunk")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != r["sha256"] or f"{crc:08x}" != r["crc32"]:
            fail(f"{exp}: index sha256/crc32 mismatch")
        if exp in frame_pins and frame_pins[exp][1] != sha:
            fail(f"{exp}: sha256 differs from frames_pinned.tsv")
        if sha in shas:
            fail(f"{exp}: duplicate frame")
        shas.add(sha)
        hist = [0] * 256
        for v in sample:
            hist[v] += 1
        present = [i for i in range(256) if hist[i]]
        mode = max(range(256), key=hist.__getitem__)
        mean = sum(i * c for i, c in enumerate(hist)) / N
        distinct = len(present)
        if distinct < MIN_DISTINCT or present[-1] - present[0] < MIN_RANGE or hist[mode] / N > MAX_MODE_FRACTION:
            fail(f"{exp}: degenerate frame (distinct={distinct}, range={present[0]}-{present[-1]}, mode share={hist[mode] / N:.3f})")
        if (r["min"], r["max"], r["distinct"], r["mode"]) != (present[0], present[-1], distinct, mode) or abs(r["mean"] - mean) > 1e-3:
            fail(f"{exp}: index statistics mismatch")
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                         ("sample_size_bytes", N), ("value_count", N)):
            if r.get(key) != val:
                fail(f"{exp}: index {key}={r.get(key)!r}")
        # rows must differ (a constant or row-repeated frame would be degenerate)
        rows_distinct = len({sample[i * W:(i + 1) * W] for i in range(H)})
        if rows_distinct < H * 0.9:
            fail(f"{exp}: only {rows_distinct} distinct rows")
        total += len(sample)
        means.append(mean)

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {len(rows)}/{total}")
    print(f"verified samples={len(rows)} total_bytes={total} frame_mean_DN={min(means):.2f}..{max(means):.2f}")


if __name__ == "__main__":
    main()
