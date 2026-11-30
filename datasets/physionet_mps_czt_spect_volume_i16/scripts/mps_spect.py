#!/usr/bin/env python3
"""PhysioNet myocardial-perfusion-spect 1.0.0: DICOM NM volumes -> raw int16 samples.

Pure standard library. Subcommands:

  check-downloads  validate the downloaded payload (sizes, sha256, DICOM headers)
  build            emit one raw little-endian int16 sample per distinct DICOM volume
  verify           independently re-derive every sample and the index
  selftest         exercise the DICOM parser on synthetic objects

The DICOM parser is deliberately strict: preamble + "DICM", explicit-VR little
endian file meta group (0002), transfer syntax must be implicit VR little endian
(1.2.840.10008.1.2), and the top-level data set is walked element by element
(undefined-length sequences are skipped item by item) until Pixel Data
(7FE0,0010), which must be the last element and exactly 70*70*50*2 bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_mps_czt_spect_volume_i16"
SERIES_ID = "mibi_czt_spect_volume_i16"
IMPLICIT_VR_LE = "1.2.840.10008.1.2"
NM_IMAGE_STORAGE = "1.2.840.10008.5.1.4.1.1.20"
ROWS, COLS, FRAMES = 70, 70, 50
VALUE_COUNT = ROWS * COLS * FRAMES
PIXEL_BYTES = VALUE_COUNT * 2
MIN_KEPT = 50  # pinned set is 103 files; fewer distinct volumes than this means something is wrong
UNDEFINED = 0xFFFFFFFF
LONG_VRS = {b"OB", b"OW", b"OF", b"OD", b"OL", b"OV", b"SQ", b"UT", b"UN", b"UC", b"UR"}

SMALL_RESOURCES = {
    # name: sha256 (SHA256SUMS.txt is not self-listed; its hash is pinned here)
    "SHA256SUMS.txt": "9b5512a4e42561a9edf32e80080658147c9a81d454e84d749853a6f771f0eea4",
    "LICENSE.txt": "bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017",
    "data_description.txt": "08fb03bf61f2ce0844386a429e9e0f671d9b342198acfbb5c24e494bee76056b",
}

TAG_TRANSFER_SYNTAX = (0x0002, 0x0010)
TAG_MEDIA_SOP_CLASS = (0x0002, 0x0002)
TAG_MEDIA_SOP_INSTANCE = (0x0002, 0x0003)
TAG_PIXEL_DATA = (0x7FE0, 0x0010)

TEXT_TAGS = {
    "image_type": (0x0008, 0x0008),
    "sop_class_uid": (0x0008, 0x0016),
    "sop_instance_uid": (0x0008, 0x0018),
    "modality": (0x0008, 0x0060),
    "manufacturer": (0x0008, 0x0070),
    "model_name": (0x0008, 0x1090),
    "study_instance_uid": (0x0020, 0x000D),
    "patient_id": (0x0010, 0x0020),
    "software_versions": (0x0018, 0x1020),
    "photometric": (0x0028, 0x0004),
    "number_of_frames": (0x0028, 0x0008),
    "pixel_spacing": (0x0028, 0x0030),
    "slice_thickness": (0x0018, 0x0050),
    "rescale_intercept": (0x0028, 0x1052),
    "rescale_slope": (0x0028, 0x1053),
    "rescale_type": (0x0028, 0x1054),
    "image_id": (0x0054, 0x0400),
}
US_TAGS = {
    "samples_per_pixel": (0x0028, 0x0002),
    "rows": (0x0028, 0x0010),
    "columns": (0x0028, 0x0011),
    "bits_allocated": (0x0028, 0x0100),
    "bits_stored": (0x0028, 0x0101),
    "high_bit": (0x0028, 0x0102),
    "pixel_representation": (0x0028, 0x0103),
    "number_of_slices": (0x0054, 0x0081),
}
# Smallest/Largest Image Pixel Value are US or SS depending on Pixel Representation.
XS_TAGS = {
    "smallest_pixel_value": (0x0028, 0x0106),
    "largest_pixel_value": (0x0028, 0x0107),
}


class DicomError(ValueError):
    pass


def _u16(d: bytes, pos: int) -> int:
    return struct.unpack_from("<H", d, pos)[0]


def _skip_sequence(d: bytes, pos: int, depth: int = 0) -> int:
    """pos = first byte of an undefined-length SQ value; return pos after (FFFE,E0DD)."""
    if depth > 32:
        raise DicomError("sequence nesting too deep")
    while True:
        if pos + 8 > len(d):
            raise DicomError("truncated sequence")
        g, e, ln = struct.unpack_from("<HHI", d, pos)
        pos += 8
        if (g, e) == (0xFFFE, 0xE0DD):
            if ln != 0:
                raise DicomError("bad sequence delimiter length")
            return pos
        if (g, e) != (0xFFFE, 0xE000):
            raise DicomError(f"expected item tag in sequence, got ({g:04X},{e:04X})")
        if ln == UNDEFINED:
            pos = _skip_item(d, pos, depth + 1)
        else:
            pos += ln
            if pos > len(d):
                raise DicomError("truncated item")


def _skip_item(d: bytes, pos: int, depth: int) -> int:
    """pos = first byte of an undefined-length item; return pos after (FFFE,E00D)."""
    while True:
        if pos + 8 > len(d):
            raise DicomError("truncated item")
        g, e, ln = struct.unpack_from("<HHI", d, pos)
        pos += 8
        if (g, e) == (0xFFFE, 0xE00D):
            if ln != 0:
                raise DicomError("bad item delimiter length")
            return pos
        if ln == UNDEFINED:
            pos = _skip_sequence(d, pos, depth + 1)
        else:
            pos += ln
            if pos > len(d):
                raise DicomError("truncated nested element")


def parse_dicom(d: bytes) -> dict:
    """Return {'meta': {tag: bytes}, 'elements': {tag: (offset, length)}}."""
    if len(d) < 132 or d[128:132] != b"DICM":
        raise DicomError("missing DICM magic at offset 128")
    pos = 132
    meta: dict[tuple[int, int], bytes] = {}
    while pos + 8 <= len(d) and _u16(d, pos) == 0x0002:
        g, e = struct.unpack_from("<HH", d, pos)
        vr = d[pos + 4 : pos + 6]
        if not (vr.isalpha() and vr.isupper()):
            raise DicomError(f"file meta element ({g:04X},{e:04X}) lacks explicit VR")
        if vr in LONG_VRS:
            ln = struct.unpack_from("<I", d, pos + 8)[0]
            vs = pos + 12
        else:
            ln = _u16(d, pos + 6)
            vs = pos + 8
        if ln == UNDEFINED or vs + ln > len(d):
            raise DicomError("bad file meta element length")
        meta[(g, e)] = d[vs : vs + ln]
        pos = vs + ln
    ts = meta.get(TAG_TRANSFER_SYNTAX, b"").rstrip(b"\x00 ").decode("ascii", "replace")
    if ts != IMPLICIT_VR_LE:
        raise DicomError(f"transfer syntax {ts!r} is not implicit VR little endian")
    elements: dict[tuple[int, int], tuple[int, int]] = {}
    last_tag = (0, 0)
    while pos < len(d):
        if pos + 8 > len(d):
            raise DicomError("truncated element header")
        g, e, ln = struct.unpack_from("<HHI", d, pos)
        vs = pos + 8
        tag = (g, e)
        if tag <= last_tag:
            raise DicomError(f"elements out of order at ({g:04X},{e:04X})")
        last_tag = tag
        if ln == UNDEFINED:
            if tag == TAG_PIXEL_DATA:
                raise DicomError("encapsulated pixel data is not allowed")
            end = _skip_sequence(d, vs)
            elements[tag] = (vs, UNDEFINED)
            pos = end
            continue
        if vs + ln > len(d):
            raise DicomError(f"element ({g:04X},{e:04X}) overruns file")
        elements[tag] = (vs, ln)
        pos = vs + ln
    return {"meta": meta, "elements": elements}


def _text(d: bytes, el: dict, tag) -> str | None:
    if tag not in el:
        return None
    vs, ln = el[tag]
    if ln == UNDEFINED:
        return None
    return d[vs : vs + ln].rstrip(b"\x00 ").decode("latin-1").strip()


def _us(d: bytes, el: dict, tag, signed: bool = False) -> int | None:
    if tag not in el:
        return None
    vs, ln = el[tag]
    if ln != 2:
        raise DicomError(f"tag {tag} expected 2-byte value, got {ln}")
    return struct.unpack_from("<h" if signed else "<H", d, vs)[0]


def decode_volume(d: bytes, file_name: str) -> tuple[dict, bytes]:
    """Validate one DICOM object and return (header summary, raw pixel bytes)."""
    parsed = parse_dicom(d)
    meta, el = parsed["meta"], parsed["elements"]
    h: dict[str, object] = {}
    for key, tag in TEXT_TAGS.items():
        h[key] = _text(d, el, tag)
    for key, tag in US_TAGS.items():
        h[key] = _us(d, el, tag)
    signed = h["pixel_representation"] == 1
    for key, tag in XS_TAGS.items():
        h[key] = _us(d, el, tag, signed=signed)

    def need(cond: bool, msg: str) -> None:
        if not cond:
            raise DicomError(f"{file_name}: {msg}")

    media_sop = meta.get(TAG_MEDIA_SOP_CLASS, b"").rstrip(b"\x00 ").decode("ascii", "replace")
    media_inst = meta.get(TAG_MEDIA_SOP_INSTANCE, b"").rstrip(b"\x00 ").decode("ascii", "replace")
    need(media_sop == NM_IMAGE_STORAGE, f"media SOP class {media_sop!r}")
    need(h["sop_class_uid"] == NM_IMAGE_STORAGE, f"SOP class {h['sop_class_uid']!r}")
    need(h["sop_instance_uid"] == media_inst, "SOP instance UID differs from file meta")
    need(file_name == f"{media_inst}.dcm", "file name does not match SOP instance UID")
    need(h["modality"] == "NM", f"modality {h['modality']!r}")
    need(h["manufacturer"] == "GE MEDICAL SYSTEMS", f"manufacturer {h['manufacturer']!r}")
    image_type = (h["image_type"] or "").upper()
    need("RECON TOMO" in image_type and "EMISSION" in image_type, f"image type {image_type!r}")
    need((h["software_versions"] or "").startswith("VNA-NORMATIZADOR"), f"software {h['software_versions']!r}")
    need(h["photometric"] == "MONOCHROME2", f"photometric {h['photometric']!r}")
    need(h["samples_per_pixel"] == 1, "samples per pixel")
    need(h["rows"] == ROWS and h["columns"] == COLS, f"rows/columns {h['rows']}x{h['columns']}")
    need(h["number_of_frames"] == str(FRAMES), f"number of frames {h['number_of_frames']!r}")
    need(h["number_of_slices"] in (None, FRAMES), f"number of slices {h['number_of_slices']}")
    need(h["bits_allocated"] == 16, f"bits allocated {h['bits_allocated']}")
    need(h["bits_stored"] == 16 and h["high_bit"] == 15, f"bits stored/high bit {h['bits_stored']}/{h['high_bit']}")
    need(h["pixel_representation"] == 1, f"pixel representation {h['pixel_representation']}")
    need(TAG_PIXEL_DATA in el, "no pixel data")
    vs, ln = el[TAG_PIXEL_DATA]
    need(ln == PIXEL_BYTES, f"pixel data length {ln} != {PIXEL_BYTES}")
    need(vs + ln == len(d), "pixel data is not the final element")
    need(max(el) == TAG_PIXEL_DATA, "elements after pixel data")
    return h, d[vs : vs + ln]


def volume_stats(raw: bytes) -> dict:
    vals = array("h")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    counts = Counter(vals)
    zeros = counts.get(0, 0)
    return {
        "min": min(vals),
        "max": max(vals),
        "distinct": len(counts),
        "zero_fraction": round(zeros / len(vals), 6),
        "mode_fraction": round(counts.most_common(1)[0][1] / len(vals), 6),
        "negative_count": sum(c for v, c in counts.items() if v < 0),
    }


def load_pins(path: Path) -> list[tuple[str, int, str]]:
    pins = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, sha = line.split("\t")
        pins.append((name, int(size), sha))
    if len(pins) != 103 or len({p[0] for p in pins}) != 103:
        raise SystemExit("pin table must list 103 distinct DICOM files")
    return sorted(pins)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_small(download_dir: Path, pins: list[tuple[str, int, str]]) -> None:
    for name, sha in SMALL_RESOURCES.items():
        p = download_dir / name
        if not p.is_file():
            raise SystemExit(f"missing {name}")
        got = sha256_file(p)
        if got != sha:
            raise SystemExit(f"{name}: sha256 {got} != pinned {sha}")
    listed = {}
    for line in (download_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, rel = line.split(None, 1)
            listed[rel.strip()] = sha
    for name, sha in SMALL_RESOURCES.items():
        if name != "SHA256SUMS.txt" and listed.get(name) != sha:
            raise SystemExit(f"{name}: not listed in SHA256SUMS.txt with pinned hash")
    dicom_listed = {rel[len("DICOM/") :]: sha for rel, sha in listed.items() if rel.startswith("DICOM/")}
    if dicom_listed != {n: s for n, _, s in pins}:
        raise SystemExit("pin table disagrees with upstream SHA256SUMS.txt DICOM/ entries")
    lic = (download_dir / "LICENSE.txt").read_text(encoding="utf-8", errors="replace")
    if "Open Database License" not in lic:
        raise SystemExit("LICENSE.txt does not contain the ODbL text")


def cmd_check_downloads(args: argparse.Namespace) -> None:
    download_dir = Path(args.download_dir)
    pins = load_pins(Path(args.pins))
    check_small(download_dir, pins)
    dicom_dir = download_dir / "DICOM"
    present = sorted(p.name for p in dicom_dir.iterdir() if p.is_file())
    expected = [p[0] for p in pins]
    if present != expected:
        extra = sorted(set(present) - set(expected))
        missing = sorted(set(expected) - set(present))
        raise SystemExit(f"DICOM directory mismatch: missing={missing[:5]} extra={extra[:5]}")
    for name, size, sha in pins:
        p = dicom_dir / name
        d = p.read_bytes()
        if len(d) != size:
            raise SystemExit(f"{name}: size {len(d)} != {size}")
        if hashlib.sha256(d).hexdigest() != sha:
            raise SystemExit(f"{name}: sha256 mismatch")
        decode_volume(d, name)
    print(f"check_downloads=ok dicom_files={len(pins)} small_resources={len(SMALL_RESOURCES)}")


def plan(download_dir: Path, pins) -> tuple[list[dict], list[dict], dict]:
    """Decode every pinned DICOM; return (kept records, dropped duplicates, header census)."""
    kept: list[dict] = []
    dropped: list[dict] = []
    seen: dict[str, str] = {}
    census: dict[str, Counter] = {k: Counter() for k in ("model_name", "software_versions", "image_id", "rescale_slope", "rescale_intercept", "smallest_pixel_value", "largest_pixel_value", "pixel_spacing", "slice_thickness")}
    patients: Counter = Counter()
    studies: Counter = Counter()
    for name, size, sha in pins:
        d = (download_dir / "DICOM" / name).read_bytes()
        if len(d) != size or hashlib.sha256(d).hexdigest() != sha:
            raise SystemExit(f"{name}: local file does not match pinned size/sha256")
        h, raw = decode_volume(d, name)
        for k in census:
            census[k][str(h[k])] += 1
        patients[h["patient_id"] or ""] += 1
        studies[h["study_instance_uid"] or ""] += 1
        pix_sha = hashlib.sha256(raw).hexdigest()
        st = volume_stats(raw)
        if st["distinct"] < 2:
            raise SystemExit(f"{name}: constant volume")
        if st["negative_count"]:
            raise SystemExit(f"{name}: negative stored values in a 0..32767-normalised volume")
        lo, hi = h["smallest_pixel_value"], h["largest_pixel_value"]
        if lo is not None and st["min"] < lo:
            raise SystemExit(f"{name}: min {st['min']} below SmallestImagePixelValue {lo}")
        if hi is not None and st["max"] > hi:
            raise SystemExit(f"{name}: max {st['max']} above LargestImagePixelValue {hi}")
        rec = {
            "file_name": name,
            "sop_instance_uid": h["sop_instance_uid"],
            "pixel_sha256": pix_sha,
            "image_id": h["image_id"],
            "rescale_slope": h["rescale_slope"],
            "rescale_intercept": h["rescale_intercept"],
            "smallest_pixel_value_tag": lo,
            "largest_pixel_value_tag": hi,
            "_patient": h["patient_id"],
            "_raw": raw,
            **st,
        }
        if pix_sha in seen:
            dropped.append({"file_name": name, "duplicate_of": seen[pix_sha], "pixel_sha256": pix_sha})
            continue
        seen[pix_sha] = name
        kept.append(rec)
    census_out = {k: dict(v) for k, v in census.items()}
    census_out["distinct_patient_ids"] = len(patients)
    census_out["distinct_study_instance_uids"] = len(studies)
    census_out["files_sharing_patient_id"] = sum(c for c in patients.values() if c > 1)
    census_out["files_sharing_study_uid"] = sum(c for c in studies.values() if c > 1)
    return kept, dropped, census_out


def repeat_pair_diffs(kept: list[dict]) -> list[dict]:
    """For kept volumes of the same pseudonymised patient, report the fraction of differing voxels."""
    by_patient: dict[str, list[dict]] = {}
    for r in kept:
        by_patient.setdefault(r["_patient"] or "", []).append(r)
    out = []
    for recs in by_patient.values():
        for i in range(len(recs)):
            for j in range(i + 1, len(recs)):
                a, b = array("h"), array("h")
                a.frombytes(recs[i]["_raw"])
                b.frombytes(recs[j]["_raw"])
                diff = sum(1 for x, y in zip(a, b) if x != y)
                out.append({"a": recs[i]["file_name"], "b": recs[j]["file_name"], "differing_voxel_fraction": round(diff / VALUE_COUNT, 6)})
    return out


def paths(data_root: Path) -> dict[str, Path]:
    return {
        "downloads": data_root / "downloads" / DATASET_ID,
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def index_row(rec: dict, rel_path: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel_path,
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": PIXEL_BYTES,
        "value_count": VALUE_COUNT,
        "shape": [FRAMES, ROWS, COLS],
        "axes": ["slice", "row", "column"],
        "source_file": f"DICOM/{rec['file_name']}",
        "pixel_sha256": rec["pixel_sha256"],
        "min": rec["min"],
        "max": rec["max"],
        "distinct_values": rec["distinct"],
        "zero_fraction": rec["zero_fraction"],
        "image_id": rec["image_id"],
        "rescale_slope": rec["rescale_slope"],
        "rescale_intercept": rec["rescale_intercept"],
    }


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    p = paths(data_root)
    pins = load_pins(Path(args.pins))
    check_small(p["downloads"], pins)
    kept, dropped, census = plan(p["downloads"], pins)
    if len(kept) < MIN_KEPT:
        raise SystemExit(f"only {len(kept)} distinct volumes; expected about 103")
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for rec in kept:
        out = p["samples"] / f"{rec['sop_instance_uid']}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(rec["_raw"])
        os.replace(tmp, out)
        rows.append(index_row(rec, str(out.relative_to(data_root))))
    tmp_index = p["index"].with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp_index, p["index"])
    pairs = repeat_pair_diffs(kept)
    zf = sorted(r["zero_fraction"] for r in kept)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_dicom_files": len(pins),
        "kept_samples": len(kept),
        "dropped_exact_pixel_duplicates": dropped,
        "total_size_bytes": len(kept) * PIXEL_BYTES,
        "total_values": len(kept) * VALUE_COUNT,
        "volumes_with_max_32767": sum(1 for r in kept if r["max"] == 32767),
        "global_min": min(r["min"] for r in kept),
        "global_max": max(r["max"] for r in kept),
        "zero_fraction_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]],
        "distinct_values_min": min(r["distinct"] for r in kept),
        "header_census": census,
        "same_patient_pairs": pairs,
    }
    tmp_stats = p["stats"].with_suffix(".json.part")
    tmp_stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp_stats, p["stats"])
    print(json.dumps({k: v for k, v in stats.items() if k not in ("same_patient_pairs",)}, indent=1, sort_keys=True))
    print(f"build=ok samples={len(kept)} dropped_duplicates={len(dropped)} same_patient_pairs={len(pairs)}")


def cmd_verify(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    p = paths(data_root)
    pins = load_pins(Path(args.pins))
    check_small(p["downloads"], pins)
    # Independent re-derivation: decode every pinned file, keep the first file
    # (sorted by name) of every distinct pixel array.
    expected: dict[str, tuple[str, bytes]] = {}
    seen: set[str] = set()
    for name, size, sha in pins:
        d = (p["downloads"] / "DICOM" / name).read_bytes()
        if hashlib.sha256(d).hexdigest() != sha:
            raise SystemExit(f"{name}: sha256 mismatch")
        h, raw = decode_volume(d, name)
        ps = hashlib.sha256(raw).hexdigest()
        if ps in seen:
            continue
        seen.add(ps)
        expected[f"samples/{DATASET_ID}/{SERIES_ID}/{h['sop_instance_uid']}.bin"] = (ps, raw)
    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(expected):
        raise SystemExit(f"index rows {len(rows)} != expected samples {len(expected)}")
    on_disk = sorted(str(x.relative_to(data_root)) for x in p["samples"].glob("*"))
    if on_disk != sorted(expected):
        raise SystemExit("sample directory content differs from expected sample set")
    all_hashes = set()
    for row in rows:
        rel = row["sample_path"]
        if rel not in expected:
            raise SystemExit(f"unexpected sample path {rel}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"), ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2), ("sample_size_bytes", PIXEL_BYTES), ("value_count", VALUE_COUNT)):
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index field {k}={row.get(k)!r} != {v!r}")
        blob = (data_root / rel).read_bytes()
        ps, raw = expected[rel]
        if blob != raw or hashlib.sha256(blob).hexdigest() != row["pixel_sha256"] or ps != row["pixel_sha256"]:
            raise SystemExit(f"{rel}: bytes differ from source Pixel Data")
        if blob in all_hashes:
            raise SystemExit(f"{rel}: duplicate sample")
        all_hashes.add(blob)
        st = volume_stats(blob)
        if st["distinct"] < 100:
            raise SystemExit(f"{rel}: degenerate volume ({st['distinct']} distinct values)")
        if st["zero_fraction"] > 0.9:
            raise SystemExit(f"{rel}: zero fraction {st['zero_fraction']} > 0.9")
        if st["negative_count"] or st["max"] > 32767:
            raise SystemExit(f"{rel}: values outside 0..32767")
        for k in ("min", "max"):
            if st[k] != row[k]:
                raise SystemExit(f"{rel}: index {k} {row[k]} != recomputed {st[k]}")
        if st["distinct"] != row["distinct_values"]:
            raise SystemExit(f"{rel}: distinct values mismatch")
    total = len(rows) * PIXEL_BYTES
    print(f"verify=ok samples={len(rows)} total_size_bytes={total} total_values={len(rows) * VALUE_COUNT}")


# ---------------------------------------------------------------- self-test

def _synthetic(ts: str = IMPLICIT_VR_LE, frames: str = "50", with_seq: bool = True, pix_len: int = PIXEL_BYTES, trailing: bytes = b"") -> tuple[bytes, bytes]:
    uid = "1.2.3.4"

    def ex(g, e, vr, val):
        if len(val) % 2:
            val += b"\x00" if vr == b"UI" else b" "
        if vr in LONG_VRS:
            return struct.pack("<HH", g, e) + vr + b"\x00\x00" + struct.pack("<I", len(val)) + val
        return struct.pack("<HH", g, e) + vr + struct.pack("<H", len(val)) + val

    def im(g, e, val, pad=b" "):
        if len(val) % 2:
            val += pad
        return struct.pack("<HHI", g, e, len(val)) + val

    meta_body = ex(2, 1, b"OB", b"\x00\x01") + ex(2, 2, b"UI", NM_IMAGE_STORAGE.encode()) + ex(2, 3, b"UI", uid.encode()) + ex(2, 0x10, b"UI", ts.encode())
    meta = ex(2, 0, b"UL", struct.pack("<I", len(meta_body))) + meta_body
    us = lambda g, e, v: struct.pack("<HHI", g, e, 2) + struct.pack("<H", v)
    body = im(8, 8, b"ORIGINAL\\PRIMARY\\RECON TOMO\\EMISSION") + im(8, 0x16, NM_IMAGE_STORAGE.encode(), b"\x00") + im(8, 0x18, uid.encode(), b"\x00")
    body += im(8, 0x60, b"NM") + im(8, 0x70, b"GE MEDICAL SYSTEMS")
    if with_seq:
        # undefined-length SQ with one undefined-length item containing a nested undefined SQ
        nested = struct.pack("<HHI", 0x0008, 0x0100, 4) + b"ABCD"
        inner_seq = struct.pack("<HHI", 0x0040, 0xA730, UNDEFINED) + struct.pack("<HHI", 0xFFFE, 0xE000, len(nested)) + nested + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0)
        item = struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + inner_seq + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
        body += struct.pack("<HHI", 0x0008, 0x1032, UNDEFINED) + item + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0)
    body += im(0x18, 0x1020, b"VNA-NORMATIZADOR/v0.1.0")
    body += us(0x28, 2, 1) + im(0x28, 4, b"MONOCHROME2") + im(0x28, 8, frames.encode()) + us(0x28, 0x10, 70) + us(0x28, 0x11, 70)
    body += us(0x28, 0x100, 16) + us(0x28, 0x101, 16) + us(0x28, 0x102, 15) + us(0x28, 0x103, 1) + us(0x28, 0x106, 0) + us(0x28, 0x107, 32767)
    vals = array("h", [(i * 37) % 32768 if i % 2 else 0 for i in range(pix_len // 2)])
    vals[1] = 32767
    if sys.byteorder != "little":
        vals.byteswap()
    pix = vals.tobytes()
    body += struct.pack("<HHI", 0x7FE0, 0x0010, len(pix)) + pix + trailing
    return b"\x00" * 128 + b"DICM" + meta + body, pix


def cmd_selftest(_args: argparse.Namespace) -> None:
    d, pix = _synthetic()
    h, raw = decode_volume(d, "1.2.3.4.dcm")
    assert raw == pix and h["rows"] == 70 and h["number_of_frames"] == "50" and h["largest_pixel_value"] == 32767
    st = volume_stats(raw)
    assert st["max"] == 32767 and st["min"] == 0 and st["negative_count"] == 0, st
    bad_cases = {
        "explicit ts": _synthetic(ts="1.2.840.10008.1.2.1")[0],
        "frames": _synthetic(frames="49")[0],
        "pix_len": _synthetic(pix_len=PIXEL_BYTES - 2)[0],
        "trailing": _synthetic(trailing=struct.pack("<HHI", 0xFFFC, 0xFFFC, 0))[0],
        "magic": b"\x00" * 128 + b"DICX" + d[132:],
        "truncated": d[:-10],
    }
    for label, blob in bad_cases.items():
        try:
            decode_volume(blob, "1.2.3.4.dcm")
        except (DicomError, struct.error):
            continue
        raise SystemExit(f"selftest: {label} was not rejected")
    d2, _ = _synthetic(with_seq=False)
    decode_volume(d2, "1.2.3.4.dcm")
    try:
        decode_volume(d, "wrong.dcm")
        raise SystemExit("selftest: file-name mismatch not rejected")
    except DicomError:
        pass
    print("selftest=ok")


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--download-dir", required=True)
    c.add_argument("--pins", default=str(here / "dicom_pins.tsv"))
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--data-root", required=True)
        s.add_argument("--pins", default=str(here / "dicom_pins.tsv"))
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
