#!/usr/bin/env python3
"""Independent verifier for nasa_pds_m2020_rimfax_shallow_sweep_i16.

Does not import scripts/rimfax.py: the labels are read with regular
expressions and the DAT tables with struct ('>h'), then every sample, the
index rows, the quality policy and the manifest totals are re-checked.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import struct
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_rimfax_shallow_sweep_i16"
SERIES_ID = "rimfax_config26_traverse_sweep_i16"
STEPS = 305
LABEL_EXPECT = {
    "mars2020:config_id": "26", "mars2020:gate_frequency": "12.5", "mars2020:number_of_samples": "305",
    "mars2020:number_of_sweeps": "32", "mars2020:start_frequency": "150", "mars2020:stop_frequency": "1200",
    "mars2020:sweep_time": "3.125", "mars2020:rx_attenuation": "31", "mars2020:tx_attenuation": "31",
    "mars2020:calibration": "false", "mars2020:receive_only": "false", "mars2020:lis_soundings": "0",
    "mars2020:rx_delay": "0", "mars2020:tx_delay": "0",
    "record_length": "610", "repetitions": "305", "data_type": "SignedMSB2", "field_length": "2",
    "field_location": "1", "group_location": "1", "group_length": "610",
    "msn_surface:product_completion_status": "COMPLETE_CHECKSUM_PASS",
}


def tag(label: str, name: str) -> list[str]:
    return re.findall(r"<%s(?:\s[^>]*)?>\s*([^<]*?)\s*</%s>" % (re.escape(name), re.escape(name)), label)


def one(label: str, name: str) -> str:
    vals = tag(label, name)
    if len(vals) != 1:
        raise SystemExit(f"label has {len(vals)} <{name}> elements")
    return vals[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe, root = Path(args.recipe_dir), Path(args.data_root).resolve()
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("int", 16, "little"):
        raise SystemExit("manifest type mismatch")
    with open(recipe / "sources.tsv", encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    ddir = root / "downloads" / DATASET_ID
    sdir = root / ser["output_path"]
    index_rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        raise SystemExit("duplicate sample_path in index")

    expected_paths, rejected = set(), []
    total_bytes = total_values = 0
    sols = set()
    for src in sources:
        dat = (ddir / src["dat_name"]).read_bytes()
        label_raw = (ddir / src["xml_name"]).read_bytes()
        label = label_raw.decode("utf-8")
        if hashlib.md5(dat).hexdigest() != src["dat_md5"] or hashlib.md5(label_raw).hexdigest() != src["xml_md5"]:
            raise SystemExit(f"{src['dat_name']}: MD5 mismatch")
        for k, v in LABEL_EXPECT.items():
            if one(label, k) != v:
                raise SystemExit(f"{src['xml_name']}: {k}={one(label, k)!r}, expected {v!r}")
        records = int(one(label, "records"))
        if one(label, "file_name") != src["dat_name"] or one(label, "offset") != "0":
            raise SystemExit(f"{src['xml_name']}: file_name/offset mismatch")
        if int(one(label, "mars2020:number_of_soundings")) != records or int(one(label, "mars2020:group_spacing")) <= 0:
            raise SystemExit(f"{src['xml_name']}: not a traverse sounding table")
        if records * STEPS * 2 != len(dat) or str(records) != src["records"]:
            raise SystemExit(f"{src['dat_name']}: {len(dat)} bytes != records {records} x 305 x 2")
        values = struct.unpack(f">{records * STEPS}h", dat)
        counts = collections.Counter(values)
        dominant = counts.most_common(1)[0][1] / len(values)
        const_rows = sum(1 for i in range(records) if len(set(values[i * STEPS:(i + 1) * STEPS])) == 1)
        if len(counts) < 64 or dominant > 0.5 or const_rows * 2 > records:
            rejected.append(src["product_id"])
            continue
        path = f"{ser['output_path'].rstrip('/')}/{int(src['ordinal']):04d}_{src['product_id']}.bin"
        expected_paths.add(path)
        payload = struct.pack(f"<{len(values)}h", *values)
        out = (root / path).read_bytes()
        if out != payload:
            raise SystemExit(f"{path}: sample bytes differ from independent decode")
        row = by_path.get(path)
        if row is None:
            raise SystemExit(f"{path}: missing from index")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(payload),
                "value_count": len(values), "min": min(values), "max": max(values),
                "distinct_values": len(counts), "constant_rows": const_rows, "soundings": records,
                "sha256": hashlib.sha256(payload).hexdigest()}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{path}: index {k}={row.get(k)!r}, expected {v!r}")
        total_bytes += len(payload)
        total_values += len(values)
        sols.add(int(src["sol"]))
    if set(by_path) != expected_paths:
        raise SystemExit("index rows differ from the expected sample set")
    on_disk = {str(p.resolve().relative_to(root)) for p in sdir.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        raise SystemExit(f"sample directory holds {len(on_disk)} files, expected {len(expected_paths)}")
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))
    if sorted(r["product_id"] for r in summary["quality_rejected"]) != sorted(rejected):
        raise SystemExit("quality-rejected set differs from build")
    if ser["sample_count"] != len(expected_paths) or ser["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized "
                         f"{len(expected_paths)}/{total_bytes}")
    sizes = sorted(by_path[p]["value_count"] for p in expected_paths)
    if total_values < 10000 or sizes[len(sizes) // 2] < 1000:
        raise SystemExit("below acceptance floor")
    print(json.dumps({"verified_samples": len(expected_paths), "total_bytes": total_bytes, "total_values": total_values,
                      "distinct_sols": len(sols), "median_values": sizes[len(sizes) // 2],
                      "quality_rejected": len(rejected)}, sort_keys=True))


if __name__ == "__main__":
    main()
