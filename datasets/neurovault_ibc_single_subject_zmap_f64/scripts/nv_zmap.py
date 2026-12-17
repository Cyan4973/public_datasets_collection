#!/usr/bin/env python3
"""NeuroVault collection 6618 (IBC) single-subject Z maps -> raw LE float64.

Subcommands:
  check-license   validate the downloaded NeuroVault FAQ page (CC0 clause)
  check-collection validate the downloaded collection 6618 API record
  check-record    validate one downloaded per-image API record against selection.tsv
  check-nifti     validate one downloaded .nii.gz map (header + payload); print sha256
  build           decode every selected map into samples + index + stats
  verify          independently re-derive and check samples, index and manifest

Pure standard library. The NIfTI-1 header is parsed with struct; voxels are
taken byte-for-byte from vox_offset (the source is little-endian float64, so
the stored bytes are already the canonical output encoding).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import math
import re
import statistics
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "neurovault_ibc_single_subject_zmap_f64"
SERIES_ID = "ibc_zmap_f64"
COLLECTION_ID = 6618
COLLECTION_IMAGES = 9532
COLLECTION_DOI = "10.1038/s41597-020-00670-4"
SHAPE = (105, 127, 105)
VALUE_COUNT = SHAPE[0] * SHAPE[1] * SHAPE[2]  # 1,400,175
VOX_OFFSET = 352
PAYLOAD_BYTES = VALUE_COUNT * 8
EXPECTED_SAMPLES = 50
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000
NAME_RE = re.compile(r"^(sub-\d+)_(ses-\d+)_task-(.+?)_(dir-ap|dir-pa)_(.+)$")
SELECTION_HEADER = ["api_id", "name", "subject", "task", "contrast", "file_size", "url"]


class Invalid(Exception):
    pass


# ----------------------------------------------------------------- selection
def read_selection(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != SELECTION_HEADER:
        raise Invalid(f"{path}: unexpected selection header")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split("\t")
        if len(f) != len(SELECTION_HEADER):
            raise Invalid(f"{path}: malformed row {line!r}")
        row = dict(zip(SELECTION_HEADER, f))
        row["api_id"] = int(row["api_id"])
        row["file_size"] = int(row["file_size"])
        m = NAME_RE.match(row["name"])
        if not m or m.group(1) != row["subject"] or m.group(3) != row["task"] or m.group(5) != row["contrast"]:
            raise Invalid(f"{path}: name does not match subject/task/contrast for {row['api_id']}")
        if not row["url"].startswith(f"https://neurovault.org/media/images/{COLLECTION_ID}/"):
            raise Invalid(f"{path}: unexpected url {row['url']}")
        rows.append(row)
    ids = [r["api_id"] for r in rows]
    if len(ids) != len(set(ids)) or ids != sorted(ids):
        raise Invalid(f"{path}: api ids must be unique and sorted")
    if len(rows) != EXPECTED_SAMPLES:
        raise Invalid(f"{path}: expected {EXPECTED_SAMPLES} rows, found {len(rows)}")
    return rows


# ------------------------------------------------------------------- NIfTI
def decode_map(gz_path: Path) -> tuple[bytes, dict]:
    """Return (payload_le_bytes, header_info). Raises Invalid on any deviation."""
    try:
        data = gzip.decompress(gz_path.read_bytes())
    except (OSError, EOFError, zlib.error) as exc:
        raise Invalid(f"{gz_path.name}: invalid gzip stream: {exc}") from exc
    if len(data) != VOX_OFFSET + PAYLOAD_BYTES:
        raise Invalid(f"{gz_path.name}: decompressed length {len(data)} != {VOX_OFFSET + PAYLOAD_BYTES}")
    if struct.unpack_from("<i", data, 0)[0] != 348:
        raise Invalid(f"{gz_path.name}: sizeof_hdr is not little-endian 348")
    if data[344:348] != b"n+1\0":
        raise Invalid(f"{gz_path.name}: not a NIfTI-1 single-file image (magic {data[344:348]!r})")
    dims = struct.unpack_from("<8h", data, 40)
    if dims[0] != 3 or tuple(dims[1:4]) != SHAPE or any(d not in (0, 1) for d in dims[4:]):
        raise Invalid(f"{gz_path.name}: unexpected dim {dims}")
    datatype, bitpix = struct.unpack_from("<hh", data, 70)
    if datatype != 64 or bitpix != 64:
        raise Invalid(f"{gz_path.name}: datatype={datatype} bitpix={bitpix}, expected 64/64")
    pixdim = struct.unpack_from("<8f", data, 76)
    if tuple(round(p, 4) for p in pixdim[1:4]) != (1.5, 1.5, 1.5):
        raise Invalid(f"{gz_path.name}: unexpected voxel size {pixdim[1:4]}")
    vox_offset = struct.unpack_from("<f", data, 108)[0]
    if vox_offset != float(VOX_OFFSET):
        raise Invalid(f"{gz_path.name}: vox_offset={vox_offset}, expected {VOX_OFFSET}")
    slope, inter = struct.unpack_from("<ff", data, 112)
    if slope not in (0.0, 1.0) or inter != 0.0:
        raise Invalid(f"{gz_path.name}: scl_slope={slope} scl_inter={inter}")
    if data[348:352] != b"\0\0\0\0":
        raise Invalid(f"{gz_path.name}: NIfTI extensions present")
    descrip = data[148:228].split(b"\0", 1)[0].decode("latin-1")
    if not descrip.startswith("stat of contrast"):
        raise Invalid(f"{gz_path.name}: unexpected descrip {descrip!r}")
    payload = data[VOX_OFFSET:]
    return payload, {"dim": list(dims), "datatype": datatype, "bitpix": bitpix,
                     "pixdim": list(pixdim[1:4]), "scl_slope": slope, "scl_inter": inter,
                     "descrip": descrip}


def payload_stats(payload: bytes) -> dict:
    vals = array("d")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    if len(vals) != VALUE_COUNT:
        raise Invalid("payload length mismatch")
    zeros = 0
    nonfinite = 0
    lo = math.inf
    hi = -math.inf
    for v in vals:
        if v == 0.0:
            zeros += 1
        elif not math.isfinite(v):
            nonfinite += 1
            continue
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    nz = VALUE_COUNT - zeros
    distinct = len(set(vals))
    return {"zero_count": zeros, "nonzero_count": nz, "nonfinite_count": nonfinite,
            "zero_fraction": zeros / VALUE_COUNT, "min": lo, "max": hi,
            "distinct_values": distinct}


def check_payload_stats(name: str, st: dict) -> None:
    if st["nonfinite_count"]:
        raise Invalid(f"{name}: {st['nonfinite_count']} non-finite voxels")
    if not (st["min"] < 0.0 < st["max"]):
        raise Invalid(f"{name}: degenerate Z range [{st['min']}, {st['max']}]")
    if st["nonzero_count"] < 0.05 * VALUE_COUNT:
        raise Invalid(f"{name}: only {st['nonzero_count']} nonzero voxels (degenerate mask)")
    if st["distinct_values"] < 10_000:
        raise Invalid(f"{name}: only {st['distinct_values']} distinct values")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------- check cmds
def cmd_check_license(args) -> None:
    text = Path(args.faq).read_text(encoding="utf-8", errors="replace")
    flat = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    needle = "All data in NeuroVault (with exclusion of private collections) is distributed under CC0 license"
    if needle not in flat:
        raise Invalid("NeuroVault FAQ no longer contains the CC0 license clause")
    print(f"license ok: {needle!r}")


def cmd_check_collection(args) -> None:
    rec = json.loads(Path(args.record).read_text(encoding="utf-8"))
    checks = {"id": COLLECTION_ID, "number_of_images": COLLECTION_IMAGES, "private": False,
              "DOI": COLLECTION_DOI}
    for k, v in checks.items():
        if rec.get(k) != v:
            raise Invalid(f"collection record field {k}={rec.get(k)!r}, expected {v!r}")
    print(f"collection ok: {rec['name']}")


def cmd_check_record(args) -> None:
    rows = {r["api_id"]: r for r in read_selection(Path(args.selection))}
    row = rows[int(args.api_id)]
    rec = json.loads(Path(args.record).read_text(encoding="utf-8"))
    expect = {"id": row["api_id"], "collection_id": COLLECTION_ID, "name": row["name"],
              "file_size": row["file_size"], "map_type": "Z map",
              "analysis_level": "single-subject", "data_origin": "volume",
              "is_thresholded": False, "task": row["task"], "subject_id": row["subject"],
              "number_of_subjects": 1}
    for k, v in expect.items():
        if rec.get(k) != v:
            raise Invalid(f"image {row['api_id']}: API field {k}={rec.get(k)!r}, expected {v!r}")
    if rec.get("file", "").replace("http://", "https://", 1) != row["url"]:
        raise Invalid(f"image {row['api_id']}: API file url {rec.get('file')!r} != {row['url']!r}")
    print(f"record ok {row['api_id']} {row['name']}")


def cmd_check_nifti(args) -> None:
    path = Path(args.gz)
    size = path.stat().st_size
    if size != args.size:
        raise Invalid(f"{path.name}: size {size} != pinned API file_size {args.size}")
    payload, _hdr = decode_map(path)
    st = payload_stats(payload)
    check_payload_stats(path.name, st)
    print(sha256_file(path))


# -------------------------------------------------------------------- build
def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['api_id']}_{row['name']}.f64le.bin"


def load_checksums(path: Path) -> dict[int, tuple[int, str]]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        if line.strip():
            api_id, size, sha = line.split("\t")
            out[int(api_id)] = (int(size), sha)
    return out


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    rows = read_selection(Path(args.selection))
    sums = load_checksums(dl / "checksums.tsv")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    zlib_ratios = []
    zero_fracs = []
    for row in rows:
        gz = dl / "maps" / f"{row['api_id']}.nii.gz"
        size, sha = sums[row["api_id"]]
        if gz.stat().st_size != row["file_size"] or size != row["file_size"]:
            raise Invalid(f"{gz.name}: size mismatch vs selection")
        if sha256_file(gz) != sha:
            raise Invalid(f"{gz.name}: sha256 mismatch vs download checksums.tsv")
        payload, hdr = decode_map(gz)
        st = payload_stats(payload)
        check_payload_stats(gz.name, st)
        rel = sample_rel(row)
        (data_root / rel).write_bytes(payload)
        ratio = len(payload) / len(zlib.compress(payload, 6))
        zlib_ratios.append(ratio)
        zero_fracs.append(st["zero_fraction"])
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(payload), "value_count": VALUE_COUNT,
            "shape_xyz": list(SHAPE), "axis_order": "x_fastest",
            "source_api_id": row["api_id"], "source_name": row["name"],
            "subject": row["subject"], "task": row["task"], "contrast": row["contrast"],
            "source_url": row["url"], "source_sha256": sha,
            "min": st["min"], "max": st["max"], "zero_fraction": st["zero_fraction"],
            "distinct_values": st["distinct_values"],
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        })
        print(f"{row['api_id']} {row['name']} zero={st['zero_fraction']:.4f} "
              f"min={st['min']:.4f} max={st['max']:.4f} zlib6={ratio:.3f}", flush=True)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_values = sum(r["value_count"] for r in index_rows)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise Invalid(f"primary bytes {total_bytes} exceed cap")
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    agg = hashlib.sha256()
    for r in index_rows:
        agg.update(bytes.fromhex(r["sample_sha256"]))
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
        "total_values": total_values, "total_size_bytes": total_bytes,
        "subjects": sorted({r["subject"] for r in index_rows}),
        "tasks": sorted({r["task"] for r in index_rows}),
        "zero_fraction_min": min(zero_fracs), "zero_fraction_median": statistics.median(zero_fracs),
        "zero_fraction_max": max(zero_fracs),
        "zlib6_ratio_min": min(zlib_ratios), "zlib6_ratio_median": statistics.median(zlib_ratios),
        "zlib6_ratio_max": max(zlib_ratios),
        "global_min": min(r["min"] for r in index_rows), "global_max": max(r["max"] for r in index_rows),
        "aggregate_sample_sha256_of_sha256s": agg.hexdigest(),
    }
    fdir = data_root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))


# ------------------------------------------------------------------- verify
def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    rows = read_selection(Path(args.selection))
    sums = load_checksums(dl / "checksums.tsv")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise Invalid("manifest must declare exactly one series ibc_zmap_f64")
    ms = series[0]
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        raise Invalid(f"index has {len(index)} rows, selection {len(rows)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r)).name for r in rows)
    if on_disk != expected_names:
        raise Invalid("sample directory contents differ from selection")
    seen_hashes = set()
    total_bytes = 0
    for row, ent in zip(rows, index):
        rel = sample_rel(row)
        if ent["sample_path"] != rel or ent["source_api_id"] != row["api_id"]:
            raise Invalid(f"index order/path mismatch at {row['api_id']}")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                 "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                 "sample_size_bytes": PAYLOAD_BYTES, "value_count": VALUE_COUNT,
                 "float_format": "ieee754"}
        for k, v in fixed.items():
            if ent.get(k) != v:
                raise Invalid(f"index field {k}={ent.get(k)!r} for {row['api_id']}")
        gz = dl / "maps" / f"{row['api_id']}.nii.gz"
        if sha256_file(gz) != sums[row["api_id"]][1] or ent["source_sha256"] != sums[row["api_id"]][1]:
            raise Invalid(f"{gz.name}: source sha256 mismatch")
        # independent re-derivation from the source file
        payload, _ = decode_map(gz)
        sample = (data_root / rel).read_bytes()
        if sample != payload:
            raise Invalid(f"{rel}: sample bytes differ from re-decoded NIfTI payload")
        h = hashlib.sha256(sample).hexdigest()
        if h != ent["sample_sha256"]:
            raise Invalid(f"{rel}: sample sha256 differs from index")
        if h in seen_hashes:
            raise Invalid(f"{rel}: duplicate sample content")
        seen_hashes.add(h)
        st = payload_stats(sample)
        check_payload_stats(rel, st)
        for k in ("min", "max", "zero_fraction", "distinct_values"):
            if ent[k] != st[k]:
                raise Invalid(f"{rel}: index {k}={ent[k]!r} != recomputed {st[k]!r}")
        total_bytes += len(sample)
    values = [e["value_count"] for e in index]
    total_values = sum(values)
    if not (total_values >= MIN_TOTAL_VALUES or total_bytes >= 100_000):
        raise Invalid("aggregate floor not met")
    if statistics.median(values) < MIN_MEDIAN_VALUES:
        raise Invalid("median sample floor not met")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise Invalid("primary output exceeds 1 GB cap")
    if ms["sample_count"] != len(index) or ms["total_size_bytes"] != total_bytes:
        raise Invalid(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                      f"!= realized {len(index)}/{total_bytes}")
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"], ms["role"]) != ("float", 64, "little", "primary"):
        raise Invalid("manifest series typing mismatch")
    print(f"verify ok: {len(index)} samples, {total_values} values, {total_bytes} bytes, "
          f"{len({r['subject'] for r in rows})} subjects, {len({r['task'] for r in rows})} tasks")


# ------------------------------------------------------------------ selftest
def cmd_selftest(args) -> None:
    """Build a synthetic NIfTI-1 float64 map and check decode + rejections."""
    import random
    import tempfile
    rnd = random.Random(7)
    vals = array("d", [0.0] * VALUE_COUNT)
    for i in range(0, VALUE_COUNT, 3):
        vals[i] = rnd.gauss(0.0, 2.0)
    payload = vals.tobytes() if sys.byteorder == "little" else None

    def header(**over):
        h = bytearray(348)
        struct.pack_into("<i", h, 0, 348)
        struct.pack_into("<8h", h, 40, *over.get("dim", (3, *SHAPE, 1, 1, 1, 1)))
        struct.pack_into("<hh", h, 70, over.get("datatype", 64), over.get("bitpix", 64))
        struct.pack_into("<8f", h, 76, -1.0, 1.5, 1.5, 1.5, 1, 1, 1, 1)
        struct.pack_into("<f", h, 108, over.get("vox_offset", 352.0))
        struct.pack_into("<ff", h, 112, over.get("slope", 1.0), over.get("inter", 0.0))
        h[148:148 + 22] = b"stat of contrast [1 0]"
        h[344:348] = b"n+1\0"
        return bytes(h) + b"\0\0\0\0"

    with tempfile.TemporaryDirectory() as td:
        good = Path(td) / "good.nii.gz"
        good.write_bytes(gzip.compress(header() + payload))
        got, _ = decode_map(good)
        assert got == payload, "decode mismatch"
        st = payload_stats(got)
        check_payload_stats("good", st)
        assert st["min"] == min(vals) and st["max"] == max(vals)
        bad_cases = {"datatype": dict(datatype=16, bitpix=32), "slope": dict(slope=2.0),
                     "inter": dict(inter=1.0), "voxoff": dict(vox_offset=400.0),
                     "dim": dict(dim=(3, 105, 127, 104, 1, 1, 1, 1))}
        for name, over in bad_cases.items():
            p = Path(td) / f"{name}.nii.gz"
            p.write_bytes(gzip.compress(header(**over) + payload))
            try:
                decode_map(p)
            except Invalid:
                continue
            raise AssertionError(f"bad case {name} accepted")
        trunc = Path(td) / "trunc.nii.gz"
        trunc.write_bytes(gzip.compress(header() + payload[:-8]))
        try:
            decode_map(trunc)
            raise AssertionError("truncated accepted")
        except Invalid:
            pass
        const = array("d", [0.0] * VALUE_COUNT)
        try:
            check_payload_stats("const", payload_stats(const.tobytes()))
            raise AssertionError("constant accepted")
        except Invalid:
            pass
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("--faq", required=True)
    p = sub.add_parser("check-collection"); p.add_argument("--record", required=True)
    p = sub.add_parser("check-record")
    p.add_argument("--selection", required=True); p.add_argument("--api-id", required=True)
    p.add_argument("--record", required=True)
    p = sub.add_parser("check-nifti"); p.add_argument("--gz", required=True)
    p.add_argument("--size", type=int, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True); p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        {"check-license": cmd_check_license, "check-collection": cmd_check_collection,
         "check-record": cmd_check_record, "check-nifti": cmd_check_nifti,
         "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)
    except Invalid as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
