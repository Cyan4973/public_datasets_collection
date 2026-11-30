#!/usr/bin/env python3
"""Build Cassini CIRS FP1 full-resolution interferogram samples from local files only."""
import csv
import hashlib
import json
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cirs  # noqa: E402

DATASET_ID = "nasa_pds_cassini_cirs_fp1_interferogram_i16"
PRIMARY = "cirs_fp1_ifgm_i16"
AUX_NPTS = "cirs_fp1_ifgm_npts_i16"
AUX_SCET = "cirs_fp1_ifgm_scet_u32"


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered = os.path.join(data_root, "filtered", DATASET_ID)
    with open(os.path.join(recipe_dir, "sources.tsv"), newline="") as fh:
        sources = {r["product"]: r for r in csv.DictReader(fh, delimiter="\t")}
    with open(os.path.join(dl, "download_plan.tsv"), newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    if [p["product"] for p in plan] != list(sources):
        raise SystemExit("download_plan.tsv does not list the sources.tsv products in order")

    if os.path.isdir(samples_root):
        shutil.rmtree(samples_root)
    for sid in (PRIMARY, AUX_NPTS, AUX_SCET):
        os.makedirs(os.path.join(samples_root, sid))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered, exist_ok=True)

    rows_out = []
    stats = {"products": 0, "interferograms": 0, "values": 0, "dat_rows": 0, "fp1_rows": 0,
             "fp1_rows_dropped_npts": 0, "global_min": None, "global_max": None}

    def emit(sid, name, blob, kind, width, count, extra):
        rel = os.path.join("samples", DATASET_ID, sid, name)
        path = os.path.join(data_root, rel)
        with open(path + ".part", "wb") as fh:
            fh.write(blob)
        os.replace(path + ".part", path)
        row = {"dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel, "numeric_kind": kind,
               "bit_width": width, "endianness": "little", "element_size_bytes": width // 8,
               "sample_size_bytes": len(blob), "value_count": count,
               "sha256": hashlib.sha256(blob).hexdigest()}
        row.update(extra)
        rows_out.append(row)

    for p in plan:
        src = sources[p["product"]]
        vol_dir = os.path.join(dl, p["volume"])
        dat = cirs.read(os.path.join(vol_dir, p["product"] + ".DAT"))
        if hashlib.md5(dat).hexdigest() != p["dat_md5"] or p["dat_md5"] != src["dat_md5"]:
            raise SystemExit(f"{p['product']}: DAT MD5 mismatch")
        fp1var = cirs.read(os.path.join(vol_dir, p["product"] + ".FP1VAR"))
        if hashlib.sha256(fp1var).hexdigest() != p["fp1var_sha256"]:
            raise SystemExit(f"{p['product']}: FP1VAR SHA-256 mismatch against download_plan.tsv")
        rows = cirs.parse_dat(dat, int(src["var_size"]))
        kept = cirs.kept_rows(rows)
        values = bytearray()
        for row, vbytes in cirs.iter_fp1_values(fp1var, kept):
            values += vbytes  # source is LSB_INTEGER int16: copied unchanged
        n = len(values) // 2
        if len(kept) != int(src["kept_rows"]) or n != int(src["kept_values"]):
            raise SystemExit(f"{p['product']}: kept rows/values differ from sources.tsv")
        arr = struct.unpack(f"<{n}h", values)
        lo, hi = min(arr), max(arr)
        if lo == hi:
            raise SystemExit(f"{p['product']}: constant sample")
        meta = {"volume": p["volume"], "product": p["product"], "start_time": src["start_time"],
                "target": src["target"], "mission_phase": src["phase"], "interferograms": len(kept)}
        emit(PRIMARY, p["product"] + ".i16", bytes(values), "int", 16, n, dict(meta, min=lo, max=hi))
        emit(AUX_NPTS, p["product"] + ".npts.i16", struct.pack(f"<{len(kept)}h", *[r[2] for r in kept]),
             "int", 16, len(kept), meta)
        emit(AUX_SCET, p["product"] + ".scet.u32", struct.pack(f"<{len(kept)}I", *[r[0] for r in kept]),
             "uint", 32, len(kept), meta)
        stats["products"] += 1
        stats["interferograms"] += len(kept)
        stats["values"] += n
        stats["dat_rows"] += len(rows)
        fp1 = sum(1 for r in rows if r[1] == cirs.FP1_DET)
        stats["fp1_rows"] += fp1
        stats["fp1_rows_dropped_npts"] += fp1 - len(kept)
        stats["global_min"] = lo if stats["global_min"] is None else min(stats["global_min"], lo)
        stats["global_max"] = hi if stats["global_max"] is None else max(stats["global_max"], hi)
        print(f"built {p['product']} interferograms={len(kept)} values={n} range={lo}..{hi}")

    with open(os.path.join(index_dir, "samples.jsonl.part"), "w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.part"), os.path.join(index_dir, "samples.jsonl"))
    stats["primary_bytes"] = 2 * stats["values"]
    with open(os.path.join(filtered, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
