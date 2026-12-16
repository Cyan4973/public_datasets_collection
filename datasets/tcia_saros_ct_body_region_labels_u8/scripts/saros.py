#!/usr/bin/env python3
"""SAROS body-region label volumes -> uint8 annotated-slice samples.

Pure standard library. Subcommands:

  check-zip  validate the downloaded v2 archive: entry set, CRC-32 and NIfTI
             header of all 900 body-regions volumes, full decode and label
             range of the 50 selected volumes
  build      emit one uint8 sample per selected case plus samples.jsonl
  verify     re-derive every sample from the archive and check the output

Source: SAROS v2 (Koitka et al. 2023, TCIA, DOI 10.25737/SZ96-ZG60).
Each case directory holds body-regions.nii.gz, a gzip-compressed NIfTI-1
single-file volume (512 x 512 x N axial slices at 5 mm). Labels: 0 background,
1..13 body-region classes, 255 = slice not annotated (ignore). Only every
fifth axial slice (plus, occasionally, the last slice) is annotated; the other
slices are filled entirely with 255.
"""
from __future__ import annotations

import argparse
import array
import csv
import gzip
import hashlib
import io
import json
import statistics
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "tcia_saros_ct_body_region_labels_u8"
SERIES_ID = "saros_body_region_label_u8"
ZIP_PREFIX = "SAROS-Collection-NIfTI-files-v2_03-70-2024/"
MEMBER_NAME = "body-regions.nii.gz"
EXPECTED_CASES = 900
SELECT_COUNT = 50
IGNORE_LABEL = 255
ALLOWED_LABELS = frozenset(range(14)) | {IGNORE_LABEL}
KEPT_LABELS = frozenset(range(14))
SUPPORTED_DATATYPES = {2: (8, 1), 512: (16, 2)}  # NIfTI code -> (bitpix, bytes)
LABEL_NAMES = {
    0: "background",
    1: "subcutaneous_tissue",
    2: "muscle",
    3: "abdominal_cavity",
    4: "thoracic_cavity",
    5: "bones",
    6: "parotid_glands",
    7: "pericardium",
    8: "breast_implant",
    9: "mediastinum",
    10: "brain",
    11: "spinal_cord",
    12: "thyroid_glands",
    13: "submandibular_glands",
}


class DecodeError(Exception):
    pass


# --------------------------------------------------------------------------
# NIfTI-1 parsing
# --------------------------------------------------------------------------

def parse_nifti_labels(buf: bytes) -> dict:
    """Parse a NIfTI-1 single-file label volume and return uint8 voxels.

    Voxels are returned in stored order (x fastest, then y, then z).
    """
    if len(buf) < 352:
        raise DecodeError("file shorter than NIfTI-1 header")
    sizeof_hdr = struct.unpack_from("<i", buf, 0)[0]
    if sizeof_hdr != 348:
        if struct.unpack_from(">i", buf, 0)[0] == 348:
            raise DecodeError("big-endian NIfTI is not expected for SAROS")
        raise DecodeError(f"sizeof_hdr={sizeof_hdr} != 348")
    magic = buf[344:348]
    if magic != b"n+1\x00":
        raise DecodeError(f"unexpected NIfTI magic {magic!r} (need single-file n+1)")
    dim = struct.unpack_from("<8h", buf, 40)
    if dim[0] != 3:
        raise DecodeError(f"dim[0]={dim[0]} != 3")
    nx, ny, nz = dim[1], dim[2], dim[3]
    if min(nx, ny, nz) <= 0:
        raise DecodeError(f"non-positive dims {dim[1:4]}")
    datatype, bitpix = struct.unpack_from("<hh", buf, 70)
    if datatype not in SUPPORTED_DATATYPES:
        raise DecodeError(f"unsupported datatype {datatype}")
    want_bitpix, elem = SUPPORTED_DATATYPES[datatype]
    if bitpix != want_bitpix:
        raise DecodeError(f"bitpix {bitpix} inconsistent with datatype {datatype}")
    pixdim = struct.unpack_from("<8f", buf, 76)
    vox_offset_f = struct.unpack_from("<f", buf, 108)[0]
    if vox_offset_f < 352 or vox_offset_f != int(vox_offset_f):
        raise DecodeError(f"bad vox_offset {vox_offset_f}")
    vox_offset = int(vox_offset_f)
    scl_slope, scl_inter = struct.unpack_from("<ff", buf, 112)
    if scl_slope not in (0.0, 1.0):
        raise DecodeError(f"scl_slope={scl_slope} (labels must be unscaled)")
    if scl_slope == 1.0 and scl_inter != 0.0:
        raise DecodeError(f"scl_inter={scl_inter} with slope 1")
    count = nx * ny * nz
    payload = buf[vox_offset:]
    if len(payload) != count * elem:
        raise DecodeError(f"payload {len(payload)} bytes != {count}*{elem}")
    if elem == 2:
        # uint16 little-endian: every high byte must be zero to narrow losslessly
        high = payload[1::2]
        if high.count(0) != len(high):
            raise DecodeError("uint16 label value above 255; cannot narrow to uint8")
        voxels = payload[0::2]
    else:
        voxels = payload
    present = set(voxels)
    bad = present - ALLOWED_LABELS
    if bad:
        raise DecodeError(f"labels outside {{0..13,255}}: {sorted(bad)}")
    return {
        "dims": (nx, ny, nz),
        "datatype": datatype,
        "pixdim": tuple(round(float(v), 6) for v in pixdim[1:4]),
        "vox_offset": vox_offset,
        "scl_slope": float(scl_slope),
        "voxels": voxels,
    }


def annotated_slices(voxels: bytes, nx: int, ny: int, nz: int) -> tuple[list[int], list[int]]:
    """Return (kept z indices, kept z indices that still contain 255)."""
    plane = nx * ny
    kept: list[int] = []
    partial: list[int] = []
    ff = bytes([IGNORE_LABEL])
    for z in range(nz):
        s = voxels[z * plane:(z + 1) * plane]
        n255 = s.count(ff)
        if n255 == plane:
            continue
        kept.append(z)
        if n255:
            partial.append(z)
    return kept, partial


# --------------------------------------------------------------------------
# archive helpers
# --------------------------------------------------------------------------

def case_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    out: dict[str, zipfile.ZipInfo] = {}
    for info in zf.infolist():
        name = info.filename
        if name.startswith("__MACOSX/") or name.endswith("/"):
            continue
        if not name.startswith(ZIP_PREFIX) or not name.endswith("/" + MEMBER_NAME):
            continue
        case = name[len(ZIP_PREFIX):-(len(MEMBER_NAME) + 1)]
        if not (case.startswith("case_") and len(case) == 8 and case[5:].isdigit()):
            raise DecodeError(f"unexpected case directory {name}")
        if case in out:
            raise DecodeError(f"duplicate case {case}")
        out[case] = info
    return out


def select_cases(cases: list[str]) -> list[str]:
    ordered = sorted(cases)
    if len(ordered) != EXPECTED_CASES:
        raise DecodeError(f"expected {EXPECTED_CASES} body-regions volumes, found {len(ordered)}")
    return [ordered[(i * len(ordered)) // SELECT_COUNT] for i in range(SELECT_COUNT)]


def read_case(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    # zipfile takes sizes from the central directory (members use the
    # data-descriptor flag) and checks the CRC-32 when the member is read.
    gz = zf.read(info)
    return gzip.decompress(gz)


def load_seginfo(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    out = {r["id"]: r for r in rows}
    if len(out) != EXPECTED_CASES:
        raise DecodeError(f"Segmentation-Info has {len(out)} cases, expected {EXPECTED_CASES}")
    return out


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def cmd_check_zip(args: argparse.Namespace) -> None:
    with zipfile.ZipFile(args.zip) as zf:
        members = case_members(zf)
        select_cases(list(members))
        parts = [i for i in zf.infolist() if i.filename.endswith("/body-parts.nii.gz")
                 and not i.filename.startswith("__MACOSX/")]
        selected = set(select_cases(list(members)))
        dt_counts: dict[int, int] = {}
        for case in sorted(members):
            gz = zf.read(members[case])  # CRC-32 of the zip member checked here
            if case in selected:
                # full decode + label-range check for every case the build uses
                meta = parse_nifti_labels(gzip.decompress(gz))
                dt = meta["datatype"]
            else:
                # header-only sanity for the rest of the population
                head = zlib.decompressobj(31).decompress(gz, 352)
                if len(head) < 352 or struct.unpack_from("<i", head, 0)[0] != 348 or head[344:348] != b"n+1\x00":
                    raise DecodeError(f"{case}: not a NIfTI-1 single-file volume")
                dt = struct.unpack_from("<h", head, 70)[0]
                if dt not in SUPPORTED_DATATYPES:
                    raise DecodeError(f"{case}: unsupported datatype {dt}")
            dt_counts[dt] = dt_counts.get(dt, 0) + 1
        print(f"zip_ok body_regions={len(members)} body_parts_ignored={len(parts)} "
              f"fully_decoded={len(selected)} datatypes={dict(sorted(dt_counts.items()))}")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    seginfo = load_seginfo(Path(args.seginfo))
    rows = []
    records = []
    hist_total = [0] * 256
    with zipfile.ZipFile(args.zip) as zf:
        members = case_members(zf)
        selected = select_cases(list(members))
        for case in selected:
            meta = parse_nifti_labels(read_case(zf, members[case]))
            nx, ny, nz = meta["dims"]
            vox = meta["voxels"]
            kept, partial = annotated_slices(vox, nx, ny, nz)
            if partial:
                raise DecodeError(f"{case}: annotated slices still contain 255: {partial[:10]}")
            if not kept:
                raise DecodeError(f"{case}: no annotated slices")
            plane = nx * ny
            out = b"".join(vox[z * plane:(z + 1) * plane] for z in kept)
            hist = [0] * 256
            for v in set(out):
                hist[v] = out.count(bytes([v]))
            present = [v for v in range(256) if hist[v]]
            if not set(present) <= KEPT_LABELS:
                raise DecodeError(f"{case}: unexpected labels {present}")
            if len(present) < 2:
                raise DecodeError(f"{case}: constant sample")
            for v in present:
                hist_total[v] += hist[v]
            path = samples_dir / f"{case}.bin"
            path.write_bytes(out)
            info = seginfo.get(case)
            if info is None:
                raise DecodeError(f"{case} missing from Segmentation-Info")
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "role": "primary",
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(out),
                "value_count": len(out),
                "min": present[0],
                "max": present[-1],
                "sha256": hashlib.sha256(out).hexdigest(),
                "sample_geometry": "annotated_axial_slice_stack",
                "sample_rank": 3,
                "sample_axes": ["annotated_axial_slice", "y", "x"],
                "sample_shape": [len(kept), ny, nx],
                "natural_record_kind": "saros_case_body_region_label_volume",
                "case_id": case,
                "source_member": members[case].filename,
                "nifti_datatype": meta["datatype"],
                "native_shape_xyz": [nx, ny, nz],
                "pixdim_xyz_mm": list(meta["pixdim"]),
                "kept_slice_indices": kept,
                "tcia_collection": info["tcia_collection"],
                "anatomic_region": info["anatomic_region"],
                "orientation_code": info["orientation_code"],
                "label_values": present,
            }
            rows.append(row)
            records.append({
                "case_id": case,
                "native_slices": nz,
                "kept_slices": len(kept),
                "datatype": meta["datatype"],
                "zero_fraction": round(hist[0] / len(out), 6),
            })
            print(f"{case} dt={meta['datatype']} native_z={nz} kept={len(kept)} "
                  f"bytes={len(out)} labels={present}", flush=True)
    counts = [r["value_count"] for r in rows]
    total = sum(counts)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "selected_cases": [r["case_id"] for r in rows],
        "primary_samples": len(rows),
        "primary_values": total,
        "primary_sample_bytes": total,
        "median_value_count": statistics.median(counts),
        "min_value_count": min(counts),
        "max_value_count": max(counts),
        "label_histogram": {str(v): hist_total[v] for v in range(256) if hist_total[v]},
        "label_names": {str(k): v for k, v in LABEL_NAMES.items()},
        "zero_fraction": round(hist_total[0] / total, 6),
        "datatype_counts": {str(d): sum(1 for r in records if r["datatype"] == d) for d in (2, 512)},
        "records": records,
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    with Path(args.index).open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print(f"built samples={len(rows)} bytes={total} median={stats['median_value_count']} "
          f"zero_fraction={stats['zero_fraction']}")


def cmd_verify(args: argparse.Namespace) -> None:
    import tomllib

    data_root = Path(args.data_root)
    rows = [json.loads(x) for x in Path(args.index).read_text(encoding="utf-8").splitlines() if x.strip()]
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly one series")
    if {r["series_id"] for r in rows} != {SERIES_ID}:
        raise SystemExit("unexpected series in index")
    if len(rows) != SELECT_COUNT:
        raise SystemExit(f"expected {SELECT_COUNT} samples, index has {len(rows)}")

    # independent re-derivation of the selection and every sample
    expected: dict[str, tuple[str, list[int], list[int]]] = {}
    with zipfile.ZipFile(args.zip) as zf:
        members = case_members(zf)
        selected = select_cases(list(members))
        for case in selected:
            raw = gzip.decompress(zf.read(members[case]))
            # second, separate header read (does not reuse parse_nifti_labels)
            hdr = io.BytesIO(raw)
            if struct.unpack("<i", hdr.read(4))[0] != 348:
                raise SystemExit(f"{case}: bad sizeof_hdr")
            hdr.seek(40)
            d = struct.unpack("<8h", hdr.read(16))
            hdr.seek(70)
            dt = struct.unpack("<h", hdr.read(2))[0]
            hdr.seek(108)
            off = int(struct.unpack("<f", hdr.read(4))[0])
            nx, ny, nz = d[1], d[2], d[3]
            elem = {2: 1, 512: 2}[dt]
            body = raw[off:off + nx * ny * nz * elem]
            if elem == 1:
                vals = body
            else:
                arr = array.array("H")
                arr.frombytes(body)
                if sys.byteorder != "little":
                    arr.byteswap()
                if len(arr) and max(arr) > 255:
                    raise SystemExit(f"{case}: uint16 value above 255")
                vals = bytes(arr.tolist())
            plane = nx * ny
            keep = [z for z in range(nz) if vals[z * plane:(z + 1) * plane].count(b"\xff") != plane]
            out = b"".join(vals[z * plane:(z + 1) * plane] for z in keep)
            expected[case] = (hashlib.sha256(out).hexdigest(), keep, [len(keep), ny, nx])

    if [r["case_id"] for r in rows] != selected:
        raise SystemExit("index case order/selection differs from deterministic selection")
    total = 0
    counts = []
    all_labels: set[int] = set()
    seen: set[str] = set()
    for r in rows:
        case = r["case_id"]
        if r["sample_path"] in seen:
            raise SystemExit(f"duplicate path {r['sample_path']}")
        seen.add(r["sample_path"])
        if (r["numeric_kind"], r["bit_width"], r["element_size_bytes"], r["endianness"]) != ("uint", 8, 1, "little"):
            raise SystemExit(f"{case}: wrong numeric type in index")
        p = data_root / r["sample_path"]
        data = p.read_bytes()
        if len(data) != r["sample_size_bytes"] or len(data) != r["value_count"]:
            raise SystemExit(f"{case}: size mismatch")
        sha, keep, shape = expected[case]
        if hashlib.sha256(data).hexdigest() != sha or r["sha256"] != sha:
            raise SystemExit(f"{case}: sample differs from re-derived annotated slices")
        if r["kept_slice_indices"] != keep or r["sample_shape"] != shape:
            raise SystemExit(f"{case}: slice selection/shape mismatch")
        if shape[0] * shape[1] * shape[2] != len(data):
            raise SystemExit(f"{case}: shape does not cover sample")
        labels = set(data)
        if IGNORE_LABEL in labels:
            raise SystemExit(f"{case}: ignore label 255 present in emitted sample")
        if not labels <= KEPT_LABELS:
            raise SystemExit(f"{case}: labels outside 0..13: {sorted(labels)}")
        if len(labels) < 2:
            raise SystemExit(f"{case}: constant sample")
        if min(labels) != r["min"] or max(labels) != r["max"] or sorted(labels) != r["label_values"]:
            raise SystemExit(f"{case}: min/max/label_values mismatch")
        plane = shape[1] * shape[2]
        # all-background annotated slices (air above the head / below the
        # feet) are legal annotations; report them, do not drop them
        empty = [keep[k] for k in range(shape[0]) if data[k * plane:(k + 1) * plane].count(b"\x00") == plane]
        if len(empty) == shape[0]:
            raise SystemExit(f"{case}: every annotated slice is background")
        if empty:
            print(f"note {case}: {len(empty)}/{shape[0]} annotated slices are entirely background")
        all_labels |= labels
        counts.append(len(data))
        total += len(data)
    median = statistics.median(counts)
    if total > 1_000_000_000:
        raise SystemExit(f"primary bytes {total} exceed 1e9")
    if median < 1000 or total < 102_400:
        raise SystemExit("below floors")
    if len(all_labels) < 8:
        raise SystemExit(f"too few distinct body-region labels overall: {sorted(all_labels)}")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats["primary_sample_bytes"] != total or stats["primary_samples"] != len(rows):
        raise SystemExit("ingest stats do not match index")
    print(f"verified samples={len(rows)} total_bytes={total} median={median} labels={sorted(all_labels)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
    c.add_argument("--zip", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--zip", required=True)
        p.add_argument("--seginfo", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"check-zip": cmd_check_zip, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except DecodeError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
