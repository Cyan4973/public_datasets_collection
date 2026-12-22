"""Independent verification for nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32.

Usage: verify_qms.py <recipe_dir> <data_dir>

Does not import samqms.py: the tables are re-parsed here with a separate
line-splitting parser (CRLF lines, comma fields, label-declared column
widths), the dead-run rule is re-applied, and every sample, index row and
manifest total is checked against the re-derived values.
"""
from __future__ import annotations

import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DID = "nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32"
SID = "qms_pulse_counter_u32"
FIELDS = ["TIME", '"DAC ID"', '"DAC VALUE"', '"PULSE COUNTER"', '"RF COUNTER"']
WIDTHS = [13, 8, 11, 15, 12]  # label BYTES per column
ZERO_MAX = 0.95
DISTINCT_MIN = 100
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")
U32 = "I" if array.array("I").itemsize == 4 else "L"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_value(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(\S+)", text, re.M)
    if not m:
        fail(f"label lacks {key}")
    return m.group(1).strip('"')


def reparse(tab: Path, lbl_text: str) -> list[int]:
    n_rows = int(label_value(lbl_text, "ROWS"))
    lines = tab.read_bytes().split(b"\r\n")
    if lines[-1] != b"":
        fail(f"{tab.name}: missing final CRLF")
    lines.pop()
    if len(lines) != n_rows + 1:
        fail(f"{tab.name}: {len(lines) - 1} data lines, label ROWS {n_rows}")
    head = [f.strip().decode("ascii") for f in lines[0].split(b",")]
    if head != FIELDS:
        fail(f"{tab.name}: header {head}")
    out = []
    append = out.append
    for i in range(1, len(lines)):
        parts = lines[i].split(b",")
        if len(parts) != 5 or len(parts[0]) != 13 or len(parts[3]) != 15 or [len(p) for p in parts] != WIDTHS:
            fail(f"{tab.name}: record {i} field widths {[len(p) for p in parts]}")
        tok = parts[3].lstrip(b" ")
        if not tok.isdigit():
            fail(f"{tab.name}: record {i} PULSE COUNTER {parts[3]!r} not an unsigned integer")
        v = int(tok)
        if v >= 1 << 32:
            fail(f"{tab.name}: record {i} PULSE COUNTER {v} outside uint32")
        append(v)
    del lines
    return out


def main() -> int:
    recipe, data = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    with open(recipe / "sources.tsv", encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    ddir = data / "downloads" / DID
    index_path = data / "index" / DID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {row.get("sample_path"): row for row in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    emitted, dropped = [], []
    seen_hash: set[str] = set()
    total_bytes = total_values = 0
    global_max = 0
    for r in sources:
        lbl = ddir / f"eid{r['eid']}" / f"{r['file_stem']}.lbl"
        lraw = lbl.read_bytes()
        if hashlib.sha256(lraw).hexdigest() != r["lbl_sha256"]:
            fail(f"{lbl.name}: label SHA-256 differs from pin")
        text = lraw.decode("ascii")
        if label_value(text, "MSL:SAM_EXPERIMENT_ID") != r["eid"] or "Solid sample pyrolysis" not in text:
            fail(f"{lbl.name}: not the pinned solid-sample pyrolysis experiment")
        vals = reparse(ddir / f"eid{r['eid']}" / f"{r['file_stem']}.tab", text)
        n = len(vals)
        zeros = vals.count(0)
        distinct = len(set(vals))
        if n == 0 or zeros / n > ZERO_MAX or distinct < DISTINCT_MIN:
            dropped.append(r["eid"])
            continue
        want_path = f"samples/{DID}/{SID}/{r['product']}.bin"
        row = by_path.get(want_path)
        if row is None:
            fail(f"{r['product']}: live run missing from index")
        if index[len(emitted)] is not row:
            fail(f"{r['product']}: index order differs from sources.tsv order")
        emitted.append(want_path)
        for k in REQUIRED_INDEX:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"]) != (DID, SID):
            fail(f"{r['product']}: index identity mismatch")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 32, "little", 4):
            fail(f"{r['product']}: wrong numeric declaration")
        blob = (data / want_path).read_bytes()
        if len(blob) != 4 * n or row["sample_size_bytes"] != len(blob) or row["value_count"] != n:
            fail(f"{r['product']}: size/count mismatch")
        got = array.array(U32)
        got.frombytes(blob)
        if sys.byteorder != "little":
            got.byteswap()
        if got.tolist() != vals:
            fail(f"{r['product']}: sample values differ from re-parsed PULSE COUNTER column")
        mn, mx = min(vals), max(vals)
        if mn == mx:
            fail(f"{r['product']}: constant sample")
        gt16 = sum(1 for v in vals if v > 65535)
        checks = {"min": mn, "max": mx, "distinct": distinct, "zero_count": zeros,
                  "zero_fraction": round(zeros / n, 6), "gt_65535_count": gt16,
                  "gt_65535_fraction": round(gt16 / n, 6)}
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{r['product']}: index {k}={row.get(k)!r}, re-derived {v!r}")
        h = hashlib.sha256(blob).hexdigest()
        if h in seen_hash or row.get("sha256") != h:
            fail(f"{r['product']}: duplicate sample or sha256 mismatch")
        seen_hash.add(h)
        if row.get("source_lidvid") != f"urn:nasa:pds:msl_sam:data_level0:{r['product']}::{r['version_id']}":
            fail(f"{r['product']}: source_lidvid mismatch")
        global_max = max(global_max, mx)
        total_bytes += len(blob)
        total_values += n

    if len(index) != len(emitted):
        fail(f"index has {len(index)} rows, re-derivation expects {len(emitted)} (dropped {len(dropped)})")
    on_disk = sorted(f"samples/{DID}/{SID}/{p.name}" for p in (data / "samples" / DID / SID).iterdir())
    if on_disk != sorted(emitted):
        fail("sample directory contents differ from the index")
    if global_max <= 65535:
        fail("no PULSE COUNTER value exceeds 65535: uint32 container not justified")

    series = manifest["series"]
    if len(series) != 1 or series[0]["id"] != SID:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["role"] != "primary" or s["numeric_kind"] != "uint" or s["bit_width"] != 32:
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
          f"max={global_max} dropped_dead_runs={len(dropped)} ({', '.join(dropped)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
