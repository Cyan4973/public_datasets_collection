"""Decode pinned InSPIRE ground_irradiance zarr chunks into one sample per gid.

Usage: python3 -I build.py <data_root> <recipe_dir>
"""

import array
import hashlib
import json
import math
import os
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "oedi_inspire_agrivoltaic_ground_irradiance_f64"
SERIES_ID = "ground_irradiance_f64"
N_ROWS = 523385
CHUNK_ROWS = 40
N_TIME = 8760
N_DIST = 10
GID_CHUNK = 65424
VALUES_PER_GID = N_TIME * N_DIST
BYTES_PER_GID = VALUES_PER_GID * 8


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def load_gids(download_dir, sources):
    gids = []
    gid_files = sorted((int(r["key"].rsplit("/", 1)[1]), r["filename"])
                       for r in sources if r["kind"] == "gid_chunk")
    assert [k for k, _ in gid_files] == list(range(8)), gid_files
    for _, name in gid_files:
        raw = blosc_lz4.decompress(open(os.path.join(download_dir, name), "rb").read(),
                                   expected_nbytes=GID_CHUNK * 4, expected_typesize=4)
        a = array.array("i")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        gids.extend(a)
    gids = gids[:N_ROWS]
    if any(gids[i] >= gids[i + 1] for i in range(len(gids) - 1)):
        raise SystemExit("gid index is not strictly increasing")
    return gids


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    download_dir = os.path.join(data_root, "downloads", DATASET_ID)
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    if not os.path.isfile(os.path.join(download_dir, "download_plan.tsv")):
        raise SystemExit("download_plan.tsv missing: run download.sh first")
    if sys.byteorder != "little":
        raise SystemExit("this build writes host-order doubles and requires a little-endian host")
    sources = read_sources(recipe_dir)
    gids = load_gids(download_dir, sources)
    chunks = sorted((int(r["key"].rsplit("/", 1)[1].split(".")[0]), r["filename"])
                    for r in sources if r["kind"] == "ground_irradiance_chunk")

    if os.path.isdir(sample_dir):
        shutil.rmtree(sample_dir)
    os.makedirs(sample_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)

    index_rows = []
    dropped = []
    total_values = 0
    total_zero = 0
    total_negative = 0
    for k, name in chunks:
        frame = open(os.path.join(download_dir, name), "rb").read()
        raw = blosc_lz4.decompress(frame, expected_nbytes=CHUNK_ROWS * BYTES_PER_GID,
                                   expected_typesize=8)
        for r in range(CHUNK_ROWS):
            row = k * CHUNK_ROWS + r
            if row >= N_ROWS:
                continue  # zarr edge padding (not reached with the pinned chunks)
            payload = raw[r * BYTES_PER_GID:(r + 1) * BYTES_PER_GID]
            v = array.array("d")
            v.frombytes(payload)
            nan = sum(1 for x in v if x != x)
            if nan:
                dropped.append({"zarr_row": row, "nsrdb_gid": gids[row], "chunk": k,
                                "nan_count": nan, "reason": "all_nan" if nan == len(v) else "partial_nan"})
                continue
            if any(math.isinf(x) for x in v):
                raise SystemExit("infinite value in zarr row %d" % row)
            zeros = sum(1 for x in v if x == 0.0)
            neg = sum(1 for x in v if x < 0.0)
            lo, hi = min(v), max(v)
            gid = gids[row]
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, "gid_%07d.bin" % gid)
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(v),
                "shape": [N_TIME, N_DIST],
                "axes": ["hour_of_2001", "inter_row_position"],
                "nsrdb_gid": gid,
                "zarr_row": row,
                "source_chunk": "configuration_01.zarr/ground_irradiance/%d.0.0" % k,
                "zero_fraction": round(zeros / len(v), 6),
                "negative_count": neg,
                "min": lo,
                "max": hi,
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            total_values += len(v)
            total_zero += zeros
            total_negative += neg
        print("chunk %d decoded: kept=%d" % (k, sum(1 for x in index_rows if x["source_chunk"].endswith("/%d.0.0" % k))), flush=True)

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "chunks": [k for k, _ in chunks],
        "samples": len(index_rows),
        "dropped_gids": dropped,
        "total_values": total_values,
        "total_bytes": total_values * 8,
        "zero_fraction": round(total_zero / total_values, 6) if total_values else None,
        "negative_values": total_negative,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_gids"}, sort_keys=True))
    print("dropped_gids=%d" % len(dropped))
    if not index_rows:
        raise SystemExit("no samples produced")


if __name__ == "__main__":
    main()
