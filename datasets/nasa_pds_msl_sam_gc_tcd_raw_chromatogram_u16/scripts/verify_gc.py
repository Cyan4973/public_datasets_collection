"""Independent verification for nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16.

Usage: verify_gc.py <recipe_dir> <data_dir>

Does not import samgc.py: the tables are re-parsed here with a separate
line-splitting parser (CRLF lines, comma fields, label-declared column
widths), the quality rule is re-applied, and every sample, index row and
manifest total is checked against the re-derived values.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DID = "nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16"
SID = "gc1_tcd_low_gain_u16"
FIELDS = ["TIME", "GC1", "GC2", "GC3", '"TCD OFFSET"']
WIDTHS = [13, 5, 5, 5, 12]  # label BYTES per column
DOMINANT_MAX = 0.5
DISTINCT_MIN = 64
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_value(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(\S+)", text, re.M)
    if not m:
        fail(f"label lacks {key}")
    return m.group(1).strip('"')


def reparse(tab: Path, lbl_text: str) -> list[int]:
    n_records = int(label_value(lbl_text, "FILE_RECORDS"))
    lines = tab.read_bytes().split(b"\r\n")
    if lines[-1] != b"":
        fail(f"{tab.name}: missing final CRLF")
    lines = lines[:-1]
    if len(lines) != n_records:
        fail(f"{tab.name}: {len(lines)} lines, label FILE_RECORDS {n_records}")
    head = [f.strip().decode("ascii") for f in lines[0].split(b",")]
    if head != FIELDS:
        fail(f"{tab.name}: header {head}")
    out = []
    for i, line in enumerate(lines[1:], 1):
        parts = line.split(b",")
        if len(parts) != 5 or [len(p) for p in parts] != WIDTHS:
            fail(f"{tab.name}: record {i} field widths {[len(p) for p in parts]}")
        tok = parts[1].strip()
        if not tok.isdigit():
            fail(f"{tab.name}: record {i} GC1 {tok!r} not an unsigned integer")
        v = int(tok)
        if not 0 <= v <= 65535:
            fail(f"{tab.name}: record {i} GC1 {v} outside 0..65535")
        float(parts[0])  # TIME must parse
        out.append(v)
    return out


def main() -> int:
    recipe, data = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    with open(recipe / "sources.tsv", encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    ddir = data / "downloads" / DID
    index_path = data / "index" / DID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    expected = []  # (product, values) of runs that must be emitted, in sources order
    dropped = []
    for r in sources:
        lbl = ddir / f"eid{r['eid']}" / f"{r['file_stem']}.lbl"
        lraw = lbl.read_bytes()
        if hashlib.sha256(lraw).hexdigest() != r["lbl_sha256"]:
            fail(f"{lbl.name}: label SHA-256 differs from pin")
        text = lraw.decode("ascii")
        desc = re.sub(r"\s+", " ", re.search(r'SAM_GC_COLUMN_DESCRIPTION\s*=\s*"([^"]*)"', text).group(1)).strip()
        if ("no TCD" in desc) != (r["fetch_tab"] == "0"):
            fail(f"{r['product']}: fetch_tab flag disagrees with label '{desc}'")
        if r["fetch_tab"] == "0":
            continue
        vals = reparse(ddir / f"eid{r['eid']}" / f"{r['file_stem']}.tab", text)
        c = collections.Counter(vals)
        dom = c.most_common(1)[0][1] / len(vals)
        if dom > DOMINANT_MAX or len(c) < DISTINCT_MIN:
            dropped.append(r["product"])
            continue
        expected.append((r, vals))

    if len(index) != len(expected):
        fail(f"index has {len(index)} rows, re-derivation expects {len(expected)} (dropped {len(dropped)})")
    seen_hash = set()
    total_bytes = total_values = 0
    for row, (r, vals) in zip(index, expected):
        for k in REQUIRED_INDEX:
            if k not in row:
                fail(f"index row lacks {k}")
        want_path = f"samples/{DID}/{SID}/{r['product']}.bin"
        if (row["dataset_id"], row["series_id"], row["sample_path"]) != (DID, SID, want_path):
            fail(f"index identity mismatch for {r['product']}: {row['sample_path']}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail(f"{r['product']}: wrong numeric declaration")
        blob = (data / want_path).read_bytes()
        if len(blob) != 2 * len(vals) or row["sample_size_bytes"] != len(blob) or row["value_count"] != len(vals):
            fail(f"{r['product']}: size/count mismatch")
        got = struct.unpack(f"<{len(vals)}H", blob)
        if list(got) != vals:
            fail(f"{r['product']}: sample values differ from re-parsed GC1 column")
        if len(set(got)) < DISTINCT_MIN or min(got) == max(got):
            fail(f"{r['product']}: degenerate sample")
        if row.get("min") != min(vals) or row.get("max") != max(vals):
            fail(f"{r['product']}: index min/max mismatch")
        h = hashlib.sha256(blob).hexdigest()
        if h in seen_hash or row.get("sha256") != h:
            fail(f"{r['product']}: duplicate sample or sha256 mismatch")
        seen_hash.add(h)
        if row.get("source_lidvid") != f"urn:nasa:pds:msl_sam:data_level0:{r['product']}::{r['version_id']}":
            fail(f"{r['product']}: source_lidvid mismatch")
        total_bytes += len(blob)
        total_values += len(vals)

    on_disk = sorted(p.name for p in (data / "samples" / DID / SID).iterdir())
    if on_disk != sorted(f"{r['product']}.bin" for r, _ in expected):
        fail("sample directory contains files not in the index")

    series = [s for s in manifest["series"] if s["id"] == SID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["role"] != "primary" or s["numeric_kind"] != "uint" or s["bit_width"] != 16:
        fail("manifest series declaration mismatch")
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2]
    if total_values < 10000 and total_bytes < 100_000:
        fail("below aggregate floor")
    if median < 1000:
        fail(f"median sample {median} values below floor")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok: samples={len(index)} values={total_values} bytes={total_bytes} median_values={median} "
          f"dropped_quality={len(dropped)} ({', '.join(p[2:7] for p in dropped)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
