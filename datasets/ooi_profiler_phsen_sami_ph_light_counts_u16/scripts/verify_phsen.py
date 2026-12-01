#!/usr/bin/env python3
"""Independent verifier for ooi_profiler_phsen_sami_ph_light_counts_u16.

Does not import the build decoder. Re-derives every sample from the pinned
downloads with separately written container handling (port-agent deframer
with its own XOR check; text-wrapper removal in the documented order) and a
separately written SAMI-pH type-0A record scanner, re-applies the same
day-eligibility rules (>= 12 checksum-valid records, every kept word
<= 4095, median indicator dip >= 0.30 on both signal channels, no constant
channel), then checks byte equality with the emitted samples, index fields,
the absence of stray samples, manifest totals and degeneracy.
Same missing-value policy as the build: nothing is imputed; corrupt or
truncated records are skipped; ineligible days are not emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "ooi_profiler_phsen_sami_ph_light_counts_u16"
SERIES = "phsen_light_counts_u16"
EXPECTED_SOURCES = 18370
SYNC = b"\xa3\x9d\x7a"
PRINTABLE = set(range(0x20, 0x7F)) | {9, 10, 13}
CAND = re.compile(rb"\*[0-9A-Fa-f]{2}(?=E70A)")
BODY = re.compile(rb"E70A[0-9A-F]{458}")
MIN_RECORDS = 12
MIN_DIP = 0.30
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


class ContainerError(Exception):
    pass


def xor_fold(b: bytes) -> int:
    pad = (-len(b)) % 8
    words = struct.unpack(f"<{(len(b) + pad) // 8}Q", b + b"\0" * pad)
    acc = 0
    for w in words:
        acc ^= w
    out = 0
    for _ in range(8):
        out ^= acc & 0xFF
        acc >>= 8
    return out


def unframe(raw: bytes) -> bytes:
    out = []
    i = 0
    n = len(raw)
    while i < n:
        if not raw.startswith(SYNC, i):
            j = raw.find(SYNC, i)
            j = n if j < 0 else j
            if any(c not in PRINTABLE for c in raw[i:j]):
                raise ContainerError(f"binary bytes outside frames at {i}")
            i = j
            continue
        if n - i < 16:
            raise ContainerError("short frame header")
        ftype, flen, fck = struct.unpack_from(">BHH", raw, i + 3)
        if flen < 16 or i + flen > n:
            raise ContainerError("frame length")
        if xor_fold(raw[i:i + 6] + raw[i + 8:i + flen]) != fck:
            raise ContainerError(f"frame XOR at {i}")
        if ftype == 1:
            out.append(raw[i + 16:i + flen])
        i += flen
    return b"".join(out)


TEXT_STEPS = (
    re.compile(rb"\n?<OOI-CMD [^>\r\n]{0,64}>[^<]{0,200}</OOI-CMD>\n?"),
    re.compile(rb"<OOI-TS [^>\r\n]{0,64} (?:TS|XS)>\r?\n"),
    re.compile(rb"<\\OOI-TS>(?:\r?\n)?"),
    re.compile(rb"\n?#### at [0-9.]+, [^\r\n]{0,80}\r*\n"),
)


def stream_of(raw: bytes) -> bytes:
    if not raw:
        raise ContainerError("empty")
    if SYNC in raw:
        return unframe(raw)
    if any(c not in PRINTABLE for c in raw):
        raise ContainerError("binary bytes in text file")
    low = raw[:512].lower()
    if b"<html" in low or b"<!doctype" in low:
        raise ContainerError("html")
    s = raw
    for rx in TEXT_STEPS:
        s = rx.sub(b"", s)
    return s


def records(s: bytes) -> list[list[int]]:
    """108 light words of every checksum-valid type-0A record, stream order."""
    out = []
    resume = 0
    for m in CAND.finditer(s):
        k = m.start()
        if k < resume:
            continue
        seg = s[k + 3:k + 465]
        if not BODY.fullmatch(seg):
            continue
        b = bytes.fromhex(seg.decode())
        if sum(b[:230]) % 256 != b[230]:
            continue
        out.append([int.from_bytes(b[8 + 2 * j:10 + 2 * j], "big") for j in range(108)])
        resume = k + 465
    return out


def median(xs: list[float]) -> float:
    ys = sorted(xs)
    n = len(ys)
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2.0


def dip(r: list[int], ch: int) -> float:
    base = (r[ch] + r[ch + 4] + r[ch + 8] + r[ch + 12]) / 4.0
    if base <= 0:
        return 0.0
    return 1.0 - min(r[16 + ch + 4 * k] for k in range(23)) / base


def eligible(recs: list[list[int]]) -> str | None:
    if len(recs) < MIN_RECORDS:
        return "thin_day"
    if any(v > 4095 for r in recs for v in r):
        return "above_12bit"
    if median([dip(r, 1) for r in recs]) < MIN_DIP or median([dip(r, 3) for r in recs]) < MIN_DIP:
        return "no_indicator_response"
    for ch in range(4):
        if len({r[i] for r in recs for i in range(ch, 108, 4)}) < 2:
            return "constant_channel"
    return None


def tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir) if Path(a.data_dir).is_absolute() else Path(a.repo_root) / a.data_dir
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    sources = tsv(recipe / "sources.tsv")
    if len(sources) != EXPECTED_SOURCES:
        fail(f"sources.tsv has {len(sources)} rows, expected {EXPECTED_SOURCES}")
    dl = root / "downloads" / DATASET_ID
    plan = {r["filename"]: r for r in tsv(dl / "download_plan.tsv")}
    if set(plan) != {s["filename"] for s in sources}:
        fail("download_plan.tsv does not cover exactly the pinned sources")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
    by_source = {}
    for row in index:
        for k in REQUIRED_INDEX:
            if k not in row:
                fail(f"index row lacks {k}: {row.get('sample_path')}")
        if row["source_file"] in by_source:
            fail(f"duplicate index row for {row['source_file']}")
        by_source[row["source_file"]] = row

    excluded = Counter()
    seen_paths = set()
    all_vals = Counter()
    total_bytes = 0
    for src in sources:
        fn = src["filename"]
        p = dl / src["instrument"] / fn
        raw = p.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{fn}: size {len(raw)} != pinned {src['size_bytes']}")
        if hashlib.sha256(raw).hexdigest() != plan[fn]["sha256"]:
            fail(f"{fn}: sha256 differs from download_plan.tsv")
        if plan[fn]["etag"] != src["etag"]:
            fail(f"{fn}: plan ETag differs from sources.tsv")
        try:
            s = stream_of(raw)
            why = None
        except ContainerError as exc:
            if plan[fn]["status"] != "container_error":
                fail(f"{fn}: container error {exc} but plan status {plan[fn]['status']}")
            why = "container_error"
        if why is None:
            if plan[fn]["status"] != "ok":
                fail(f"{fn}: container decodes but plan status {plan[fn]['status']}")
            recs = records(s)
            why = eligible(recs)
        row = by_source.get(fn)
        if why is not None:
            excluded[why] += 1
            if row is not None:
                fail(f"{fn}: ineligible ({why}) but present in index")
            continue
        if row is None:
            fail(f"{fn}: eligible but missing from index")
        flat = [v for r in recs for v in r]
        expect = struct.pack(f"<{len(flat)}H", *flat)
        sp = root / row["sample_path"]
        got = sp.read_bytes()
        if got != expect:
            fail(f"{fn}: sample bytes differ from independent re-derivation")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES}/{src['instrument']}_{fn.split('_')[3]}.bin":
            fail(f"{fn}: unexpected sample_path {row['sample_path']}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(expect),
            "value_count": len(flat), "shape": [len(recs), 27, 4], "min": min(flat), "max": max(flat),
            "sha256": hashlib.sha256(expect).hexdigest(), "instrument": src["instrument"],
            "source_sha256": plan[fn]["sha256"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{fn}: index {k}={row.get(k)!r}, expected {v!r}")
        if len(set(flat)) < 16:
            fail(f"{fn}: degenerate sample ({len(set(flat))} distinct values)")
        seen_paths.add(sp.resolve())
        all_vals.update(flat)
        total_bytes += len(expect)

    on_disk = {q.resolve() for q in (root / "samples" / DATASET_ID / SERIES).iterdir()}
    if on_disk != seen_paths:
        fail(f"{len(on_disk - seen_paths)} stray and {len(seen_paths - on_disk)} missing sample files")
    if len(index) != len(seen_paths):
        fail("index has rows for files not re-derived")
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1:
        fail("manifest lacks the primary series")
    ms = series[0]
    if ms["sample_count"] != len(index) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("uint", 16, "little"):
        fail("manifest numeric type mismatch")
    if len(all_vals) < 1000 or max(all_vals) > 4095:
        fail(f"global value set implausible: distinct={len(all_vals)} max={max(all_vals)}")
    mode, mode_n = all_vals.most_common(1)[0]
    share = mode_n / sum(all_vals.values())
    if share > 0.05:
        fail(f"value {mode} dominates ({share:.3f})")
    print(f"verify_ok samples={len(index)} bytes={total_bytes} values={sum(all_vals.values())} "
          f"distinct={len(all_vals)} range={min(all_vals)}..{max(all_vals)} mode_share={share:.5f} "
          f"excluded={dict(sorted(excluded.items()))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
