#!/usr/bin/env python3
"""Independent verification of the nmrXiv P156 2-D processed spectra (2rr) samples.

Does not import the build code. Re-parses every downloaded parameter file with
its own reader, re-derives the expected sample set and series, re-decodes each
source 2rr with struct (honouring BYTORDP/DTYPP and the XDIM submatrix layout),
byte-compares it with the emitted sample, and checks the index and manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import tomllib
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "nmrxiv_p156_bruker_2d_processed_2rr_i32"
RULE = {
    "cosygpppqf": "cosy_magnitude_2rr_i32",
    "hmbcgpl2ndqf": "hmbc_magnitude_2rr_i32",
    "hmbcgplpndqf": "hmbc_magnitude_2rr_i32",
    "hsqcetgpsi2": "hsqc_edited_phase_2rr_i32",
    "noesygpphpp": "noesy_phase_2rr_i32",
    "noesygpph": "noesy_phase_2rr_i32",
}
EXPECTED = {"cosy_magnitude_2rr_i32": 34, "hmbc_magnitude_2rr_i32": 34, "hsqc_edited_phase_2rr_i32": 32, "noesy_phase_2rr_i32": 20}


def jcamp(path: Path) -> dict:
    text = path.read_text(encoding="latin-1")
    return dict(re.findall(r"^##\$(\w+)=[ \t]*([^\r\n]*?)[ \t]*$", text, flags=re.M))


def to_row_major(vals: tuple, si2: int, si1: int, xd2: int, xd1: int) -> list:
    """Independent de-tiling: index of matrix element (r, c) inside the submatrix stream."""
    nb2 = si2 // xd2
    out = []
    for r in range(si1):
        b1, rr = divmod(r, xd1)
        for c in range(si2):
            b2, cc = divmod(c, xd2)
            out.append(vals[((b1 * nb2 + b2) * xd1 + rr) * xd2 + cc])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    members = root / "downloads" / DATASET_ID / "members"
    errors: list[str] = []

    # Expected set straight from the local parameter files.
    expected: dict[str, tuple[str, Path, dict, dict]] = {}
    tally: Counter = Counter()
    for rr in sorted(members.glob("*/*/pdata/1/2rr")):
        exp = rr.parent.parent.parent
        a, a2 = jcamp(exp / "acqus"), jcamp(exp / "acqu2s")
        p, p2 = jcamp(rr.parent / "procs"), jcamp(rr.parent / "proc2s")
        pp = a.get("PULPROG", "").strip("<>")
        series = RULE.get(pp)
        bf1 = float(a.get("BF1", "0"))
        ok = series and a.get("PARMODE") == "1" and a.get("INSTRUM") == "<spect>" and 400 <= bf1 < 401 and a.get("NUC1") == "<1H>"
        tally[f"{pp} BF1={bf1:.0f} -> {series if ok else 'excluded'}"] += 1
        if not ok:
            continue
        sid = f"{exp.parent.name}__{exp.name}".replace(" ", "_")
        expected[sid] = (series, rr, p, p2)
    got_counts = Counter(v[0] for v in expected.values())
    if dict(got_counts) != EXPECTED:
        errors.append(f"parameter re-derivation found {dict(got_counts)}, expected {EXPECTED}")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen: set[str] = set()
    digests: set[str] = set()
    totals: Counter = Counter()
    counts: Counter = Counter()
    lane_hi = Counter()
    scanned = 0
    for row in rows:
        sid = row.get("sample_id")
        if sid in seen:
            errors.append(f"duplicate sample id {sid}")
        seen.add(sid)
        if sid not in expected:
            errors.append(f"unexpected sample {sid}")
            continue
        series, rr, p, p2 = expected[sid]
        if p.get("BYTORDP") != "0" or p.get("DTYPP") != "0":
            errors.append(f"{sid}: BYTORDP={p.get('BYTORDP')} DTYPP={p.get('DTYPP')}")
            continue
        si2, xd2, si1, xd1 = int(p["SI"]), int(p["XDIM"]), int(p2["SI"]), int(p2["XDIM"])
        n = si1 * si2
        for key, want in (("dataset_id", DATASET_ID), ("series_id", series), ("numeric_kind", "int"), ("bit_width", 32),
                          ("endianness", "little"), ("element_size_bytes", 4), ("value_count", n), ("sample_size_bytes", 4 * n),
                          ("shape", [si1, si2]), ("nc_proc", int(p["NC_proc"]))):
            if row.get(key) != want:
                errors.append(f"{sid}: index {key}={row.get(key)!r} want {want!r}")
        if row.get("sample_path") != f"samples/{DATASET_ID}/{series}/{sid}.i32":
            errors.append(f"{sid}: unexpected sample_path {row.get('sample_path')!r}")
        src = rr.read_bytes()
        if len(src) != 4 * n:
            errors.append(f"{sid}: source 2rr has {len(src)} bytes, want {4 * n}")
            continue
        if f"{zlib.crc32(src) & 0xFFFFFFFF:08x}" != row.get("source_crc32"):
            errors.append(f"{sid}: source CRC32 differs from the index")
        vals = struct.unpack(f"<{n}i", src)
        if xd2 != si2:
            vals = tuple(to_row_major(vals, si2, si1, xd2, xd1))
        sample = (root / row["sample_path"]).read_bytes()
        if sample != struct.pack(f"<{n}i", *vals):
            errors.append(f"{sid}: sample bytes differ from the decoded source 2rr")
            continue
        if hashlib.sha256(sample).hexdigest() != row.get("sha256"):
            errors.append(f"{sid}: sha256 mismatch")
        digests.add(row.get("sha256"))
        vmin, vmax = min(vals), max(vals)
        if (vmin, vmax) != (row.get("min"), row.get("max")):
            errors.append(f"{sid}: min/max mismatch")
        freq = Counter(vals)
        if len(freq) < 1000:
            errors.append(f"{sid}: degenerate ({len(freq)} distinct values)")
        if freq.most_common(1)[0][1] > 0.25 * n:
            errors.append(f"{sid}: one value fills more than 25% of the matrix")
        if max(abs(vmin), abs(vmax)) < 1 << 20:
            errors.append(f"{sid}: implausibly small spectrum")
        for v in vals[::64]:
            scanned += 1
            lane_hi[(v >> 24) & 0xFF] += 1
        totals[series] += len(sample)
        counts[series] += 1
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"{len(missing)} expected samples missing, e.g. {missing[:3]}")
    if len(digests) != len(rows):
        errors.append("duplicate sample payloads")
    on_disk = sorted((root / "samples" / DATASET_ID).glob("*/*"))
    if len(on_disk) != len(rows):
        errors.append(f"{len(on_disk)} files on disk vs {len(rows)} index rows")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(EXPECTED):
        errors.append(f"manifest series {sorted(mseries)} != {sorted(EXPECTED)}")
    for sid_, s in mseries.items():
        if s.get("sample_count") != counts.get(sid_, 0):
            errors.append(f"manifest {sid_} sample_count {s.get('sample_count')} != {counts.get(sid_, 0)}")
        if s.get("total_size_bytes") != totals.get(sid_, 0):
            errors.append(f"manifest {sid_} total_size_bytes {s.get('total_size_bytes')} != {totals.get(sid_, 0)}")

    for key in sorted(tally):
        print(f"param_tally {tally[key]:4d} {key}")
    for s in sorted(counts):
        print(f"series {s}: samples={counts[s]} bytes={totals[s]}")
    top_hi = ", ".join(f"0x{b:02x}:{c / max(scanned, 1):.3f}" for b, c in lane_hi.most_common(4))
    print(f"samples={len(rows)} total_bytes={sum(totals.values())} top_byte_lane_values=[{top_hi}]")
    if errors:
        for e in errors[:40]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


if __name__ == "__main__":
    main()
