"""Independent verifier for nasa_pds_msl_sam_tls_laser_scans_i16.

Does not import scripts/tls.py: labels are checked with regular expressions
(not ElementTree), table rows with a full-row regular expression (not
split/strip), and samples are re-encoded with struct ('<h') and compared
byte for byte. Re-applies the same content-reject and channel-quality rules
and requires the index, build summary and manifest totals to agree.

Usage: verify_tls.py <recipe_dir> <data_dir>
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

DID = "nasa_pds_msl_sam_tls_laser_scans_i16"
NAMES = [
    "SCAN INDEX",
    "SCIENCE DIRECT ABSOPRTION",
    "SCIENCE LOW GAIN HARMONIC ABSORPTION SPECTRA",
    "SCIENCE HIGH GAIN HARMONIC ABSORPTION SPECTRA",
    "REFERENCE CELL DIRECT ABSOPRTION",
    "REFERENCE CELL LOW GAIN HARMONIC ABSORPTION SPECTRA",
    "REFERENCE CELL HIGH GAIN HARMONIC ABSORPTION SPECTRA",
]
CHANNEL_FIELD = {  # channel -> 1-based PDS field_number
    "science_direct": 2, "science_harm_lowgain": 3, "science_harm_highgain": 4,
    "reference_direct": 5, "reference_harm_lowgain": 6, "reference_harm_highgain": 7,
}
EMIT = {
    "co2": list(CHANNEL_FIELD), "h2o": list(CHANNEL_FIELD),
    "ch4": ["science_direct", "science_harm_lowgain", "science_harm_highgain", "reference_direct"],
}
ROW_RE = re.compile(rb"^ *(\d+)" + rb", *(-?\d+)" * 6 + rb"$")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def check_label(text: str, r: dict) -> None:
    lid = re.search(r"<logical_identifier>([^<]+)</logical_identifier>", text)
    ver = re.search(r"<Identification_Area>.*?<version_id>([^<]+)</version_id>", text, re.S)
    if not lid or lid.group(1) != f"urn:nasa:pds:msl_sam:data_level0:{r['product']}":
        fail(f"{r['product']}: label LID")
    if not ver or ver.group(1) != r["version_id"]:
        fail(f"{r['product']}: label version")
    if f"<file_name>{r['file_stem']}.tab</file_name>" not in text:
        fail(f"{r['product']}: label file_name")
    if not re.search(r"<records>1024</records>", text) or not re.search(r"<fields>7</fields>", text):
        fail(f"{r['product']}: label records/fields")
    names = re.findall(r"<Field_Delimited>\s*<name>([^<]+)</name>", text)
    if names != NAMES:
        fail(f"{r['product']}: label field names {names}")


def decode(raw: bytes):
    """Return (columns, None) or (None, reason) for a content reject."""
    header = ",".join('"%s"' % n for n in NAMES).encode() + b"\r\n"
    if len(raw) != 288025 or not raw.startswith(header):
        fail("table size/header (should have been fatal in download)")
    lines = raw[len(header):].split(b"\r\n")
    if lines[-1] != b"":
        return None, "unterminated"
    lines = lines[:-1]
    if len(lines) != 1024:
        return None, f"{len(lines)} rows"
    cols = [[] for _ in range(7)]
    for i, line in enumerate(lines):
        m = ROW_RE.match(line)
        if not m:
            return None, f"row {i} malformed"
        vals = [int(g) for g in m.groups()]
        if vals[0] != i:
            return None, f"row {i} scan index"
        if any(v < -32768 or v > 32767 for v in vals[1:]):
            return None, f"row {i} outside int16"
        for k, v in enumerate(vals):
            cols[k].append(v)
    return cols, None


def main() -> int:
    recipe, data = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    ddir = data / "downloads" / DID
    index = [json.loads(l) for l in open(data / "index" / DID / "samples.jsonl", encoding="utf-8")]
    summary = json.loads((data / "filtered" / DID / "build_summary.json").read_text(encoding="utf-8"))

    expected = []  # (series_id, sample_path, values)
    rejects, dropped, dups = [], [], []
    seen: dict[str, str] = {}
    for r in rows:
        base = ddir / f"eid{r['eid']}" / r["file_stem"]
        check_label(Path(str(base) + ".xml").read_text(encoding="utf-8"), r)
        raw = Path(str(base) + ".tab").read_bytes()
        h = hashlib.sha256(raw).hexdigest()
        if h in seen:
            dups.append({"product": r["product"], "duplicate_of": seen[h], "tab_sha256": h})
            continue
        seen[h] = r["product"]
        cols, reason = decode(raw)
        if cols is None:
            rejects.append(r["product"])
            continue
        for ch in EMIT[r["gas"]]:
            vals = cols[CHANNEL_FIELD[ch] - 1]
            c = Counter(vals)
            sid = f"tls_{r['gas']}_{ch}_i16"
            if len(c) < 16 or c.most_common(1)[0][1] > 512:
                dropped.append((r["product"], sid))
                continue
            expected.append((sid, f"samples/{DID}/{sid}/{r['product']}.bin", vals))

    if len(rejects) > len(rows) // 100:
        fail(f"{len(rejects)} content rejects")
    if sorted(rejects) != sorted(x["product"] for x in summary["content_rejects"]):
        fail("content reject set differs from build summary")
    if sorted(dropped) != sorted((x["product"], x["series_id"]) for x in summary["dropped_channel_samples"]):
        fail("dropped channel-sample set differs from build summary")
    if dups != summary.get("duplicate_products"):
        fail("duplicate product list differs from build summary")
    if len(dups) != 119:
        fail(f"{len(dups)} duplicate products, expected 119")
    if len(index) != len(expected):
        fail(f"index rows {len(index)} != expected {len(expected)}")

    totals = defaultdict(lambda: [0, 0])
    series_values = defaultdict(set)
    blob_seen = defaultdict(dict)
    for row, (sid, path, vals) in zip(index, expected):
        if row["series_id"] != sid or row["sample_path"] != path:
            fail(f"index order/path mismatch at {path}")
        want = {"dataset_id": DID, "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": 2048, "value_count": 1024,
                "min": min(vals), "max": max(vals), "distinct_values": len(set(vals))}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{path}: index {k}={row.get(k)!r} expected {v!r}")
        if "float_format" in row:
            fail(f"{path}: float_format on int series")
        blob = (data / path).read_bytes()
        if blob != struct.pack("<1024h", *vals):
            fail(f"{path}: sample bytes differ from re-derived values")
        bh = hashlib.sha256(blob).digest()
        if bh in blob_seen[sid]:
            fail(f"{path}: identical bytes to {blob_seen[sid][bh]} in series {sid}")
        blob_seen[sid][bh] = path
        totals[sid][0] += 1
        totals[sid][1] += len(blob)
        if len(series_values[sid]) < 64:
            series_values[sid].update(vals[:64])

    declared = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    want_ids = {f"tls_{g}_{ch}_i16" for g, chs in EMIT.items() for ch in chs}
    if set(declared) != want_ids:
        fail(f"manifest primary series {sorted(declared)} != {sorted(want_ids)}")
    for sid, s in declared.items():
        n, b = totals.get(sid, [0, 0])
        if s["sample_count"] != n or s["total_size_bytes"] != b:
            fail(f"{sid}: manifest {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{b}")
        if n < 20:
            fail(f"{sid}: only {n} samples")
        if len(series_values[sid]) < 16:
            fail(f"{sid}: degenerate series")
        print(f"{sid}: samples={n} bytes={b}")
    print(f"verified samples={len(index)} bytes={sum(t[1] for t in totals.values())} "
          f"content_rejects={len(rejects)} duplicate_products={len(dups)} dropped_channel_samples={len(dropped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
