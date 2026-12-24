#!/usr/bin/env python3
"""NeuroVault collection 1435 FSL FEAT subject-level Z maps -> raw LE float32.

Subcommands:
  check-license    validate the downloaded NeuroVault FAQ page (CC0 clause)
  check-collection validate the downloaded collection 1435 API record
  check-listing    validate every selection.tsv row against the downloaded API image listing
  check-nifti      validate one downloaded .nii.gz map (header + payload); print sha256
  build            decode every selected map into samples + index + stats
  verify           independently re-derive and check samples, index and manifest
  selftest         synthetic NIfTI-1 float32 decode / rejection test

Pure standard library. The NIfTI-1 header is parsed with struct; voxels are
taken byte-for-byte from the header's vox_offset (the source is little-endian
IEEE float32, so the stored bytes are already the canonical output encoding).
"""

from __future__ import annotations

import argparse
import collections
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

DATASET_ID = "neurovault_c1435_fsl_feat_subject_zstat_map_f32"
SERIES_ID = "fsl_subject_zstat_f32"
COLLECTION_ID = 1435
COLLECTION_NAME = "OpenfMRI analyses: subject and group levels (NIDM-Results)"
COLLECTION_OWNER = "AlexBowring"
EXPECTED_SAMPLES = 191
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_NONZERO_FRACTION = 0.05
MIN_DISTINCT = 5_000
SELECTION_HEADER = ["api_id", "study", "subject", "stat_file", "contrast", "file_size", "url"]
STUDIES = {"ds005", "ds008", "ds011", "ds052", "ds107", "ds114"}
URL_RE = re.compile(
    r"^https://neurovault\.org/media/images/1435/fsl_(ds\d{3})_(sub-\d{2})\.nidm/"
    r"(ZStatistic(?:_T00[1-9])?)\.nii\.gz$"
)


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
        m = URL_RE.match(row["url"])
        if not m or (m.group(1), m.group(2), m.group(3)) != (row["study"], row["subject"], row["stat_file"]):
            raise Invalid(f"{path}: url does not match study/subject/stat_file for {row['api_id']}")
        if row["study"] not in STUDIES:
            raise Invalid(f"{path}: unexpected study {row['study']}")
        rows.append(row)
    ids = [r["api_id"] for r in rows]
    if len(ids) != len(set(ids)) or ids != sorted(ids):
        raise Invalid(f"{path}: api ids must be unique and sorted")
    if len(rows) != EXPECTED_SAMPLES:
        raise Invalid(f"{path}: expected {EXPECTED_SAMPLES} rows, found {len(rows)}")
    return rows


# ------------------------------------------------------------------- NIfTI
def decode_map(raw_gz: bytes, label: str) -> tuple[bytes, dict]:
    """Return (payload_le_bytes, header_info). Raises Invalid on any deviation."""
    try:
        data = gzip.decompress(raw_gz)
    except (OSError, EOFError, zlib.error) as exc:
        raise Invalid(f"{label}: invalid gzip stream: {exc}") from exc
    if len(data) < 352:
        raise Invalid(f"{label}: decompressed length {len(data)} shorter than a NIfTI-1 header")
    if struct.unpack_from("<i", data, 0)[0] != 348:
        raise Invalid(f"{label}: sizeof_hdr is not little-endian 348")
    if data[344:348] != b"n+1\0":
        raise Invalid(f"{label}: not a NIfTI-1 single-file image (magic {data[344:348]!r})")
    dims = struct.unpack_from("<8h", data, 40)
    if not (dims[0] == 3 or (dims[0] == 4 and dims[4] == 1)):
        raise Invalid(f"{label}: not a 3D volume, dim={dims}")
    if any(d not in (0, 1) for d in dims[4:dims[0] + 1 if dims[0] > 3 else 4]):
        raise Invalid(f"{label}: extra dimensions, dim={dims}")
    nx, ny, nz = dims[1:4]
    if (nx, ny) != (64, 64) or not (16 <= nz <= 48):
        raise Invalid(f"{label}: unexpected subject-level grid {nx}x{ny}x{nz}")
    datatype, bitpix = struct.unpack_from("<hh", data, 70)
    if datatype != 16 or bitpix != 32:
        raise Invalid(f"{label}: datatype={datatype} bitpix={bitpix}, expected 16/32 (float32)")
    pixdim = struct.unpack_from("<8f", data, 76)
    vox_offset_f = struct.unpack_from("<f", data, 108)[0]
    if not (vox_offset_f >= 352.0 and vox_offset_f == int(vox_offset_f)):
        raise Invalid(f"{label}: invalid vox_offset {vox_offset_f}")
    vox_offset = int(vox_offset_f)
    slope, inter = struct.unpack_from("<ff", data, 112)
    if slope not in (0.0, 1.0) or inter != 0.0:
        raise Invalid(f"{label}: scl_slope={slope} scl_inter={inter}")
    count = nx * ny * nz
    if len(data) != vox_offset + 4 * count:
        raise Invalid(f"{label}: decompressed length {len(data)} != vox_offset {vox_offset} + 4*{count}")
    descrip = data[148:228].split(b"\0", 1)[0].decode("latin-1")
    payload = data[vox_offset:]
    return payload, {"shape_xyz": [nx, ny, nz], "vox_offset": vox_offset,
                     "pixdim": [round(p, 6) for p in pixdim[1:4]], "scl_slope": slope,
                     "scl_inter": inter, "descrip": descrip}


def as_floats(payload: bytes) -> array:
    vals = array("f")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def payload_stats(payload: bytes) -> dict:
    vals = as_floats(payload)
    n = len(vals)
    zeros = 0
    nonfinite = 0
    neg = 0
    lo = math.inf
    hi = -math.inf
    for v in vals:
        if v == 0.0:
            zeros += 1
        elif not math.isfinite(v):
            nonfinite += 1
            continue
        elif v < 0.0:
            neg += 1
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    return {"value_count": n, "zero_count": zeros, "nonzero_count": n - zeros,
            "negative_count": neg, "nonfinite_count": nonfinite,
            "zero_fraction": zeros / n if n else 1.0, "min": lo, "max": hi,
            "distinct_values": len(set(vals))}


def check_payload_stats(name: str, st: dict) -> None:
    if st["nonfinite_count"]:
        raise Invalid(f"{name}: {st['nonfinite_count']} non-finite (NaN/Inf) voxels")
    if not (st["min"] < 0.0 < st["max"]):
        raise Invalid(f"{name}: degenerate Z range [{st['min']}, {st['max']}]")
    if st["nonzero_count"] < MIN_NONZERO_FRACTION * st["value_count"]:
        raise Invalid(f"{name}: only {st['nonzero_count']} nonzero voxels (degenerate mask)")
    if st["distinct_values"] < MIN_DISTINCT:
        raise Invalid(f"{name}: only {st['distinct_values']} distinct values")


def negated_digest(payload: bytes) -> str:
    """sha256 of the sign-flipped map (zeros stay +0.0) for sign-flip duplicate detection."""
    vals = as_floats(payload)
    neg = array("f", (-v + 0.0 for v in vals))
    if sys.byteorder != "little":
        neg.byteswap()
    return hashlib.sha256(neg.tobytes()).hexdigest()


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
    checks = {"id": COLLECTION_ID, "private": False, "name": COLLECTION_NAME,
              "owner_name": COLLECTION_OWNER}
    for k, v in checks.items():
        if rec.get(k) != v:
            raise Invalid(f"collection record field {k}={rec.get(k)!r}, expected {v!r}")
    print(f"collection ok: {rec['name']} (number_of_images={rec.get('number_of_images')})")


def cmd_check_listing(args) -> None:
    rows = read_selection(Path(args.selection))
    listing = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    by_id = {int(r["id"]): r for r in listing.get("results", [])}
    for row in rows:
        rec = by_id.get(row["api_id"])
        if rec is None:
            raise Invalid(f"image {row['api_id']} missing from API listing")
        expect = {"collection_id": COLLECTION_ID, "file_size": row["file_size"], "map_type": "Z map",
                  "is_thresholded": False, "data_origin": "volume",
                  "name": f"Z-Statistic Map: {row['contrast']}"}
        for k, v in expect.items():
            if rec.get(k) != v:
                raise Invalid(f"image {row['api_id']}: API field {k}={rec.get(k)!r}, expected {v!r}")
        url = rec.get("file", "")
        if "https://" + url.split("://", 1)[-1] != row["url"]:
            raise Invalid(f"image {row['api_id']}: API file url {url!r} != {row['url']!r}")
    print(f"listing ok: {len(rows)} selected images match the API listing ({listing.get('count')} images listed)")


def cmd_check_nifti(args) -> None:
    path = Path(args.gz)
    size = path.stat().st_size
    if size != args.size:
        raise Invalid(f"{path.name}: size {size} != pinned API file_size {args.size}")
    payload, _hdr = decode_map(path.read_bytes(), path.name)
    st = payload_stats(payload)
    check_payload_stats(path.name, st)
    print(sha256_file(path))


# -------------------------------------------------------------------- build
def sample_rel(row: dict) -> str:
    return (f"samples/{DATASET_ID}/{SERIES_ID}/"
            f"{row['api_id']}_{row['study']}_{row['subject']}_{row['stat_file']}.f32le.bin")


def load_checksums(path: Path) -> dict[int, tuple[int, str]]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        if line.strip():
            api_id, size, sha = line.split("\t")
            out[int(api_id)] = (int(size), sha)
    return out


def decode_selected(data_root: Path, rows: list[dict], sums: dict) -> list[tuple[dict, bytes, dict]]:
    dl = data_root / "downloads" / DATASET_ID / "maps"
    out = []
    for row in rows:
        gz = dl / f"{row['api_id']}.nii.gz"
        if row["api_id"] not in sums:
            raise Invalid(f"{gz.name}: missing from checksums.tsv")
        size, sha = sums[row["api_id"]]
        raw = gz.read_bytes()
        if len(raw) != row["file_size"] or size != row["file_size"]:
            raise Invalid(f"{gz.name}: size mismatch vs selection")
        if hashlib.sha256(raw).hexdigest() != sha:
            raise Invalid(f"{gz.name}: sha256 mismatch vs download checksums.tsv")
        payload, hdr = decode_map(raw, gz.name)
        hdr["source_sha256"] = sha
        out.append((row, payload, hdr))
    return out


def dedup(decoded: list[tuple[dict, bytes, dict]]) -> tuple[list, list[dict]]:
    """Drop later (higher api_id) exact or sign-flipped duplicates of an earlier map."""
    seen: dict[str, int] = {}
    kept, dropped = [], []
    for row, payload, hdr in decoded:
        h = hashlib.sha256(payload).hexdigest()
        hn = negated_digest(payload)
        if h in seen or hn in seen:
            dropped.append({"api_id": row["api_id"], "duplicate_of": seen.get(h, seen.get(hn)),
                            "kind": "exact" if h in seen else "sign_flip"})
            continue
        seen[h] = row["api_id"]
        kept.append((row, payload, hdr, h))
    return kept, dropped


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    rows = read_selection(Path(args.selection))
    sums = load_checksums(dl / "checksums.tsv")
    decoded = decode_selected(data_root, rows, sums)
    kept, dropped = dedup(decoded)
    for d in dropped:
        print(f"dropped duplicate {d}", flush=True)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    zlib_ratios, zero_fracs = [], []
    for row, payload, hdr, h in kept:
        st = payload_stats(payload)
        check_payload_stats(row["url"], st)
        rel = sample_rel(row)
        (data_root / rel).write_bytes(payload)
        ratio = len(payload) / len(zlib.compress(payload, 6))
        zlib_ratios.append(ratio)
        zero_fracs.append(st["zero_fraction"])
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": st["value_count"],
            "shape_xyz": hdr["shape_xyz"], "axis_order": "x_fastest",
            "pixdim_mm": hdr["pixdim"], "source_vox_offset": hdr["vox_offset"],
            "source_api_id": row["api_id"], "study": row["study"], "subject": row["subject"],
            "stat_file": row["stat_file"], "contrast": row["contrast"],
            "source_url": row["url"], "source_sha256": hdr["source_sha256"],
            "min": st["min"], "max": st["max"], "zero_fraction": st["zero_fraction"],
            "distinct_values": st["distinct_values"], "sample_sha256": h,
        })
        print(f"{row['api_id']} {row['study']} {row['subject']} {row['stat_file']} "
              f"shape={hdr['shape_xyz']} zero={st['zero_fraction']:.4f} min={st['min']:.4f} "
              f"max={st['max']:.4f} distinct={st['distinct_values']} zlib6={ratio:.3f}", flush=True)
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
    values = [r["value_count"] for r in index_rows]
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
        "dropped_duplicates": dropped,
        "total_values": total_values, "total_size_bytes": total_bytes,
        "value_count_min": min(values), "value_count_median": statistics.median(values),
        "value_count_max": max(values),
        "per_study_counts": dict(sorted(collections.Counter(r["study"] for r in index_rows).items())),
        "per_shape_counts": dict(sorted(collections.Counter("x".join(map(str, r["shape_xyz"]))
                                                            for r in index_rows).items())),
        "per_contrast_counts": dict(sorted(collections.Counter(f"{r['study']}:{r['contrast']}"
                                                               for r in index_rows).items())),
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
        raise Invalid(f"manifest must declare exactly one series {SERIES_ID}")
    ms = series[0]
    # independent re-derivation from the source files, including duplicate policy
    decoded = decode_selected(data_root, rows, sums)
    kept, dropped = dedup(decoded)
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(kept):
        raise Invalid(f"index has {len(index)} rows, re-derivation keeps {len(kept)} (dropped {dropped})")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r)).name for r, _, _, _ in kept)
    if on_disk != expected_names:
        raise Invalid("sample directory contents differ from the re-derived selection")
    seen = set()
    total_bytes = 0
    for (row, payload, hdr, h), ent in zip(kept, index):
        rel = sample_rel(row)
        if ent["sample_path"] != rel or ent["source_api_id"] != row["api_id"]:
            raise Invalid(f"index order/path mismatch at {row['api_id']}")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                 "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                 "sample_size_bytes": len(payload), "value_count": len(payload) // 4,
                 "float_format": "ieee754", "shape_xyz": hdr["shape_xyz"],
                 "source_sha256": hdr["source_sha256"]}
        for k, v in fixed.items():
            if ent.get(k) != v:
                raise Invalid(f"index field {k}={ent.get(k)!r} != {v!r} for {row['api_id']}")
        if ent["value_count"] != hdr["shape_xyz"][0] * hdr["shape_xyz"][1] * hdr["shape_xyz"][2]:
            raise Invalid(f"{rel}: value_count does not match header shape")
        sample = (data_root / rel).read_bytes()
        if sample != payload:
            raise Invalid(f"{rel}: sample bytes differ from re-decoded NIfTI payload")
        sh = hashlib.sha256(sample).hexdigest()
        if sh != ent["sample_sha256"]:
            raise Invalid(f"{rel}: sample sha256 differs from index")
        if sh in seen or negated_digest(sample) in seen:
            raise Invalid(f"{rel}: duplicate or sign-flipped sample content")
        seen.add(sh)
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
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"], ms["role"]) != ("float", 32, "little", "primary"):
        raise Invalid("manifest series typing mismatch")
    studies = collections.Counter(e["study"] for e in index)
    print(f"verify ok: {len(index)} samples, {total_values} values, {total_bytes} bytes, "
          f"dropped duplicates {len(dropped)}, per-study {dict(sorted(studies.items()))}")


# ------------------------------------------------------------------ selftest
def cmd_selftest(args) -> None:
    """Build synthetic NIfTI-1 float32 maps and check decode + rejections."""
    import random
    rnd = random.Random(11)
    shape = (64, 64, 21)
    n = shape[0] * shape[1] * shape[2]
    vals = array("f", [0.0] * n)
    for i in range(0, n, 3):
        vals[i] = rnd.gauss(0.0, 2.0)
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    payload = vals.tobytes()

    def header(ext: int = 0, **over):
        h = bytearray(348)
        struct.pack_into("<i", h, 0, 348)
        struct.pack_into("<8h", h, 40, *over.get("dim", (3, *shape, 1, 1, 1, 1)))
        struct.pack_into("<hh", h, 70, over.get("datatype", 16), over.get("bitpix", 32))
        struct.pack_into("<8f", h, 76, -1.0, 3.125, 3.125, 4.0, 1, 1, 1, 1)
        struct.pack_into("<f", h, 108, over.get("vox_offset", 352.0 + ext))
        struct.pack_into("<ff", h, 112, over.get("slope", 0.0), over.get("inter", 0.0))
        h[344:348] = over.get("magic", b"n+1\0")
        return bytes(h) + (b"\1\0\0\0" + b"\0" * ext if ext else b"\0\0\0\0")

    good, _ = decode_map(gzip.compress(header() + payload), "good")
    assert good == payload, "decode mismatch"
    st = payload_stats(good)
    check_payload_stats("good", st)
    assert st["min"] == min(vals) and st["max"] == max(vals) and st["value_count"] == n
    # header-declared vox_offset with an extension block (not hard-coded 352)
    ext, hdr = decode_map(gzip.compress(header(ext=32) + payload), "ext")
    assert ext == payload and hdr["vox_offset"] == 384
    # 4D with a singleton 4th dim is fine
    four, _ = decode_map(gzip.compress(header(dim=(4, *shape, 1, 1, 1, 1)) + payload), "4d1")
    assert four == payload
    bad_cases = {"datatype": dict(datatype=64, bitpix=64), "slope": dict(slope=2.0),
                 "inter": dict(inter=1.0), "voxoff": dict(vox_offset=400.0),
                 "dim4": dict(dim=(4, *shape, 3, 1, 1, 1)), "grid": dict(dim=(3, 91, 109, 91, 1, 1, 1, 1)),
                 "magic": dict(magic=b"ni1\0")}
    for name, over in bad_cases.items():
        try:
            decode_map(gzip.compress(header(**over) + payload), name)
        except Invalid:
            continue
        raise AssertionError(f"bad case {name} accepted")
    try:
        decode_map(gzip.compress(header() + payload[:-4]), "trunc")
        raise AssertionError("truncated accepted")
    except Invalid:
        pass
    try:
        decode_map(b"not gzip", "nogz")
        raise AssertionError("non-gzip accepted")
    except Invalid:
        pass
    nanv = array("f", vals)
    nanv[5] = float("nan")
    for label, arr in (("nan", nanv), ("const", array("f", [0.0] * n))):
        try:
            check_payload_stats(label, payload_stats(arr.tobytes()))
            raise AssertionError(f"{label} accepted")
        except Invalid:
            pass
    # sign-flip duplicate detection
    flipped = array("f", (-v + 0.0 for v in vals)).tobytes()
    assert negated_digest(payload) == hashlib.sha256(flipped).hexdigest()
    rows = [({"api_id": 1}, payload, {}), ({"api_id": 2}, flipped, {}), ({"api_id": 3}, payload, {})]
    kept, dropped = dedup(rows)
    assert [k[0]["api_id"] for k in kept] == [1]
    assert [(d["api_id"], d["kind"]) for d in dropped] == [(2, "sign_flip"), (3, "exact")]
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("--faq", required=True)
    p = sub.add_parser("check-collection"); p.add_argument("--record", required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--selection", required=True); p.add_argument("--listing", required=True)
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
         "check-listing": cmd_check_listing, "check-nifti": cmd_check_nifti,
         "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)
    except Invalid as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
