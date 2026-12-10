#!/usr/bin/env python3
"""Independent verifier for ooi_ce04osps_spkir_ocr507_irradiance_counts_u32.

Does not import the build decoder. Re-derives each sample with a different
algorithm: a regular-expression scan for port-agent type-1 headers of length
76/77 anywhere in the file (instead of a sequential frame walk), each
candidate validated (XOR, SATDI7 header, serial 0251, ASCII timer width, byte
sum, CRLF) and accepted only if it does not overlap the previous accepted
frame. The re-derived channel-planar uint32 LE bytes must equal the stored
sample byte for byte. Also checks the download plan hashes, the index rows,
the manifest totals, the day screen and degeneracy.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import operator
import re
import struct
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

DATASET_ID = "ooi_ce04osps_spkir_ocr507_irradiance_counts_u32"
SERIES = "spkir_ocr507_channel_counts_u32"
HDR_RE = re.compile(rb"\xa3\x9d\x7a\x01\x00[\x4c\x4d]")
NTP = 2208988800
N_CH = 7
MIN_FRAMES = 340_000
MIN_REF_EXCURSION = 1_000_000   # channel 3 (490 nm)
MIN_BG_EXCURSION = 100_000      # channels 1-5 (412-555 nm)
MIN_DISTINCT = 128
MAX_MODE_SHARE = 0.05
MAX_RUN = 1200


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def tsv(path: Path) -> list[dict]:
    lines = [l.rstrip("\n") for l in path.read_text().splitlines() if l.strip()]
    head = lines[0].split("\t")
    return [dict(zip(head, l.split("\t"))) for l in lines[1:]]


def rederive(raw: bytes):
    cols = [[] for _ in range(N_CH)]
    end = 0
    first = last = None
    for m in HDR_RE.finditer(raw):
        i = m.start()
        if i < end:
            continue
        L = raw[i + 5]  # 0x4c or 0x4d (high length byte is 0)
        fr = raw[i:i + L]
        if len(fr) != L:
            continue
        if functools.reduce(operator.xor, fr[:6] + fr[8:], 0) != (fr[6] << 8 | fr[7]):
            continue
        p = fr[16:]
        timer_len = 10 if L == 76 else 11
        timer = p[10:10 + timer_len]
        if (p[:10] != b"SATDI70251" or p[-2:] != b"\r\n" or sum(p[:-2]) % 256 != 0
                or timer.count(b".") != 1 or not timer.replace(b".", b"").isdigit()):
            continue
        base = 10 + timer_len + 2
        for c in range(N_CH):
            cols[c].append(int.from_bytes(p[base + 4 * c:base + 4 * c + 4], "big"))
        ts = int.from_bytes(fr[8:16], "big") / 4294967296.0 - NTP
        if first is None:
            first = ts
        last = ts
        end = i + L
    return cols, first, last


def screen(cols, first, last, day: str) -> dict:
    n = len(cols[0])
    if n < MIN_FRAMES:
        fail(f"{day}: {n} frames < {MIN_FRAMES}")
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc).timestamp()
    # 5 s edge tolerance: port-agent day files roll on the agent clock, so the
    # first frame is often stamped 0-2 s before 00:00 UTC.
    if not (-5 <= first - d0 <= 600 and 86400 - 600 <= last - d0 <= 86400 + 5):
        fail(f"{day}: frames do not span the UTC day ({first - d0:.3f} .. {last - d0:.3f} s)")
    exc = []
    for c in range(N_CH):
        col = cols[c]
        s = sorted(col)
        counts = {}
        for v in col:
            counts[v] = counts.get(v, 0) + 1
        if len(counts) < MIN_DISTINCT:
            fail(f"{day} ch{c + 1}: {len(counts)} distinct values")
        if max(counts.values()) / n > MAX_MODE_SHARE:
            fail(f"{day} ch{c + 1}: dominated by one value")
        run = best = 1
        for a, b in zip(col, col[1:]):
            run = run + 1 if a == b else 1
            best = max(best, run)
        if best > MAX_RUN:
            fail(f"{day} ch{c + 1}: stuck for {best} frames")
        exc.append(s[-1] - s[n // 10])
    if exc[2] < MIN_REF_EXCURSION:
        fail(f"{day}: 490 nm excursion {exc[2]} < {MIN_REF_EXCURSION}")
    if min(exc[:5]) < MIN_BG_EXCURSION:
        fail(f"{day}: a 412-555 nm channel excursion {min(exc[:5])} < {MIN_BG_EXCURSION}")
    return {"frames": n, "excursions": exc}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    if not root.is_absolute():
        root = Path(a.repo_root) / root
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest must declare exactly one primary series " + SERIES)
    ms = series[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("uint", 32, "little"):
        fail("manifest numeric type is not uint32 little-endian")

    sources = tsv(recipe / "sources.tsv")
    plan = {r["day"]: r for r in tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    by_day = {r["utc_day"]: r for r in index}
    if len(by_day) != len(index):
        fail("duplicate days in index")
    expected_days = [s["day"] for s in sources if plan.get(s["day"], {}).get("status") == "accepted"]
    if sorted(by_day) != sorted(expected_days):
        fail(f"index days {sorted(by_day)} != accepted plan days {sorted(expected_days)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{d}.bin" for d in expected_days):
        fail("sample directory contents differ from the index")
    if any(sample_dir.glob("*.part")):
        fail("partial sample files present")

    src_by_day = {s["day"]: s for s in sources}
    total_bytes = total_values = 0
    for day in expected_days:
        row = by_day[day]
        src = src_by_day[day]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                     ("sample_path", f"samples/{DATASET_ID}/{SERIES}/{day}.bin")):
            if row.get(k) != v:
                fail(f"{day}: index {k}={row.get(k)!r} != {v!r}")
        dl = root / "downloads" / DATASET_ID / src["filename"]
        raw = dl.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{day}: download size differs from sources.tsv")
        if hashlib.sha256(raw).hexdigest() != plan[day]["sha256"]:
            fail(f"{day}: download sha256 differs from download_plan.tsv")
        cols, first, last = rederive(raw)
        st = screen(cols, first, last, day)
        expect = b"".join(struct.pack("<%dI" % len(c), *c) for c in cols)
        sample = (root / row["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{day}: stored sample differs from independent re-derivation")
        n = st["frames"]
        if row["shape"] != [N_CH, n] or row["value_count"] != N_CH * n or row["sample_size_bytes"] != len(sample):
            fail(f"{day}: index shape/value_count/size inconsistent")
        if row["sha256"] != hashlib.sha256(sample).hexdigest():
            fail(f"{day}: index sha256 mismatch")
        if row["min"] != min(min(c) for c in cols) or row["max"] != max(max(c) for c in cols):
            fail(f"{day}: index min/max mismatch")
        total_bytes += len(sample)
        total_values += row["value_count"]
        print(f"verified day={day} frames={n} excursions_M={[round(e / 1e6, 3) for e in st['excursions']]}", flush=True)

    if ms["sample_count"] != len(expected_days):
        fail(f"manifest sample_count {ms['sample_count']} != realized {len(expected_days)}")
    if ms["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {ms['total_size_bytes']} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify_ok samples={len(expected_days)} bytes={total_bytes} values={total_values}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
