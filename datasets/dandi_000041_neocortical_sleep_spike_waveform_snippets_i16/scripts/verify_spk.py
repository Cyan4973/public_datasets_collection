#!/usr/bin/env python3
"""Independent verification of the DANDI:000041 spike-waveform snippet samples.

Re-derives every sample from the cached HDF5 metadata blocks and compressed
chunks without using spk.py: its own walk to
/processing/ecephys/SpikeWaveforms<k>/data (shared low-level nwb_hdf5 reader,
own navigation and validation), its own chunk-grid check against
selection.tsv, one-shot zlib.decompress (spk.py streams through
nwb_hdf5.inflate_exact), byte equality of every sample with the re-assembled
source, and recomputation of every index field with different code
(memoryview casts, gcd lattice test, array.count). It also checks the file set,
duplicate samples and the manifest's per-series sample_count and
total_size_bytes.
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
from array import array
from functools import reduce
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000041_neocortical_sleep_spike_waveform_snippets_i16"
CONVERSION = 3.814697265625e-07
SHAPE_TAIL = (8, 32)
SPIKE_BYTES = 8 * 32 * 2
CHUNK_LIMIT = 131072
I16LE = bytes.fromhex("10080000020000000000100000000000")
SERIES_OF = {"lattice4": "spike_waveform_snippets_lattice4_i16", "lattice1": "spike_waveform_snippets_lattice1_i16"}


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def walk(store, size: int, shank: int, chunk_limit: int = CHUNK_LIMIT) -> dict:
    """Own navigation: root -> processing -> ecephys -> SpikeWaveforms<k> -> data."""
    h5 = H.H5File(store, size)
    address = h5.root_header
    for name in ("processing", "ecephys", f"SpikeWaveforms{shank}"):
        links = h5.group_links(address)
        target = links.get(name)
        if target is None:
            raise ValueError(f"no hard link {name!r}")
        address = target
    group_attrs = h5.attributes(h5.messages(address))
    if group_attrs.get("neurodata_type") != "SpikeEventSeries":
        raise ValueError("not a SpikeEventSeries")
    desc = str(group_attrs.get("description", ""))
    prefix = f"waveforms of all spikes detected on shank{shank}, from the .spk.{shank} file"
    if desc not in (prefix, prefix + ", by way of the earlier DANDI file"):
        raise ValueError(f"description {desc!r}")
    data_address = h5.group_links(address).get("data")
    if data_address is None:
        raise ValueError("no data dataset")
    info = h5.dataset(data_address)
    spikes = info["shape"][0] if len(info["shape"]) == 3 else -1
    if tuple(info["shape"][1:]) != SHAPE_TAIL or spikes <= 0:
        raise ValueError(f"shape {info['shape']}")
    if bytes(info["datatype"]) != I16LE:
        raise ValueError("datatype is not int16 little-endian")
    rows = min(spikes, chunk_limit)
    if info["layout_class"] != 2 or tuple(info["chunk_shape"]) != (rows,) + SHAPE_TAIL or info["element_size"] != 2:
        raise ValueError(f"layout {info['layout_class']} chunk {info.get('chunk_shape')}")
    if [(f[0], tuple(f[2])) for f in info["filters"]] != [(1, (4,))]:
        raise ValueError(f"filters {info['filters']}")
    a = info["attributes"]
    if (a.get("conversion"), a.get("offset"), a.get("unit")) != (CONVERSION, 0.0, "volts"):
        raise ValueError(f"attributes {a}")
    entries = {}
    for item in h5.chunks(int(info["chunk_btree"]), 3):
        key = tuple(item["offsets"])
        if key in entries or item["filter_mask"]:
            raise ValueError(f"duplicate or partially filtered chunk {key}")
        entries[key] = (int(item["address"]), int(item["stored_bytes"]))
    expected_keys = [(start, 0, 0, 0) for start in range(0, spikes, rows)]
    if sorted(entries) != expected_keys:
        raise ValueError("chunk grid incomplete")
    return {"spikes": spikes, "rows": rows,
            "chunks": [(k[0], entries[k][0], entries[k][1]) for k in expected_keys], "description": desc}


def reassemble(chunk_files: list[Path], layout: dict) -> bytes:
    pieces = []
    for (start, _, stored), path in zip(layout["chunks"], chunk_files):
        blob = path.read_bytes()
        if len(blob) != stored:
            raise ValueError(f"{path.name}: {len(blob)} bytes != {stored}")
        raw = zlib.decompress(blob)
        if len(raw) != layout["rows"] * SPIKE_BYTES:
            raise ValueError(f"{path.name}: inflated {len(raw)} bytes")
        keep = min(layout["rows"], layout["spikes"] - start) * SPIKE_BYTES
        if raw.count(0, keep) != len(raw) - keep:
            raise ValueError(f"{path.name}: edge padding not zero")
        pieces.append(raw[:keep])
    return b"".join(pieces)


def stats(data: bytes, lattice: int) -> dict:
    view = memoryview(data).cast("h") if sys.byteorder == "little" else None
    if view is None:
        arr = array("h", data)
        arr.byteswap()
        view = memoryview(arr)
    n = len(view)
    counts = collections.Counter(view)
    keys = sorted(counts)
    off_x4 = sum(c for k, c in counts.items() if k % 4)
    if lattice == 4:
        # Lattice step from the codes that recur more than once per million values (at
        # least 3 times). Glitch codes cluster in 1-4 spikes per array and can repeat a few
        # times (BWRat18-020513 shank 6: code -95 four times in 12M values), so a bare
        # "count > 2" test would let one glitch spike decide the gcd; the share limit
        # below still bounds the total of off-lattice codes.
        floor = max(2, n // 1_000_000)
        step = reduce(math.gcd, (abs(k) for k in keys if counts[k] > floor), 0)
        if step != 4 or off_x4 > 1e-5 * n:
            raise ValueError(f"lattice4 sample: gcd of repeated codes {step}, {off_x4} codes off the x4 lattice")
    else:
        step = reduce(math.gcd, (abs(k) for k in keys), 0)
        odd = sum(c for k, c in counts.items() if k & 1) / n
        if step != 1 or not 0.40 <= odd <= 0.60 or not 0.65 <= off_x4 / n <= 0.85:
            raise ValueError(f"lattice1 sample: gcd {step}, odd share {odd:.3f}, off-x4 share {off_x4 / n:.3f}")
    if len(keys) < 200:
        raise ValueError(f"degenerate: {len(keys)} distinct codes")
    zeros = array("h", bytes(data)).count(0) if sys.byteorder == "little" else counts.get(0, 0)
    if zeros != counts.get(0, 0):
        raise ValueError("zero count mismatch")
    entropy = 0.0
    for c in counts.values():
        p = c / n
        entropy -= p * math.log2(p)
    head = min(n // 256, 2000)
    sums = [0] * 32
    per_channel = [set() for _ in range(8)]
    for spike in range(head):
        block = view[spike * 256 : (spike + 1) * 256]
        for ch in range(8):
            per_channel[ch].update(block[ch * 32 : ch * 32 + 32])
        for i in range(256):
            sums[i % 32] += block[i]
    if any(len(s) < 2 for s in per_channel):
        raise ValueError("a channel is constant over the first spikes")
    trough = min(range(32), key=lambda t: sums[t])
    mean_trough = sums[trough] / (head * 8)
    if not (10 <= trough <= 20 and mean_trough < 0):
        raise ValueError(f"trough at sample {trough} ({mean_trough:.1f})")
    return {
        "min": keys[0], "max": keys[-1], "distinct_values": len(keys),
        "x4_off_codes": off_x4,
        "zero_fraction": round(counts.get(0, 0) / n, 6),
        "abs_gt_127_fraction": round(sum(c for k, c in counts.items() if k > 127 or k < -127) / n, 6),
        "entropy_bits": round(entropy, 4), "mean_trough_sample": trough,
        "mean_trough_code": round(mean_trough, 2),
    }


def main() -> int:
    recipe_dir = Path(sys.argv[1]).resolve()
    data_root = Path(sys.argv[2]).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    with (recipe_dir / "selection.tsv").open(newline="") as handle:
        selection = list(csv.DictReader(handle, delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {rec["sample_path"]: rec for rec in index}
    if len(by_path) != len(index) or len(index) != len(selection):
        die(f"index has {len(index)} rows for {len(selection)} selected shanks")
    arrays = [(row["asset_id"], int(row["shank"])) for row in selection]
    if len(set(arrays)) != len(arrays):
        die("selection.tsv lists one (asset, shank) array twice")
    per_asset = collections.Counter(asset for asset, _ in arrays)
    if max(per_asset.values()) > 3:
        die(f"more than 3 shank arrays selected from one session: {per_asset.most_common(1)}")
    for asset in per_asset:
        sizes = sorted(int(r["spikes"]) * SPIKE_BYTES for r in selection if r["asset_id"] == asset)
        if sizes[0] > 150_000_000 or any(s > 60_000_000 for s in sizes[1:]):
            die(f"asset {asset}: array sizes {sizes} break the selection rule")
    seen_hashes = set()
    totals: dict[str, list[int]] = {}
    for row in selection:
        size, shank, spikes = int(row["size"]), int(row["shank"]), int(row["spikes"])
        series_id = SERIES_OF[row["series"]]
        label = f"{row['session']}_shank{shank}"
        store = H.BlockStore(downloads / "sessions" / row["asset_id"] / "meta", size)
        try:
            layout = walk(store, size, shank)
        except (ValueError, H.MissingBlock) as exc:
            die(f"{label}: HDF5 walk: {exc}")
        pinned = [tuple(int(x) for x in item.split(":")) for item in row["chunks"].split(";")]
        if layout["spikes"] != spikes or layout["chunks"] != pinned or layout["description"] != row["description"]:
            die(f"{label}: walked layout differs from selection.tsv")
        files = [downloads / "sessions" / row["asset_id"] / f"shank{shank}_chunk{i:02d}.zlib" for i in range(len(pinned))]
        try:
            source = reassemble(files, layout)
        except (ValueError, zlib.error) as exc:
            die(f"{label}: {exc}")
        rel = f"samples/{DATASET_ID}/{series_id}/{label}.bin"
        rec = by_path.get(rel)
        if rec is None:
            die(f"{rel} missing from the index")
        sample = (data_root / rel).read_bytes()
        digest = hashlib.sha256(sample).hexdigest()
        if digest != hashlib.sha256(source).hexdigest() or len(sample) != spikes * SPIKE_BYTES:
            die(f"{label}: sample bytes differ from the re-assembled source")
        if digest in seen_hashes:
            die(f"{label}: duplicate sample")
        seen_hashes.add(digest)
        try:
            got = stats(sample, 4 if row["series"] == "lattice4" else 1)
        except ValueError as exc:
            die(f"{label}: {exc}")
        want = {
            "dataset_id": DATASET_ID, "series_id": series_id, "numeric_kind": "int", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(sample),
            "value_count": len(sample) // 2, "shape": [spikes, 8, 32], "channels": 8, "snippet_samples": 32,
            "spikes": spikes, "conversion_volts_per_code": CONVERSION,
            "lattice": 4 if row["series"] == "lattice4" else 1, "asset_id": row["asset_id"],
            "subject": row["subject"], "session": row["session"], "shank": shank, "sha256": digest,
            "hdf5_chunks": len(pinned), "chunk_sha256": [hashlib.sha256(f.read_bytes()).hexdigest() for f in files],
            **got,
        }
        for key, value in want.items():
            if rec.get(key) != value:
                die(f"{label}: index field {key} = {rec.get(key)!r}, recomputed {value!r}")
        entry = totals.setdefault(series_id, [0, 0])
        entry[0] += 1
        entry[1] += len(sample)
        print(f"verify ok {series_id}/{label} spikes={spikes} min={got['min']} max={got['max']} "
              f"distinct={got['distinct_values']} H0={got['entropy_bits']} trough@{got['mean_trough_sample']}")
    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        die(f"sample files differ from the index: extra={sorted(on_disk - set(by_path))[:3]} "
            f"missing={sorted(set(by_path) - on_disk)[:3]}")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    declared = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(declared) != set(totals):
        die(f"manifest primary series {sorted(declared)} != built {sorted(totals)}")
    for series_id, (count, size) in totals.items():
        spec = declared[series_id]
        if (spec["sample_count"], spec["total_size_bytes"]) != (count, size):
            die(f"manifest {series_id}: {spec['sample_count']}/{spec['total_size_bytes']} != built {count}/{size}")
        print(f"verify series {series_id} samples={count} bytes={size}")
    print(f"verify ok dataset={DATASET_ID} samples={len(index)} bytes={sum(t[1] for t in totals.values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
