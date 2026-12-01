#!/usr/bin/env python3
"""Build: one raw little-endian int32 sample per selected Bruker 1-D fid.

Re-derives the selection from the local acqus files (does not trust the
download-time list blindly), decodes each fid as DTYPA=0 int32 with BYTORDA=0
(little-endian), keeps the first TD values (the whole file here: size == 4*TD),
checks them against the acqus YMAX_a/YMIN_a, and writes them unchanged
(interleaved real/imaginary, digital-filter group-delay head included).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nmrxiv_zip import SERIES_IDS, local_relpath, parse_acqus, read_tsv, select  # noqa: E402

DATASET_ID = "nmrxiv_p62_bruker_800mhz_fid_i32"
EXPECTED = {"bruker800_1h_zg30_fid_i32": 18, "bruker800_13c_zgzrse_fid_i32": 18}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    members = dl / "members"
    sample_root = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "build_stats.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    all_rows = {r["name"]: r for r in read_tsv(dl / "zip" / "all_members.tsv")}
    acqus_rows = read_tsv(dl / "zip" / "acqus_candidates.tsv")
    chosen, tally = select(members, acqus_rows, all_rows)
    download_list = [(r["name"], r["series"], r["sample"]) for r in read_tsv(dl / "zip" / "selected_fids.tsv")]
    if download_list != [(c["name"], c["series"], c["sample"]) for c in chosen]:
        raise SystemExit("acqus-derived selection disagrees with the download-time selection")
    per = {s: sum(c["series"] == s for c in chosen) for s in SERIES_IDS}
    if per != EXPECTED:
        raise SystemExit(f"selected {per}, expected {EXPECTED}")

    for s in SERIES_IDS:
        (sample_root / s).mkdir(parents=True, exist_ok=True)
        for stale in (sample_root / s).glob("*"):
            stale.unlink()
    rows = []
    totals = {s: 0 for s in SERIES_IDS}
    digests = set()
    for entry in chosen:
        exp_dir = members / local_relpath(entry["name"]).rsplit("/", 1)[0]
        params = parse_acqus((exp_dir / "acqus").read_text(encoding="latin-1"))
        td = int(params["TD"])
        raw = (exp_dir / "fid").read_bytes()
        if len(raw) != entry["usize"] or len(raw) < 4 * td:
            raise SystemExit(f"{entry['sample']}: {len(raw)} bytes, TD={td}")
        if f"{zlib.crc32(raw) & 0xFFFFFFFF:08x}" != f"{entry['crc32']:08x}":
            raise SystemExit(f"{entry['sample']}: CRC32 differs from the central directory")
        if params["DTYPA"] != "0" or params["BYTORDA"] != "0":
            raise SystemExit(f"{entry['sample']}: DTYPA={params['DTYPA']} BYTORDA={params['BYTORDA']}")
        values = struct.unpack(f"<{td}i", raw[: 4 * td])
        vmin, vmax = min(values), max(values)
        if (vmin, vmax) != (int(params["YMIN_a"]), int(params["YMAX_a"])):
            raise SystemExit(f"{entry['sample']}: min/max {vmin}/{vmax} != acqus YMIN_a/YMAX_a {params['YMIN_a']}/{params['YMAX_a']}")
        distinct = len(set(values))
        if distinct < td // 4:
            raise SystemExit(f"{entry['sample']}: degenerate fid ({distinct} distinct values)")
        payload = struct.pack(f"<{td}i", *values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            raise SystemExit(f"{entry['sample']}: duplicate sample payload")
        digests.add(digest)
        path = sample_root / entry["series"] / f"{entry['sample']}.i32"
        path.write_bytes(payload)
        totals[entry["series"]] += len(payload)
        abs_sorted = sorted(abs(v) for v in values)
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": entry["series"],
                "sample_id": entry["sample"],
                "sample_path": str(path.relative_to(root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": td,
                "complex_points": td // 2,
                "layout": "interleaved_real_imaginary",
                "min": vmin,
                "max": vmax,
                "distinct_values": distinct,
                "median_abs": abs_sorted[td // 2],
                "frac_abs_gt_32767": round(sum(a > 32767 for a in abs_sorted) / td, 6),
                "sha256": digest,
                "source_member": entry["name"],
                "source_crc32": f"{entry['crc32']:08x}",
                "nuc1": params["NUC1"].strip("<>"),
                "pulprog": params["PULPROG"].strip("<>"),
                "solvent": params["SOLVENT"].strip("<>"),
                "td": td,
                "ns": int(params["NS"]),
                "ds": int(params["DS"]),
                "rg": float(params["RG"]),
                "sw_h": float(params["SW_h"]),
                "bf1": float(params["BF1"]),
                "decim": int(params["DECIM"]),
                "grpdly": float(params["GRPDLY"]),
                "de_us": float(params["DE"]),
                "acq_date_unix": int(params["DATE"]),
                "topspin": params["TOPSPIN"],
            }
        )
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "acqus_candidates": len(acqus_rows),
        "acqus_tally": tally,
        "selected": per,
        "total_size_bytes": totals,
        "total_values": {s: totals[s] // 4 for s in SERIES_IDS},
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
