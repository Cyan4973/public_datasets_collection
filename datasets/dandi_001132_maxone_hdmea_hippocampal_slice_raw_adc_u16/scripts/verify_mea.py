#!/usr/bin/env python3
"""Independent verification of the DANDI:001132 MaxOne HD-MEA raw ADC samples.

Re-derives every sample from the cached HDF5 metadata blocks and compressed
chunks without using mea.py: its own navigation to
/acquisition/ElectricalSeries/data (shared low-level nwb_hdf5 reader, own
group-link walk and validation), its own chunk-grid check against
selection.tsv, one-shot zlib.decompress (mea.py streams through
nwb_hdf5.inflate_exact), its own de-interleave (byte-lane slicing instead of
array slicing), byte equality of every sample with the re-assembled source,
and recomputation of every index field with different code (memoryview casts,
bytes.count, per-electrode sets). It also checks the file set, duplicate
samples and the manifest's sample_count and total_size_bytes.

Usage: verify_mea.py <recipe_dir> <data_root>
"""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import math
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001132_maxone_hdmea_hippocampal_slice_raw_adc_u16"
SERIES_ID = "maxone_hdmea_raw_adc_u16"
CONVERSION = 1.573562599332945e-06
U16LE = bytes.fromhex("10000000020000000000100000000000")
GEOM = (78125, 64, 2)  # chunk frames, chunk channels, channel chunks kept


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def walk(store, size: int, geom: tuple = GEOM) -> dict:
    """Own navigation: root -> acquisition -> ElectricalSeries -> data / starting_time."""
    cf, cc, kept = geom
    h5 = H.H5File(store, size)
    address = h5.root_header
    for name in ("acquisition", "ElectricalSeries"):
        target = h5.group_links(address).get(name)
        if target is None:
            raise ValueError(f"no hard link {name!r}")
        address = target
    if h5.attributes(h5.messages(address)).get("neurodata_type") != "ElectricalSeries":
        raise ValueError("not an ElectricalSeries")
    links = h5.group_links(address)
    if links.get("data") is None or links.get("starting_time") is None:
        raise ValueError("ElectricalSeries lacks data or starting_time")
    info = h5.dataset(links["data"])
    if len(info["shape"]) != 2:
        raise ValueError(f"shape {info['shape']}")
    frames, channels = info["shape"]
    if bytes(info["datatype"]) != U16LE:
        raise ValueError("datatype is not uint16 little-endian")
    if info["layout_class"] != 2 or tuple(info["chunk_shape"]) != (cf, cc) or info["element_size"] != 2:
        raise ValueError(f"layout {info['layout_class']} chunk {info.get('chunk_shape')}")
    if [(f[0], tuple(f[2])) for f in info["filters"]] != [(1, (4,))]:
        raise ValueError(f"filters {info['filters']}")
    a = info["attributes"]
    if (a.get("conversion"), a.get("offset"), a.get("unit")) != (CONVERSION, 0.0, "volts"):
        raise ValueError(f"attributes conversion={a.get('conversion')} offset={a.get('offset')} unit={a.get('unit')}")
    rate = h5.dataset(links["starting_time"])["attributes"].get("rate")
    if rate != 20000.0:
        raise ValueError(f"rate {rate}")
    entries = {}
    for item in h5.chunks(int(info["chunk_btree"]), 2):
        key = tuple(item["offsets"])
        if key in entries or item["filter_mask"]:
            raise ValueError(f"duplicate or partially filtered chunk {key}")
        entries[key] = (int(item["address"]), int(item["stored_bytes"]))
    n_t = -(-frames // cf)
    n_c = -(-channels // cc)
    if len(entries) != n_t * n_c or any(k[0] % cf or k[1] % cc or k[2] or k[0] >= frames or k[1] >= channels
                                        for k in entries):
        raise ValueError("chunk grid incomplete or misaligned")
    if frames < cf or channels < cc * kept:
        raise ValueError("recording smaller than the window")
    return {"frames": frames, "channels": channels, "rate": rate, "grid": len(entries),
            "chunks": [entries[(0, cc * k, 0)] for k in range(kept)]}


def reassemble(blobs: list[bytes], geom: tuple = GEOM) -> bytes:
    cf, cc, _ = geom
    stride = cc * 2
    out = bytearray()
    for blob in blobs:
        raw = zlib.decompress(blob)
        if len(raw) != cf * cc * 2:
            raise ValueError(f"inflated {len(raw)} bytes, expected {cf * cc * 2}")
        for column in range(cc):
            trace = bytearray(cf * 2)
            trace[0::2] = raw[2 * column::stride]
            trace[1::2] = raw[2 * column + 1::stride]
            out += trace
    return bytes(out)


def stats(data: bytes, geom: tuple = GEOM) -> dict:
    cf, cc, kept = geom
    electrodes = cc * kept
    if sys.byteorder == "little":
        view = memoryview(data).cast("H")
    else:  # pragma: no cover
        swapped = bytearray(data)
        swapped[0::2], swapped[1::2] = data[1::2], data[0::2]
        view = memoryview(bytes(swapped)).cast("H")
    n = len(view)
    if n != cf * electrodes:
        raise ValueError(f"{n} values")
    counts = collections.Counter(view)
    hi = max(counts)
    if hi > 1023:
        raise ValueError(f"code {hi} above 10 bits")
    if len(counts) < 20:
        raise ValueError(f"degenerate: {len(counts)} distinct codes")
    mode_code = max(counts, key=lambda k: (counts[k], -k))
    if counts[mode_code] * 5 >= n * 4:
        raise ValueError(f"fill: code {mode_code} covers >= 80%")
    constant, rail, fill, rngs, steps = [], [], [], [], 0
    for e in range(electrodes):
        trace = view[e * cf : (e + 1) * cf]
        tc = collections.Counter(trace)
        if len(tc) == 1:
            constant.append(e)
        if 0 in tc or 1023 in tc:
            rail.append(e)
        if max(tc.values()) * 5 >= cf * 4:
            fill.append(e)
        rngs.append(max(tc) - min(tc))
        steps += (cf - 1) - sum(map(int.__eq__, trace[:-1], trace[1:]))
    if len(set(constant) | set(rail)) > 64:
        raise ValueError("too many constant/rail electrodes")
    entropy = 0.0
    for c in counts.values():
        p = c / n
        entropy -= p * math.log2(p)
    rngs.sort()
    return {
        "min": min(counts), "max": hi, "distinct_values": len(counts), "entropy_bits": round(entropy, 4),
        "mode_code": mode_code, "mode_share": round(counts[mode_code] / n, 6),
        "constant_electrodes": constant, "rail_electrodes": rail, "fill80_electrodes": fill,
        "electrode_range_min": rngs[0], "electrode_range_median": rngs[len(rngs) // 2],
        "electrode_range_max": rngs[-1],
        "changed_step_fraction": round(steps / (electrodes * (cf - 1)), 6),
    }


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    with (recipe_dir / "selection.tsv").open(newline="") as handle:
        selection = list(csv.DictReader(handle, delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    records = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for rec in records:
        if rec["sample_path"] in by_path:
            die(f"duplicate index row {rec['sample_path']}")
        by_path[rec["sample_path"]] = rec
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    files = sorted(p.name for p in out_dir.glob("*"))
    labels = [row["path"].split("/")[0] for row in selection]
    if files != sorted(f"{label}.bin" for label in labels):
        die(f"sample files {files[:3]}... differ from the {len(labels)} selected recordings")
    if len(records) != len(selection):
        die(f"{len(records)} index rows for {len(selection)} recordings")
    sha_seen = set()
    total = 0
    for row, label in zip(selection, labels):
        size = int(row["size"])
        store = H.BlockStore(download_dir / "sessions" / row["asset_id"] / "meta", size)
        try:
            layout = walk(store, size)
        except ValueError as exc:
            die(f"{label}: {exc}")
        pinned = [tuple(int(x) for x in row[k].split(":")) for k in ("chunk0", "chunk1")]
        if layout["chunks"] != pinned or (layout["frames"], layout["channels"]) != (int(row["frames"]), int(row["channels"])):
            die(f"{label}: walked layout differs from selection.tsv")
        blobs = []
        for k, (_, stored) in enumerate(pinned):
            blob = (download_dir / "sessions" / row["asset_id"] / f"chunk_t0_c{k}.zlib").read_bytes()
            if len(blob) != stored:
                die(f"{label}: chunk {k} has {len(blob)} bytes, expected {stored}")
            blobs.append(blob)
        try:
            expected = reassemble(blobs)
        except (ValueError, zlib.error) as exc:
            die(f"{label}: {exc}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{label}.bin"
        data = (data_root / rel).read_bytes()
        if data != expected:
            die(f"{label}: sample bytes differ from the independent re-assembly")
        digest = hashlib.sha256(data).hexdigest()
        if digest in sha_seen:
            die(f"{label}: duplicate sample")
        sha_seen.add(digest)
        rec = by_path.get(rel)
        if rec is None:
            die(f"{label}: no index row")
        try:
            got = stats(data)
        except ValueError as exc:
            die(f"{label}: {exc}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(data),
            "value_count": len(data) // 2, "shape": [128, 78125], "electrodes": 128, "frames": 78125,
            "frame_start": 0, "sampling_rate_hz": 20000.0, "conversion_volts_per_code": CONVERSION,
            "recording_frames": layout["frames"], "recording_channels": layout["channels"],
            "recording_hdf5_chunks": layout["grid"], "asset_id": row["asset_id"], "asset_path": row["path"],
            "sha256": digest, "chunk_sha256": [hashlib.sha256(b).hexdigest() for b in blobs], **got,
        }
        for key, value in want.items():
            if rec.get(key) != value:
                die(f"{label}: index {key}={rec.get(key)!r}, recomputed {value!r}")
        total += len(data)
        print(f"verified {label} bytes={len(data)} min={got['min']} max={got['max']} H0={got['entropy_bits']} "
              f"constant={len(got['constant_electrodes'])} rail={len(got['rail_electrodes'])} fill80={len(got['fill80_electrodes'])}")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    if series[0]["sample_count"] != len(records) or series[0]["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {len(records)}/{total}")
    print(f"verify ok samples={len(records)} bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
