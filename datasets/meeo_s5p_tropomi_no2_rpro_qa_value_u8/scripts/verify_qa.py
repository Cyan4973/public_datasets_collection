#!/usr/bin/env python3
"""Independent verification of the built qa_value samples.

Differences from the build path (s5p_qa.py build):
* each granule is re-materialized as a sparse temporary file of the full
  object size (pinned ranges written at their offsets, holes read as zeros)
  and parsed through ``mmap`` with the real ``struct`` module, instead of the
  in-memory range view + struct shim;
* groups are resolved through the link creation-order index, not the name
  index;
* the Fletcher-32 trailer is checked with a plain modular formulation
  (residues mod 65535 over big-endian 16-bit words), not the HDF5-style
  folded loop;
* the chunk is inflated with a streaming ``zlib.decompressobj`` in 16 KiB
  pieces and must equal the sample byte for byte;
* statistics and the content rule are recomputed with ``bytes.count``.
Also re-checks range SHA-256s, index rows, file set and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import os
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import s5p_qa as Q  # noqa: E402  (constants, pinned range table; imports shared h5lite)

h5lite = Q.h5lite


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def fletcher_residues(data: bytes) -> tuple[int, int]:
    if len(data) % 2:
        data = data + b"\x00"
    words = memoryview(data).cast("B")
    s1 = s2 = 0
    for i in range(0, len(words), 2):
        s1 += (words[i] << 8) | words[i + 1]
        s2 += s1
        if not (i & 0x3FFF):
            s1 %= 65535
            s2 %= 65535
    return s1 % 65535, s2 % 65535


def inflate_stream(stored: bytes, expected: int) -> bytes:
    d = zlib.decompressobj()
    parts = []
    for i in range(0, len(stored), 16384):
        parts.append(d.decompress(stored[i:i + 16384]))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        fail("chunk deflate stream not cleanly terminated")
    out = b"".join(parts)
    if len(out) != expected:
        fail(f"inflated chunk is {len(out)} bytes, expected {expected}")
    return out


def materialize(downloads: Path, g: dict, tmp: Path) -> None:
    with open(tmp, "wb") as fh:
        fh.truncate(g["object_size"])
        for r in g["ranges"]:
            data = (downloads / "ranges" / g["granule_id"] / f"{r['start']:012d}_{r['length']}.bin").read_bytes()
            if len(data) != r["length"] or hashlib.sha256(data).hexdigest() != r["sha256"]:
                fail(f"{g['granule_id']}: range {r['start']} fails size/SHA-256")
            fh.seek(r["start"])
            fh.write(data)


def check_granule(raw, g: dict, sample: bytes) -> dict:
    h5 = h5lite.H5File(raw)
    root = h5.attributes(h5.root_addr)
    if root.get("processor_version") != "2.4.0" or root.get("id") != g["granule_id"]:
        fail(f"{g['granule_id']}: processor/id attribute mismatch")
    if "_020400_" not in g["granule_id"] or not g["key"].startswith("RPRO/L2__NO2___/"):
        fail(f"{g['granule_id']}: not an RPRO 020400 NO2 granule")
    addr = h5.root_addr
    for name in ("PRODUCT", "qa_value"):
        addr = h5.links(addr, index="creation_order")[name]
    attrs = h5.attributes(addr)
    if attrs.get("_FillValue") != [255] or attrs.get("valid_max") != [100] \
            or abs(attrs.get("scale_factor", [0])[0] - 0.01) > 1e-7:
        fail(f"{g['granule_id']}: qa_value attributes changed")
    info = h5.dataset(addr)
    one, rows, cols = info["shape"]
    era_rows = (3245, 3246) if g["sensing_date"] < "20190806" else (4172, 4173)
    if (one, cols) != (1, 450) or rows not in era_rows:
        fail(f"{g['granule_id']}: shape {info['shape']}")
    dtype = info["datatype"]
    if dtype[0] & 0x0F != 0 or dtype[1] & 0x09 or dtype[4:8] != b"\x01\x00\x00\x00":
        fail(f"{g['granule_id']}: datatype is not unsigned 8-bit")
    if [f[0] for f in info["filters"]] != [2, 1, 3]:
        fail(f"{g['granule_id']}: filter pipeline {info['filters']}")
    if tuple(info["chunk_dims"]) != (1, rows, cols, 1):
        fail(f"{g['granule_id']}: chunk dims {info['chunk_dims']}")
    if len(sample) != rows * cols:
        fail(f"{g['granule_id']}: sample size {len(sample)} != {rows}*{cols}")
    entries, _ = h5.chunk_index(info["chunk_btree"], 4)
    if len(entries) != 1:
        fail(f"{g['granule_id']}: {len(entries)} chunks")
    size, mask, off, caddr = entries[0]
    if mask or tuple(off) != (0, 0, 0, 0):
        fail(f"{g['granule_id']}: chunk mask/offset")
    stored = bytes(raw[caddr:caddr + size])
    body, trailer = stored[:-4], stored[-4:]
    want = (int.from_bytes(trailer[0:2], "little") % 65535, int.from_bytes(trailer[2:4], "little") % 65535)
    if fletcher_residues(body) != want:
        fail(f"{g['granule_id']}: Fletcher-32 trailer mismatch")
    if inflate_stream(body, rows * cols) != sample:
        fail(f"{g['granule_id']}: sample differs from the inflated chunk")
    return {"rows": rows, "stored": size, "fletcher32": int.from_bytes(trailer, "little")}


def stats(sample: bytes) -> dict:
    n = len(sample)
    counts = {v: sample.count(bytes([v])) for v in range(256)}
    present = [v for v in range(256) if counts[v]]
    modal = max(present, key=lambda v: (counts[v], -v))
    non_fill = [v for v in present if v != 255]
    return {
        "value_count": n,
        "fill_count": counts[255],
        "zero_count": counts[0],
        "out_of_range": sum(counts[v] for v in range(101, 255)),
        "distinct_values": len(present),
        "modal_value": modal,
        "modal_fraction": counts[modal] / n,
        "positive_fraction": sum(counts[v] for v in range(1, 101)) / n,
        "min": min(non_fill),
        "max_non_fill": max(non_fill),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    downloads, root = Path(args.downloads), Path(args.data_root)
    Q.check_license(downloads)
    grans = Q.granules(Q.load_ranges())
    index_path = root / "index" / Q.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()]
    if [r["granule_id"] for r in rows] != [g["granule_id"] for g in grans]:
        fail("index rows do not follow the pinned granule order")
    if len({g["sensing_date"] for g in grans}) != len(grans):
        fail("two granules share a slot day")
    sample_dir = root / "samples" / Q.DATASET_ID / Q.SERIES_ID
    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(f"{g['granule_id']}.bin" for g in grans):
        fail("sample directory holds unexpected or missing files")
    tmp_dir = root / "filtered" / Q.DATASET_ID / "verify_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    for g, row in zip(grans, rows):
        rel = f"samples/{Q.DATASET_ID}/{Q.SERIES_ID}/{g['granule_id']}.bin"
        sample = (root / rel).read_bytes()
        tmp = tmp_dir / "granule.sparse"
        materialize(downloads, g, tmp)
        try:
            with open(tmp, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                info = check_granule(mm, g, sample)
        finally:
            tmp.unlink(missing_ok=True)
        st = stats(sample)
        if st["out_of_range"] or st["distinct_values"] < Q.MIN_DISTINCT \
                or st["modal_fraction"] >= Q.MAX_MODAL_SHARE \
                or st["fill_count"] / st["value_count"] > Q.MAX_FILL_SHARE \
                or st["positive_fraction"] < Q.MIN_POSITIVE_SHARE:
            fail(f"{g['granule_id']}: degenerate or out-of-range sample {st}")
        expect = {
            "dataset_id": Q.DATASET_ID, "series_id": Q.SERIES_ID, "role": "primary", "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(sample), "value_count": st["value_count"], "rows": info["rows"],
            "sample_shape": [info["rows"], 450], "fill_count": st["fill_count"], "zero_count": st["zero_count"],
            "distinct_values": st["distinct_values"], "modal_value": st["modal_value"],
            "min": st["min"], "max_non_fill": st["max_non_fill"], "stored_chunk_bytes": info["stored"],
            "fletcher32": info["fletcher32"], "processor_version": "2.4.0",
            "sha256": hashlib.sha256(sample).hexdigest(), "source_key": g["key"], "source_etag": g["etag"],
            "source_field": "PRODUCT/qa_value",
        }
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{g['granule_id']}: index field {key}={row.get(key)!r}, expected {value!r}")
        if abs(row["modal_fraction"] - st["modal_fraction"]) > 1e-7:
            fail(f"{g['granule_id']}: modal_fraction mismatch")
        total_bytes += len(sample)
        print(f"ok {g['granule_id']} rows={info['rows']} distinct={st['distinct_values']} "
              f"modal={st['modal_value']}@{st['modal_fraction']:.3f} zero={st['zero_count']} fill={st['fill_count']}")
    os.rmdir(tmp_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == Q.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if (s["sample_count"], s["total_size_bytes"]) != (len(rows), total_bytes):
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")


if __name__ == "__main__":
    main()
