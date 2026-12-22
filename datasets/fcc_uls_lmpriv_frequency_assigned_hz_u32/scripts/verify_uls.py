#!/usr/bin/env python3
"""Independently re-derive and check the FCC ULS l_LMpriv frequency samples.

Does not import the build code. It has its own local-header parser and
inflater, converts MHz strings to Hz with integer string arithmetic (not
Decimal), re-implements the selection, missing-value policy and grant-year
pooling, and compares every sample byte for byte, plus the index and manifest.
"""
from __future__ import annotations

import argparse
import array
import collections
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "fcc_uls_lmpriv_frequency_assigned_hz_u32"
SERIES_ID = "frequency_assigned_hz_u32"
EXCL_SERVICES = ("RS", "PA", "PB", "IQ", "QQ")
MAX_OUT_OF_DOMAIN = 200
EXCL_CLASS_PREFIXES = ("MR", "LR", "WDX")
POOL_MIN = 1000
FILL_WARN = 0.80
MIN_DISTINCT = 50
U32_MAX = 4294967295


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def lines_of(span: Path, m: dict):
    raw = span.read_bytes()
    if raw[:4] != b"PK\x03\x04":
        fail(f"{span.name}: no local header signature")
    n, e = struct.unpack("<HH", raw[26:30])
    if raw[30:30 + n].decode("cp437") != m["name"]:
        fail(f"{span.name}: local header name mismatch")
    comp = memoryview(raw)[30 + n + e:30 + n + e + m["compressed_size"]]
    d = zlib.decompressobj(-15)
    crc, size, carry = 0, 0, ""
    step = 4 << 20
    for i in range(0, len(comp), step):
        out = d.decompress(comp[i:i + step])
        crc = zlib.crc32(out, crc)
        size += len(out)
        text = carry + out.decode("latin-1")
        parts = text.split("\n")
        carry = parts.pop()
        for p in parts:
            yield p.rstrip("\r")
    tail = d.flush()
    crc = zlib.crc32(tail, crc)
    size += len(tail)
    text = carry + tail.decode("latin-1")
    for p in text.split("\n"):
        if p:
            yield p.rstrip("\r")
    if crc != m["crc32"] or size != m["uncompressed_size"]:
        fail(f"{m['name']}: CRC/size mismatch after inflate ({crc:08x}/{size})")


def mhz_to_hz(s: str) -> int | None:
    """'154.28000000' -> 154280000, exact; None for a fractional-Hz value; junk is fatal."""
    whole, dot, frac = s.partition(".")
    if not (whole + frac).isdigit() or not (whole.isascii() and frac.isascii()):
        fail(f"bad frequency string {s!r}")
    frac = frac.ljust(6, "0")
    if frac[6:].strip("0"):
        return None
    return int(whole or "0") * 1_000_000 + int(frac[:6])


def grant_year(s: str) -> int | None:
    if len(s) != 10 or s[2] != "/" or s[5] != "/":
        return None
    mm, dd, yy = s[:2], s[3:5], s[6:]
    if not (mm.isdigit() and dd.isdigit() and yy.isdigit()):
        return None
    if not (1 <= int(mm) <= 12 and 1 <= int(dd) <= 31 and 1900 <= int(yy) <= 2099):
        return None
    return int(yy)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    a = ap.parse_args()

    meta = json.loads((a.downloads / "download_meta.json").read_text())
    hd = {}
    for line in lines_of(a.downloads / "HD.dat.span", meta["members"]["HD.dat"]):
        f = line.split("|")
        if len(f) == 59 and f[0] == "HD":
            hd[f[1]] = (f[6], grant_year(f[7]))
    per_year = collections.Counter()
    o_year = array.array("H")  # kept rows in FR order
    o_hz = array.array("I")
    excluded = collections.Counter()
    for line in lines_of(a.downloads / "FR.dat.span", meta["members"]["FR.dat"]):
        f = line.split("|")
        if len(f) != 30 or f[0] != "FR":
            excluded["ragged"] += 1
            continue
        h = hd.get(f[1])
        if h is None:
            excluded["no_hd"] += 1
            continue
        if h[0] in EXCL_SERVICES:
            excluded["service"] += 1
            continue
        if f[8].startswith(EXCL_CLASS_PREFIXES):
            excluded["class"] += 1
            continue
        if h[1] is None:
            excluded["no_grant_date"] += 1
            continue
        s = f[10].strip()
        if not s:
            excluded["blank_freq"] += 1
            continue
        hz = mhz_to_hz(s)
        if hz is None or hz > U32_MAX:
            excluded["out_of_domain"] += 1
            continue
        if hz == 0:
            excluded["zero_freq"] += 1
            continue
        o_year.append(h[1])
        o_hz.append(hz)
        per_year[h[1]] += 1
    print(f"re-derived kept={len(o_hz)} excluded={dict(excluded)}")
    if excluded["out_of_domain"] > MAX_OUT_OF_DOMAIN:
        fail(f"{excluded['out_of_domain']} out-of-domain frequencies (> {MAX_OUT_OF_DOMAIN})")

    # Grant-year pooling, re-implemented: walk years ascending, close a pool at >= POOL_MIN values.
    groups, cur, cnt = [], [], 0
    for y in sorted(per_year):
        cur.append(y)
        cnt += per_year[y]
        if cnt >= POOL_MIN:
            groups.append(cur)
            cur, cnt = [], 0
    if cur:
        groups[-1] += cur
    year_to_group = {y: gi for gi, g in enumerate(groups) for y in g}
    expected = [array.array("I") for _ in groups]
    for y, hz in zip(o_year, o_hz):
        expected[year_to_group[y]].append(hz)

    rows = [json.loads(l) for l in a.index.read_text().splitlines() if l.strip()]
    if len(rows) != len(groups):
        fail(f"index has {len(rows)} rows, re-derived {len(groups)} samples")
    names_on_disk = sorted(p.name for p in (a.data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    total_values = total_bytes = 0
    sizes = []
    for g, vals, row in zip(groups, expected, rows):
        name = f"grant_{g[0]}" if g[0] == g[-1] else f"grant_{g[0]}_{g[-1]}"
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        if row["sample_path"] != want_path:
            fail(f"index sample_path {row['sample_path']} != {want_path}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                     ("value_count", len(vals)), ("sample_size_bytes", 4 * len(vals)),
                     ("grant_year_first", g[0]), ("grant_year_last", g[-1]),
                     ("min_value", min(vals)), ("max_value", max(vals))):
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r}, expected {v!r}")
        arr = array.array("I", vals)
        if sys.byteorder == "big":
            arr.byteswap()
        blob = arr.tobytes()
        if (a.data_root / want_path).read_bytes() != blob:
            fail(f"{name}: sample bytes differ from the re-derivation")
        c = collections.Counter(vals)
        if len(c) < MIN_DISTINCT:
            fail(f"{name}: only {len(c)} distinct values (degenerate)")
        top_v, top_n = c.most_common(1)[0]
        if top_n / len(vals) >= FILL_WARN:
            print(f"WARNING fill: {name} value {top_v} Hz fills {top_n / len(vals):.1%}")
        total_values += len(vals)
        total_bytes += 4 * len(vals)
        sizes.append(len(vals))
    if names_on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail(f"stray or missing sample files on disk: {names_on_disk}")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_values < 10_000 or median < 1000:
        fail(f"below floor: total_values={total_values} median={median}")

    man = tomllib.loads(a.manifest.read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    pinned = [r for r in man["resources"] if r["id"] == "l_lmpriv_fr_hd_members"][0].get("snapshot_last_modified", "")
    if pinned == meta["last_modified"]:
        if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
            fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total_bytes}")
        print(f"manifest totals match the pinned snapshot ({pinned})")
    else:
        print(f"WARNING snapshot drift: manifest documents the weekly snapshot of {pinned!r}, local download is "
              f"{meta['last_modified']!r}; realized {len(rows)} samples / {total_bytes} bytes "
              f"(manifest {series['sample_count']} / {series['total_size_bytes']}). Update the manifest when re-pinning.")
    print(f"VERIFY OK samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
