#!/usr/bin/env python3
"""Build: emit every conforming Bruker autoflex flex `fid` transient as one
little-endian int32 sample (stdlib only; zipfile-based reader).

A fid is kept when its sibling `acqus` (JCAMP-DX parameter file) carries the
pinned acquisition parameters in ACQ_PINS. Non-conforming fids are dropped by
those parameters only, never by their values, and are listed in the stats.
A conforming fid whose bytes are identical to an already-kept fid (the same
spot re-saved under a later replicate folder seconds later) is dropped as an
exact duplicate; the first occurrence in processing order is kept.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "pride_pxd058240_autoflex_maldi_tof_fid_counts_i32"
SERIES_ID = "autoflex_maldi_tof_fid_counts_i32"
FID_RE = re.compile(r"^([^/]+)/([^/]+)/1/1Ref/fid$")
PARAM_RE = re.compile(r"^##\$([A-Za-z0-9_]+)=[ \t]*(.*?)[ \t]*$")
ACQ_PINS = {
    "BYTORDA": "0",
    "TD": "177152",
    "DW": "0.2",
    "NoSHOTS": "10000",
    "INSTRUM": "<C71AUTOFLEX>",
    "InstrID": "<8264320.00736>",
    "DIGTYP": "16",
    "DELAY": "32932",
}
RECORDED = ["AQ_mod", "AQ_DATE", "SPOTNO", "ACQMETH"]
TD = 177152


def load_zip_names(pins: Path) -> list[str]:
    names = []
    for line in pins.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            names.append(line.split("\t")[0])
    return names


def parse_acqus(text: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for line in text.splitlines():
        m = PARAM_RE.match(line)
        if m and m.group(1) not in params:
            params[m.group(1)] = m.group(2)
    return params


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if out_dir.exists():
        for old in out_dir.glob("*.bin"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    dropped = []
    per_zip = {}
    aq_mod_counts: dict[str, int] = {}
    fid_equals_1r = 0
    seen: dict[str, str] = {}
    for zip_name in load_zip_names(Path(args.pins)):
        zip_path = downloads / zip_name
        if not zip_path.is_file():
            raise SystemExit(f"missing local zip {zip_path}; run download.sh first")
        stem = zip_name[: -len(".zip")].replace("BoNTA-", "")
        kept = 0
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
            for name in sorted(names):
                m = FID_RE.match(name)
                if not m:
                    continue
                folder, spot = m.group(1), m.group(2)
                acqus_name = name[: -len("fid")] + "acqus"
                if acqus_name not in names:
                    dropped.append({"zip": zip_name, "member": name, "reason": "no sibling acqus"})
                    continue
                params = parse_acqus(zf.read(acqus_name).decode("latin-1"))
                mismatches = {k: params.get(k) for k, v in ACQ_PINS.items() if params.get(k) != v}
                if mismatches:
                    dropped.append({"zip": zip_name, "member": name, "reason": "acqus mismatch", "params": mismatches})
                    continue
                raw = zf.read(name)
                if len(raw) != 4 * TD:
                    dropped.append({"zip": zip_name, "member": name, "reason": f"length {len(raw)} != 4*TD"})
                    continue
                r1_name = name[: -len("fid")] + "pdata/1/1r"
                if r1_name in names and zf.read(r1_name) == raw:
                    fid_equals_1r += 1
                digest = hashlib.sha256(raw).hexdigest()
                if digest in seen:
                    dropped.append(
                        {
                            "zip": zip_name,
                            "member": name,
                            "reason": "exact byte duplicate of an earlier kept fid",
                            "duplicate_of": seen[digest],
                            "aq_date": params.get("AQ_DATE"),
                        }
                    )
                    continue
                seen[digest] = f"{zip_name}:{name}"
                values = array.array("i")
                values.frombytes(raw)  # BYTORDA=0 means little-endian on disk
                if sys.byteorder != "little":
                    values.byteswap()
                if values.itemsize != 4:
                    raise SystemExit("platform int is not 32-bit")
                vmin, vmax = min(values), max(values)
                above = sum(1 for v in values if v > 32767)
                negatives = sum(1 for v in values if v < 0)
                sorted_vals = sorted(values)
                median = sorted_vals[len(sorted_vals) // 2]
                out_name = f"{stem}__{folder}__{spot}.bin"
                out_path = out_dir / out_name
                out_bytes = values.tobytes() if sys.byteorder == "little" else raw
                out_path.write_bytes(out_bytes)
                aq = params.get("AQ_mod", "")
                aq_mod_counts[aq] = aq_mod_counts.get(aq, 0) + 1
                rows.append(
                    {
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_path": str(out_path.relative_to(data_root)),
                        "numeric_kind": "int",
                        "bit_width": 32,
                        "endianness": "little",
                        "element_size_bytes": 4,
                        "sample_size_bytes": len(out_bytes),
                        "value_count": len(values),
                        "source_zip": zip_name,
                        "source_member": name,
                        "spot": spot,
                        "acqus": {k: params.get(k) for k in RECORDED},
                        "min": vmin,
                        "max": vmax,
                        "median": median,
                        "values_above_32767": above,
                        "negative_values": negatives,
                        "sha256": hashlib.sha256(out_bytes).hexdigest(),
                    }
                )
                kept += 1
        per_zip[zip_name] = kept
        print(f"zip={zip_name} kept={kept}", flush=True)

    if not rows:
        raise SystemExit("no conforming fids found")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("internal error: duplicate sample content survived dedup")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    maxima = sorted(r["max"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "acq_pins": ACQ_PINS,
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "per_zip_kept": per_zip,
        "dropped": dropped,
        "aq_mod_counts": aq_mod_counts,
        "fid_byte_identical_to_pdata_1r": fid_equals_1r,
        "global_min": min(r["min"] for r in rows),
        "global_max": maxima[-1],
        "sample_max_min": maxima[0],
        "sample_max_median": maxima[len(maxima) // 2],
        "samples_with_max_above_65535": sum(1 for m in maxima if m > 65535),
        "fraction_values_above_32767": sum(r["values_above_32767"] for r in rows) / sum(r["value_count"] for r in rows),
        "negative_values_total": sum(r["negative_values"] for r in rows),
        "distinct_sha256": len({r["sha256"] for r in rows}),
        "exact_duplicates_dropped": sum(1 for d in dropped if d["reason"].startswith("exact byte duplicate")),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped"}, sort_keys=True))
    print(f"dropped={len(dropped)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    build(ap.parse_args())


if __name__ == "__main__":
    main()
