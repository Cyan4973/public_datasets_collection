#!/usr/bin/env python3
"""Independent verifier for dataverse_ampds2_submeter_apparent_power_factor_u8.

Does not import the build helper. For every meter in sources.tsv it:
  - re-parses the downloaded column subset with decimal.Decimal (exact), with
    the same missing-value policy as the build (empty/NaN/malformed fatal,
    values must be exact hundredths in [0, 1], header 'APF', exactly
    case_qnty rows);
  - recomputes the UNF v6 fingerprint with a Decimal-based formatter and
    compares it to the pinned DDI fingerprint (this also pins row order);
  - requires the sample .bin to equal the re-derived uint8 bytes exactly;
  - checks the index row (standard fields, min/max from stored bytes, sha256);
  - rejects constant series, byte-identical samples, and missing/extra files.
It checks manifest sample_count / total_size_bytes against the realized
output and reports (does not fail on) samples where one code holds >= 80%.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import os
import sys
import tomllib
from decimal import Decimal, InvalidOperation

INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
HUNDRED = Decimal(100)


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def unf_token(d: Decimal) -> str:
    # 7 significant digits, round-half-even (values here have <= 3 digits).
    if d == 0:
        return "+0.e+"
    sign = "-" if d < 0 else "+"
    d = abs(d)
    exp = d.adjusted()
    q = d.scaleb(-exp).quantize(Decimal("1.000000"))
    if q >= 10:
        exp += 1
        q = d.scaleb(-exp).quantize(Decimal("1.000000"))
    digits = str(q).replace(".", "").rstrip("0")
    es = ("+" if exp >= 0 else "-") + (str(abs(exp)) if exp else "")
    return f"{sign}{digits[0]}.{digits[1:]}e{es}"


def main() -> None:
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    dataset_id = manifest["dataset_id"]
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1:
        fail(f"expected exactly one primary series, found {len(primaries)}")
    series = primaries[0]
    series_id = series["id"]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("uint", 8, "little"):
        fail("manifest series is not uint8 little-endian")

    with open(os.path.join(recipe_dir, "sources.tsv"), newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    meters = [s["meter"] for s in sources]
    if len(set(meters)) != 21:
        fail(f"sources.tsv lists {len(set(meters))} distinct meters, expected 21")

    idx_path = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {}
    for r in index:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row lacks {k}: {r.get('sample_path')}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r

    sample_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    on_disk = sorted(n for n in os.listdir(sample_dir) if not n.startswith("."))
    expected_files = sorted(f"{m}.bin" for m in meters)
    if on_disk != expected_files:
        fail(f"sample files {on_disk} != expected {expected_files}")
    if len(index) != len(expected_files):
        fail(f"index has {len(index)} rows, expected {len(expected_files)}")

    dl = os.path.join(data_root, "downloads", dataset_id, "subsets")
    hashes = {}
    total = 0
    fill_warnings = []
    for src in sources:
        meter = src["meter"]
        n = int(src["case_qnty"])
        tab = os.path.join(dl, f"Electricity_{meter}_APF.tab")
        with open(tab, "rb") as fh:
            lines = fh.read().split(b"\n")
        if lines[-1] != b"":
            fail(f"{tab}: no trailing newline")
        lines = lines[:-1]
        if lines[0].rstrip(b"\r") != b"APF":
            fail(f"{tab}: bad header {lines[0][:30]!r}")
        if len(lines) - 1 != n:
            fail(f"{tab}: {len(lines) - 1} rows != {n}")
        h = hashlib.sha256()
        expect = bytearray(n)
        cache: dict[bytes, tuple[int, bytes]] = {}
        for i, s in enumerate(lines[1:]):
            s = s.rstrip(b"\r")
            hit = cache.get(s)
            if hit is None:
                if not s:
                    fail(f"{tab}: empty value at row {i + 1}")
                try:
                    d = Decimal(s.decode("ascii"))
                except (InvalidOperation, UnicodeDecodeError):
                    fail(f"{tab}: malformed value {s[:30]!r} at row {i + 1}")
                if not d.is_finite():
                    fail(f"{tab}: non-finite value at row {i + 1}")
                c = d * HUNDRED
                if c != c.to_integral_value():
                    fail(f"{tab}: {s!r} at row {i + 1} is not an exact hundredth")
                v = int(c)
                if not 0 <= v <= 100:
                    fail(f"{tab}: {s!r} at row {i + 1} outside [0, 1]")
                hit = (v, unf_token(d).encode("ascii") + b"\n\0")
                cache[s] = hit
            expect[i] = hit[0]
            h.update(hit[1])
        unf = "UNF:6:" + base64.b64encode(h.digest()[:16]).decode("ascii")
        if unf != src["apf_unf"]:
            fail(f"{meter}: recomputed UNF {unf} != pinned {src['apf_unf']}")

        rel = f"samples/{dataset_id}/{series_id}/{meter}.bin"
        with open(os.path.join(data_root, rel), "rb") as fh:
            got = fh.read()
        if got != bytes(expect):
            fail(f"{rel}: bytes differ from the re-derived APF hundredths")
        digest = hashlib.sha256(got).hexdigest()
        if digest in hashes:
            fail(f"{meter} byte-identical to {hashes[digest]}")
        hashes[digest] = meter
        counts = [0] * 101
        for b in got:
            counts[b] += 1
        distinct = sum(1 for c in counts if c)
        if distinct < 2:
            fail(f"{meter}: constant series")
        top = max(range(101), key=lambda k: counts[k])
        share = counts[top] / n
        if share >= 0.8:
            fill_warnings.append(f"{meter}:{top}:{share:.3f}")

        r = by_path.get(rel)
        if r is None:
            fail(f"no index row for {rel}")
        want = {"dataset_id": dataset_id, "series_id": series_id, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                "min": min(got), "max": max(got), "sha256": digest, "meter": meter,
                "source_unf": src["apf_unf"], "source_var_id": src["apf_var_id"]}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
        total += len(got)
        print(f"  ok {meter}: n={n} distinct={distinct} min={min(got)} max={max(got)} top={top} share={share:.4f} {unf}")

    if series["sample_count"] != len(sources):
        fail(f"manifest sample_count {series['sample_count']} != realized {len(sources)}")
    if series["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total}")
    print(f"fill_warnings (one code >= 80%, kept by policy): {', '.join(fill_warnings) or 'none'}")
    sizes = sorted(int(s["case_qnty"]) for s in sources)
    print(f"verify_summary samples={len(sources)} total_bytes={total} median_values={sizes[len(sizes) // 2]}")


if __name__ == "__main__":
    main()
