#!/usr/bin/env python3
"""Build int32 centi-unit Fo^2 intensity samples from downloaded COD IUCrData CIFs."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cod_shelx_hkl import parse_cif  # noqa: E402

DATASET_ID = "cod_iucrdata_shelx_hkl_intensity_centi_i32"
SERIES_ID = "iucrdata_shelx_fo2_intensity_centi_i32"
MIN_REFLECTIONS = 1000


def main() -> int:
    data_dir = Path(os.environ.get("DATA_DIR", ".data"))
    recipe_dir = Path(sys.argv[1])
    ids = [ln.strip() for ln in (recipe_dir / "cod_iucrdata_ids.txt").read_text().splitlines() if ln.strip()]
    cif_dir = data_dir / "downloads" / DATASET_ID / "cif"
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    if sample_dir.parent.exists():
        shutil.rmtree(sample_dir.parent)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    entries = []
    seen: dict[str, str] = {}
    status_counts: dict[str, int] = {}
    for cod_id in ids:
        path = cif_dir / f"{cod_id}.cif"
        if not path.exists():
            rec = {"cod_id": cod_id, "status": "not_downloaded"}
        else:
            raw = path.read_bytes()
            rec = parse_cif(raw, cod_id)
            rec["source_sha256"] = hashlib.sha256(raw).hexdigest()
            rec["source_bytes"] = len(raw)
            if rec["status"] == "invalid_cod_cif":
                print(f"fatal: invalid COD CIF {path}", file=sys.stderr)
                return 1
            if rec["status"] == "ok" and rec["reflections"] < MIN_REFLECTIONS:
                rec["status"] = "skip_below_1000_reflections"
            if rec["status"] == "ok":
                vals = rec.pop("values")
                payload = array("i", vals)
                if sys.byteorder != "little":
                    payload.byteswap()
                blob = payload.tobytes()
                assert len(blob) == 4 * len(vals)
                digest = hashlib.sha256(blob).hexdigest()
                if digest in seen:
                    rec["status"] = "skip_duplicate_of_" + seen[digest]
                elif len(set(vals)) < 10:
                    rec["status"] = "skip_degenerate"
                else:
                    seen[digest] = cod_id
                    out = sample_dir / f"cod_{cod_id}.bin"
                    out.write_bytes(blob)
                    rows.append({
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_path": str(out.relative_to(data_dir)),
                        "numeric_kind": "int",
                        "bit_width": 32,
                        "endianness": "little",
                        "element_size_bytes": 4,
                        "sample_size_bytes": len(blob),
                        "value_count": len(vals),
                        "cod_id": cod_id,
                        "cod_svn_revision": rec["svn_revision"],
                        "source_sha256": rec["source_sha256"],
                        "sample_sha256": digest,
                        "min": min(vals),
                        "max": max(vals),
                        "negative_count": sum(1 for v in vals if v < 0),
                        "hkl_terminated_by_000": rec["terminated"],
                        "hkl_ended_by_cif_tag_artifact": rec["ended_by_cif_tag"],
                    })
            rec.pop("values", None)
        status_counts[rec["status"]] = status_counts.get(rec["status"], 0) + 1
        entries.append(rec)

    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    cols = ["cod_id", "status", "svn_revision", "hklf", "reflections", "terminated",
            "ended_by_cif_tag", "blank_lines", "source_bytes", "source_sha256"]
    with open(filt_dir / "entries.tsv", "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for e in entries:
            fh.write("\t".join(str(e.get(c, "")) for c in cols) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "ids": len(ids),
        "samples": len(rows),
        "total_values": sum(counts),
        "total_bytes": 4 * sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "global_min": min((r["min"] for r in rows), default=None),
        "global_max": max((r["max"] for r in rows), default=None),
        "status_counts": status_counts,
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    if len(rows) < 100:
        print("fatal: fewer than 100 samples built", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
