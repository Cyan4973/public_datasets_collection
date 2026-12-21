#!/usr/bin/env python3
"""Independent verification for nasa_pds_mro_hirise_edr_red5_lut8_channel_dn_u8.

Does not import hirise.py. It parses each attached PDS3 label with its own nested
statement parser (OBJECT/GROUP aware, continuation lines joined), re-applies the label
eligibility rules, re-derives the IMAGE pixels with a separate record walk, applies the
same exclusion rule (DN 255 missing fraction >= 0.20, or fewer than 8 distinct DN), and
byte-compares every emitted sample. It also checks index rows, duplicates, constant
samples, the aggregate histogram, and manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_mro_hirise_edr_red5_lut8_channel_dn_u8"
SERIES_ID = "hirise_red5_ch0_bin2_lut8_dn_u8"
INDEX_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def parse_pds3(raw: bytes) -> dict:
    """Return {'': top-level dict, 'OBJECT:<name>': dict, ...}; GROUP members are folded into the parent."""
    text = raw[:32768].decode("ascii", errors="strict")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    statements, cur = [], None
    for line in text.split("\r\n"):
        if not line.strip():
            continue
        if re.match(r"^\s*[\^A-Z][A-Z0-9_:^]*\s*=", line) or line.strip() == "END":
            if cur is not None:
                statements.append(cur)
            cur = line.strip()
            if cur == "END":
                statements.append(cur)
                cur = None
                break
        elif cur is not None:
            cur += " " + line.strip()
    if not statements or statements[-1] != "END":
        fail("label END statement not found")
    out: dict[str, dict] = {"": {}}
    stack = [""]
    for st in statements[:-1]:
        key, _, val = st.partition("=")
        key, val = key.strip(), val.strip()
        if key == "OBJECT":
            stack.append("OBJECT:" + val)
            out.setdefault("OBJECT:" + val, {})
        elif key == "END_OBJECT":
            if stack[-1] != "OBJECT:" + val:
                fail(f"unbalanced END_OBJECT {val}")
            stack.pop()
        elif key in ("GROUP", "END_GROUP"):
            continue
        else:
            out[stack[-1]].setdefault(key, val)
    return out


def rederive(raw: bytes, product: str) -> tuple[bytes, int]:
    lab = parse_pds3(raw)
    top = lab[""]
    want_top = {"PRODUCT_ID": f'"{product}"', "INSTRUMENT_ID": '"HIRISE"', "TARGET_NAME": '"MARS"',
                "FILTER_NAME": '"RED"', "MRO:CHANNEL_NUMBER": "0", "MRO:BINNING": "2",
                "MRO:LOOKUP_TABLE_TYPE": '"STORED"', "MRO:STIMULATION_LAMP_FLAG": "(OFF, OFF, OFF)",
                "DATA_SET_ID": '"MRO-M-HIRISE-2-EDR-V1.0"'}
    for k, v in want_top.items():
        if top.get(k) != v:
            fail(f"{product}: label {k}={top.get(k)!r}, expected {v}")
    img = lab.get("OBJECT:IMAGE") or {}
    if (img.get("SAMPLE_BITS"), img.get("LINE_SAMPLES"), img.get("LINE_PREFIX_BYTES"),
            img.get("LINE_SUFFIX_BYTES"), img.get("MISSING_CONSTANT")) != ("8", "512", "18", "16", "16#FF#"):
        fail(f"{product}: IMAGE object geometry/encoding not 8-bit 512 + 18/16 prefix/suffix")
    nl, ns, pre, suf = int(img["LINES"]), 512, 18, 16
    rec = pre + ns + suf
    start = int(top["^IMAGE"].split()[0]) - 1
    gap_rows = int(lab["OBJECT:GAP_TABLE"]["ROWS"])
    if len(raw) != start + nl * rec + 8 * gap_rows:
        fail(f"{product}: file size {len(raw)} != ^IMAGE-1 + LINES*{rec} + GAP_ROWS*8")
    view = memoryview(raw)
    out = bytearray(nl * ns)
    for i in range(nl):
        out[i * ns:(i + 1) * ns] = view[start + i * rec + pre: start + i * rec + pre + ns]
    return bytes(out), nl


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    raw_dir = a.data_dir / "downloads" / DATASET_ID / "raw"
    with (a.recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    if len({s["product_id"] for s in sources}) != len(sources) or len({s["orb_dir"] for s in sources}) != len(sources):
        fail("sources.tsv has duplicate products or more than one product per orbit directory")

    index_path = a.data_dir / "index" / DATASET_ID / "samples.jsonl"
    entries = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {e["sample_path"]: e for e in entries}
    if len(by_path) != len(entries):
        fail("duplicate sample_path in index")

    expected, hashes, hist = [], set(), [0] * 256
    excluded = 0
    total = 0
    for s in sources:
        product = s["product_id"]
        raw = (raw_dir / f"{product}.IMG").read_bytes()
        if len(raw) != int(s["size_bytes"]) or hashlib.sha256(raw[:32768]).hexdigest() != s["label_sha256"]:
            fail(f"{product}: size or label SHA-256 differs from sources.tsv")
        px, nl = rederive(raw, product)
        if nl != int(s["lines"]):
            fail(f"{product}: LINES {nl} != sources.tsv {s['lines']}")
        counts = [px.count(bytes([v])) for v in range(256)]
        n = len(px)
        distinct = sum(1 for c in counts if c)
        if counts[255] / n >= 0.20 or distinct < 8:
            excluded += 1
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{product}.u8"
        p = a.data_dir / rel
        if not p.is_file() or p.read_bytes() != px:
            fail(f"{rel}: emitted bytes differ from independent re-derivation")
        digest = hashlib.sha256(px).hexdigest()
        if digest in hashes:
            fail(f"{rel}: duplicate sample")
        hashes.add(digest)
        e = by_path.get(rel)
        if e is None:
            fail(f"{rel}: missing from samples.jsonl")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
                "bit_width": 8, "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": n,
                "value_count": n}
        for k in INDEX_FIELDS:
            if e.get(k) != want[k]:
                fail(f"{rel}: index {k}={e.get(k)!r}, expected {want[k]!r}")
        lo = min(v for v in range(256) if counts[v])
        hi = max(v for v in range(256) if counts[v])
        if e.get("sha256") != digest or e.get("minimum") != lo or e.get("maximum") != hi:
            fail(f"{rel}: index sha256/min/max disagree")
        if abs(e.get("missing_fraction", -1) - counts[255] / n) > 1e-6:
            fail(f"{rel}: index missing_fraction disagrees")
        if lo == hi or max(counts[:255]) == 0:
            fail(f"{rel}: constant or all-missing sample")
        if max(counts) / n >= 0.80:
            fail(f"{rel}: one DN holds >= 80% of pixels")
        for v in range(256):
            hist[v] += counts[v]
        expected.append(rel)
        total += n

    if sorted(expected) != sorted(by_path):
        fail(f"index has {len(by_path)} rows, re-derivation expects {len(expected)}")
    on_disk = sorted(str(p.relative_to(a.data_dir)) for p in (a.data_dir / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(expected):
        fail("sample directory contents differ from expected sample set")
    levels = sum(1 for c in hist if c)
    share = max(hist) / sum(hist)
    if levels < 64 or share > 0.25:
        fail(f"aggregate histogram degenerate (levels={levels}, max share={share:.3f})")
    n = len(expected)
    if n < 20 or total > 1_000_000_000:
        fail(f"scope out of bounds: samples={n} bytes={total}")
    manifest = (a.recipe_dir / "manifest.toml").read_text(encoding="utf-8")
    mc = re.search(r"^sample_count\s*=\s*(\d+)", manifest, re.M)
    mt = re.search(r"^total_size_bytes\s*=\s*(\d+)", manifest, re.M)
    if not mc or int(mc.group(1)) != n or not mt or int(mt.group(1)) != total:
        fail(f"manifest sample_count/total_size_bytes disagree with realized {n} / {total}")
    print(f"verify summary samples={n} excluded={excluded} bytes={total} dn_levels={levels} "
          f"max_dn_share={share:.4f} missing_share={hist[255] / sum(hist):.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
