#!/usr/bin/env python3
"""Independent verifier for nasa_pds_mer_mb_edr_moessbauer_spectra_i32.

Does not import mb.py. Re-reads every pinned product with a regex-based label
reader (START_BYTE / AXIS_ITEMS of MOESSBAUER_SPECTRA_1/_2) and a pad-to-int32
decoder (sign extension of each 3-byte LSB integer, then array('i')), re-applies
the same retention policy, and byte-compares every emitted sample. Checks index
fields, manifest totals, and rejects constant or degenerate output.

Usage: verify_mb.py <recipe_dir> <data_dir>
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "nasa_pds_mer_mb_edr_moessbauer_spectra_i32"
PRIMARY = ("mb_backscatter_counts_i32", "mb_reference_counts_i32")
AUX = "mb_spectrum_lifetime_i32"
WINDOWS = {"MOESSBAUER_SPECTRA_1": list(range(8, 14)), "MOESSBAUER_SPECTRA_2": list(range(1, 8))}
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def array_offsets(label: str) -> list[tuple[str, int, tuple[int, ...]]]:
    """Return [(name, file byte offset, axis items)] for the two spectrum arrays, label order."""
    label = re.sub(r"/\*.*?\*/", " ", label, flags=re.S)
    m = re.search(r'^\s*\^COLLECTION\s*=\s*"([^"]+)"\s*$', label, flags=re.M)
    if not m:
        fail("label ^COLLECTION is not a plain file pointer")
    out = []
    for blk in re.finditer(r"(?<!END_)OBJECT\s*=\s*ARRAY\b(.*?)END_OBJECT\s*=\s*ARRAY\b", label, flags=re.S):
        body = blk.group(1)
        nm = re.search(r'^\s*NAME\s*=\s*"?([A-Z0-9_]+)"?\s*$', body, flags=re.M)
        if not nm or nm.group(1) not in WINDOWS:
            continue
        sb = re.search(r"^\s*START_BYTE\s*=\s*(\d+)\s*$", body, flags=re.M)
        ax = re.search(r"^\s*AXIS_ITEMS\s*=\s*\(([^)]*)\)", body, flags=re.M)
        dt = re.search(r"DATA_TYPE\s*=\s*LSB_INTEGER\s+BYTES\s*=\s*3\b", body)
        if not (sb and ax and dt):
            fail(f"array {nm.group(1)} lacks START_BYTE/AXIS_ITEMS/3-byte LSB_INTEGER")
        out.append((nm.group(1), int(sb.group(1)) - 1, tuple(int(x) for x in ax.group(1).split(","))))
    if [o[0] for o in out] != ["MOESSBAUER_SPECTRA_1", "MOESSBAUER_SPECTRA_2"]:
        fail(f"spectrum arrays not found in label order: {[o[0] for o in out]}")
    return out


def decode24(buf: bytes) -> array:
    n = len(buf) // 3
    padded = bytearray(4 * n)
    padded[0::4] = buf[0::3]
    padded[1::4] = buf[1::3]
    padded[2::4] = buf[2::3]
    padded[3::4] = bytes(0xFF if b & 0x80 else 0 for b in buf[2::3])
    a = array("i")
    a.frombytes(bytes(padded))
    if sys.byteorder != "little":
        a.byteswap()
    return a


def keep(life: int, counts) -> str:
    if life == 0 and max(counts) == 0 and min(counts) == 0:
        return "empty"
    if life <= 0:
        return "drop"
    if min(counts) < 0 or max(counts) == 0:
        return "drop"
    srt = sorted(counts)
    if srt[-1] > 8 * srt[255] + 64:  # isolated high-byte corruption spike
        return "drop"
    return "keep"


def main() -> None:
    recipe, data = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    with open(recipe / "sources.tsv", encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    ddir = data / "downloads" / DATASET_ID
    expected: dict[str, dict[str, bytes]] = {s: {} for s in PRIMARY + (AUX,)}
    seen = set()
    dropped = 0
    corrupted: list[str] = []
    for r in plan:
        dat = (ddir / r["rover"] / r["dat_name"]).read_bytes()
        if len(dat) != 163840 or hashlib.md5(dat).hexdigest() != r["dat_md5"]:
            fail(f"{r['dat_name']}: size or MD5 mismatch")
        label = (ddir / r["rover"] / r["lbl_name"]).read_bytes().decode("latin-1")
        if not re.search(rf'PRODUCT_ID\s*=\s*"{r["product_id"]}"', label):
            fail(f"{r['lbl_name']}: PRODUCT_ID mismatch")
        back, ref, lb, lr = array("i"), array("i"), [], []
        decided = []
        for name, off, axes in array_offsets(label):
            if axes != (len(WINDOWS[name]), 5, 512):
                fail(f"{r['lbl_name']}: {name} axes {axes}")
            vals = decode24(dat[off:off + axes[0] * axes[1] * axes[2] * 3])
            for k in range(axes[0] * axes[1]):
                spec = vals[k * 512:(k + 1) * 512]
                decided.append((k % 5 == 4, spec[0], spec[1:], keep(spec[0], spec[1:])))
        nk = sum(1 for d in decided if d[3] == "keep")
        nd = sum(1 for d in decided if d[3] == "drop")
        if nk and nd >= nk:  # corrupted readout: drop it whole
            corrupted.append(r["product_id"])
            dropped += nd + nk
            continue
        dropped += nd
        for is_ref, life, counts, st in decided:
            if st != "keep":
                continue
            if is_ref:
                ref.extend(counts); lr.append(life)
            else:
                back.extend(counts); lb.append(life)
        if not back and not ref:
            continue
        key = hashlib.sha256(back.tobytes() + b"|" + ref.tobytes()).digest()
        if key in seen:
            continue
        seen.add(key)
        stem = f"{r['rover']}_{r['product_id'].lower()}.bin"
        for sid, a in ((PRIMARY[0], back), (PRIMARY[1], ref), (AUX, array("i", lb + lr))):
            if len(a):
                if sys.byteorder != "little":
                    a.byteswap()
                expected[sid][stem] = a.tobytes()

    rows = [json.loads(x) for x in (data / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_series: dict[str, dict[str, dict]] = {s: {} for s in expected}
    for row in rows:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row missing {k}")
        if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, "int", 32, "little", 4):
            fail(f"bad index typing {row['sample_path']}")
        if row["series_id"] not in by_series:
            fail(f"unknown series {row['series_id']}")
        by_series[row["series_id"]][Path(row["sample_path"]).name] = row
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, exp in expected.items():
        got = by_series[sid]
        if set(got) != set(exp):
            fail(f"{sid}: sample set differs (expected {len(exp)}, index {len(got)})")
        sdir = data / "samples" / DATASET_ID / sid
        on_disk = {p.name for p in sdir.glob("*.bin")}
        if on_disk != set(exp):
            fail(f"{sid}: files on disk differ from expectation")
        total = 0
        for name, b in exp.items():
            row = got[name]
            disk = (data / row["sample_path"]).read_bytes()
            if disk != b:
                fail(f"{sid}/{name}: bytes differ from independent re-derivation")
            if row["sample_size_bytes"] != len(b) or row["value_count"] != len(b) // 4:
                fail(f"{sid}/{name}: index size fields wrong")
            vals = array("i", b)
            if sys.byteorder != "little":
                vals.byteswap()
            if row.get("min") != min(vals) or row.get("max") != max(vals):
                fail(f"{sid}/{name}: index min/max wrong")
            if sid in PRIMARY:
                if len(vals) % 511:
                    fail(f"{sid}/{name}: not a whole number of 511-channel spectra")
                # Late-mission reference spectra are genuine low-count Poisson
                # data (values 0-6 after 57Co decay), so only constant or
                # near-constant output is rejected here.
                if min(vals) < 0 or len(set(vals)) < 3:
                    fail(f"{sid}/{name}: negative or degenerate sample")
                for i in range(0, len(vals), 511):
                    row_vals = vals[i:i + 511]
                    if max(row_vals) == 0 or max(row_vals) == min(row_vals):
                        fail(f"{sid}/{name}: all-zero or constant spectrum emitted")
            total += len(b)
        ms = mseries.get(sid)
        if ms is None:
            fail(f"{sid}: missing from manifest")
        if ms["sample_count"] != len(exp) or ms["total_size_bytes"] != total:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']}"
                 f" != realized {len(exp)}/{total}")
        if sid in PRIMARY:
            counts = sorted(len(b) // 4 for b in exp.values())
            if len(exp) < 20 or counts[len(counts) // 2] < 1000:
                fail(f"{sid}: below sample-count or median floor")
        print(f"verified series={sid} samples={len(exp)} bytes={total}")
    summary = json.loads((data / "filtered" / DATASET_ID / "build_summary.json").read_text())
    if len(summary["dropped_spectra"]) != dropped:
        fail(f"dropped spectra count {len(summary['dropped_spectra'])} != re-derived {dropped}")
    if [x["product_id"] for x in summary["corrupted_readouts"]] != corrupted:
        fail(f"corrupted readouts differ: {corrupted}")
    print(f"verify ok products={len(plan)} dropped_spectra={dropped} corrupted_readouts={len(corrupted)}")


if __name__ == "__main__":
    main()
