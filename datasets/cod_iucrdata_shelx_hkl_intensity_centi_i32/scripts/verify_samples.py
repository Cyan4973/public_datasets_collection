#!/usr/bin/env python3
"""Independently re-derive and check the COD IUCrData Fo^2 int32 samples.

Does not import the build parser: it re-locates the hkl text field with a
byte-level search, re-classifies every downloaded CIF, recomputes values with
int(round(float(field) * 100)) and compares them with the stored samples.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cod_iucrdata_shelx_hkl_intensity_centi_i32"
SERIES_ID = "iucrdata_shelx_fo2_intensity_centi_i32"
TWO_DEC = re.compile(rb"^ *-?\d*\.\d\d$")


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def rederive(raw: bytes, cod_id: str):
    """Return (reason, values). reason None means eligible."""
    if not re.search(rb"(?mi)^_journal_name_full[ \t]+['\"]?IUCrData['\"]?[ \t]*\r?$", raw):
        return "journal", None
    tags = list(re.finditer(rb"(?m)^[ \t]*_shelx_hkl_file[ \t]*\r?$", raw))
    if len(tags) != 1:
        return "no_or_multi_hkl", None
    # the opening ';' must be the next non-blank line after the tag
    m = re.compile(rb"\n(?:[ \t]*\r?\n)*;[ \t]*\r?\n").match(raw, tags[0].end())
    if not m:
        return "malformed", None
    start = m.end()
    m2 = re.compile(rb"\n;").search(raw, start - 1)
    if not m2:
        return "malformed", None
    block = raw[start:m2.start() + 1]
    outside = raw[:start] + raw[m2.start():]
    codes = {int(x) for x in re.findall(rb"(?mi)^\s*HKLF\s+(-?\d+)", outside)}
    if codes != {4}:
        return "hklf", None
    vals = []
    for ln in block.split(b"\n"):
        ln = ln.rstrip(b"\r")
        if not ln.strip():
            continue
        if ln.lstrip().startswith(b"_"):
            break
        try:
            h, k, l = int(ln[0:4]), int(ln[4:8]), int(ln[8:12])
        except ValueError:
            return "index", None
        if h == 0 and k == 0 and l == 0:
            break
        f = ln[12:20]
        if len(f) != 8 or not TWO_DEC.match(f):
            return "format", None
        if not re.match(rb"^ *-?\d*\.\d+$", ln[20:28]):
            return "sigma", None
        vals.append(int(round(float(f) * 100)))
    if len(vals) < 1000:
        return "small", None
    return None, vals


def main() -> int:
    data_dir = Path(os.environ.get("DATA_DIR", ".data"))
    recipe_dir = Path(sys.argv[1])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    ids = [x.strip() for x in (recipe_dir / "cod_iucrdata_ids.txt").read_text().split() if x.strip()]
    cif_dir = data_dir / "downloads" / DATASET_ID / "cif"
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text().splitlines() if x.strip()]
    by_id = {r["cod_id"]: r for r in rows}
    if len(by_id) != len(rows):
        fail("duplicate cod_id in index")

    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    digests = set()
    eligible = []
    counts = []
    total_bytes = 0
    for cod_id in ids:
        p = cif_dir / f"{cod_id}.cif"
        if not p.exists():
            if cod_id in by_id:
                fail(f"{cod_id} indexed but not downloaded")
            continue
        raw = p.read_bytes()
        reason, vals = rederive(raw, cod_id)
        if reason is None:
            eligible.append(cod_id)
        r = by_id.get(cod_id)
        if r is None:
            continue
        if reason is not None:
            fail(f"{cod_id} indexed but independently ineligible ({reason})")
        for k in required:
            if k not in r:
                fail(f"{cod_id} index missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"{cod_id} bad index typing")
        if r["source_sha256"] != hashlib.sha256(raw).hexdigest():
            fail(f"{cod_id} source hash changed since build")
        blob = (data_dir / r["sample_path"]).read_bytes()
        n = len(blob) // 4
        if len(blob) != r["sample_size_bytes"] or n != r["value_count"] or len(blob) % 4:
            fail(f"{cod_id} size mismatch")
        stored = list(struct.unpack(f"<{n}i", blob))
        if stored != vals:
            fail(f"{cod_id} stored values differ from independent re-derivation")
        if min(stored) != r["min"] or max(stored) != r["max"]:
            fail(f"{cod_id} min/max mismatch")
        if len(set(stored)) < 10:
            fail(f"{cod_id} degenerate sample")
        d = hashlib.sha256(blob).hexdigest()
        if d != r["sample_sha256"] or d in digests:
            fail(f"{cod_id} sample hash mismatch or duplicate sample")
        digests.add(d)
        counts.append(n)
        total_bytes += len(blob)

    missing = [c for c in eligible if c not in by_id]
    # eligible-but-unindexed is only allowed for exact duplicate payloads
    for c in missing:
        reason, vals = rederive((cif_dir / f"{c}.cif").read_bytes(), c)
        blob = struct.pack(f"<{len(vals)}i", *vals)
        if hashlib.sha256(blob).hexdigest() not in digests:
            fail(f"{c} independently eligible but not built")
    if len(rows) != len(counts):
        fail("index rows reference IDs outside the pinned list")

    counts.sort()
    total_values = sum(counts)
    median = counts[len(counts) // 2]
    if len(counts) < 100 or total_values < 10000 or median < 1000:
        fail(f"floor: samples={len(counts)} values={total_values} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(counts)}/{total_bytes}")
    print(json.dumps({"verified_samples": len(counts), "total_values": total_values,
                      "total_bytes": total_bytes, "median_values": median,
                      "min_values": counts[0], "max_values": counts[-1],
                      "duplicates_skipped": len(missing)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
