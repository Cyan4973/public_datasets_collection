#!/usr/bin/env python3
"""Shared download validation and build for
idc_htan_hms_tcycif_rarecyte_channel_frames_u16.

Subcommands:
  check-tsv <frames.tsv>
  check-header <frames.tsv> <instance_uuid> <header_prefix> <http_headers>
  check-frame <frames.tsv> <frame_file>
  build <frames.tsv> <data_root>
"""
import array
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dicom_sm as D  # noqa: E402

DATASET_ID = "idc_htan_hms_tcycif_rarecyte_channel_frames_u16"
FRAME_BYTES = 1024 * 1024 * 2
COLUMNS = ["series_id", "patient_id", "crdc_series_uuid", "crdc_instance_uuid", "sop_instance_uid", "optical_path_id",
           "marker", "marker_slug", "object_size", "s3_etag", "pixel_offset", "number_of_frames", "matrix_cols",
           "matrix_rows", "tile_row", "tile_col", "frame_index", "byte_start", "byte_end"]
SERIES = {"tcycif_dna_hoechst_frame_u16": 64, "tcycif_antibody_marker_frame_u16": 96}
DNA_MARKERS = {"DNA"}
ANTIBODY_MARKERS = {"Pan-cytokeratin", "Aortic smooth muscle actin", "CD45", "CD68", "Antigen Ki67", "CD31"}
SLIDES = 16
# Degeneracy thresholds (shared with verify_frames.py, which re-implements them).
MIN_DISTINCT = 256
MAX_MODE_SHARE = 0.5


class RecipeError(Exception):
    pass


def load_tsv(path):
    with open(path, newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        header = next(reader)
        if header != COLUMNS:
            raise RecipeError("unexpected frames.tsv header")
        rows = [dict(zip(COLUMNS, r)) for r in reader if r]
    for r in rows:
        for k in ("object_size", "pixel_offset", "number_of_frames", "matrix_cols", "matrix_rows", "tile_row",
                  "tile_col", "frame_index", "byte_start", "byte_end"):
            r[k] = int(r[k])
    check_rows(rows)
    return rows


def frame_name(r):
    return "%s_%s_k%04d_r%02dc%02d.u16" % (r["patient_id"], r["marker_slug"], r["frame_index"], r["tile_row"], r["tile_col"])


def check_rows(rows):
    counts = Counter(r["series_id"] for r in rows)
    if dict(counts) != SERIES:
        raise RecipeError("series counts %r != %r" % (dict(counts), SERIES))
    slides = {r["patient_id"] for r in rows}
    if len(slides) != SLIDES:
        raise RecipeError("expected %d slides, got %d" % (SLIDES, len(slides)))
    names = set()
    inst = {}
    for r in rows:
        allowed = DNA_MARKERS if r["series_id"] == "tcycif_dna_hoechst_frame_u16" else ANTIBODY_MARKERS
        if r["marker"] not in allowed:
            raise RecipeError("marker %r not allowed in %s" % (r["marker"], r["series_id"]))
        tc = -(-r["matrix_cols"] // 1024)
        tr = -(-r["matrix_rows"] // 1024)
        if r["number_of_frames"] != tc * tr:
            raise RecipeError("frame count mismatch %s" % r["crdc_instance_uuid"])
        if r["frame_index"] != r["tile_row"] * tc + r["tile_col"]:
            raise RecipeError("frame index mismatch %s" % frame_name(r))
        # Only complete (unpadded) tiles are selected.
        if r["tile_row"] >= r["matrix_rows"] // 1024 or r["tile_col"] >= r["matrix_cols"] // 1024:
            raise RecipeError("padded edge tile selected: %s" % frame_name(r))
        if r["byte_start"] != r["pixel_offset"] + r["frame_index"] * FRAME_BYTES:
            raise RecipeError("byte_start mismatch %s" % frame_name(r))
        if r["byte_end"] != r["byte_start"] + FRAME_BYTES - 1 or r["byte_end"] >= r["object_size"]:
            raise RecipeError("byte range mismatch %s" % frame_name(r))
        if not re.fullmatch(r"[0-9a-f]{32}", r["s3_etag"]):
            raise RecipeError("bad etag %r" % r["s3_etag"])
        key = (r["series_id"], frame_name(r))
        if key in names:
            raise RecipeError("duplicate frame %r" % (key,))
        names.add(key)
        pin = (r["sop_instance_uid"], r["optical_path_id"], r["marker"], r["object_size"], r["s3_etag"],
               r["pixel_offset"], r["number_of_frames"], r["matrix_cols"], r["matrix_rows"], r["patient_id"])
        if inst.setdefault(r["crdc_instance_uuid"], pin) != pin:
            raise RecipeError("inconsistent pins for %s" % r["crdc_instance_uuid"])
    # All channels of a slide share one stored lattice.
    lattice = {}
    for r in rows:
        lat = (r["matrix_cols"], r["matrix_rows"], r["number_of_frames"])
        if lattice.setdefault(r["patient_id"], lat) != lat:
            raise RecipeError("slide %s channels do not share one lattice" % r["patient_id"])
    return True


def check_header(rows, uuid, hdr_path, http_path):
    mine = [r for r in rows if r["crdc_instance_uuid"] == uuid]
    if not mine:
        raise RecipeError("instance %s not in frames.tsv" % uuid)
    r = mine[0]
    http = Path(http_path).read_text(errors="replace")
    blocks = [b for b in re.split(r"\r?\n\r?\n", http) if b.strip()]
    last = blocks[-1] if blocks else ""
    if not re.match(r"HTTP/\S+ 206", last):
        raise RecipeError("header GET was not HTTP 206: %r" % last.splitlines()[:1])
    m = re.search(r"(?im)^content-range:\s*bytes 0-(\d+)/(\d+)", last)
    if not m or int(m.group(2)) != r["object_size"]:
        raise RecipeError("object size %r != pinned %d" % (m and m.group(2), r["object_size"]))
    m = re.search(r'(?im)^etag:\s*"([0-9a-f]+)"', last)
    if not m or m.group(1) != r["s3_etag"]:
        raise RecipeError("ETag %r != pinned %s" % (m and m.group(1), r["s3_etag"]))
    h = D.parse_header(Path(hdr_path).read_bytes())
    geo = D.check_sm_header(h, {
        "SOPInstanceUID": r["sop_instance_uid"],
        "PatientID": r["patient_id"],
        "SeriesDescription": "t-CyCIF",
        "TotalPixelMatrixColumns": r["matrix_cols"],
        "TotalPixelMatrixRows": r["matrix_rows"],
        "NumberOfFrames": r["number_of_frames"],
        "pixel_offset": r["pixel_offset"],
    })
    op = h["optical_paths"][0]
    if op.get("OpticalPathIdentifier") != r["optical_path_id"] or op.get("OpticalPathDescription") != r["marker"]:
        raise RecipeError("optical path %r/%r != pinned %s/%s" % (
            op.get("OpticalPathIdentifier"), op.get("OpticalPathDescription"), r["optical_path_id"], r["marker"]))
    if "Epifluorescence illumination" not in op.get("code_meanings", []):
        raise RecipeError("optical path is not epifluorescence")
    if h["pixel_offset"] + h["pixel_length"] > r["object_size"]:
        raise RecipeError("PixelData runs past object end")
    return geo


def frame_stats(data):
    if len(data) != FRAME_BYTES:
        raise RecipeError("frame has %d bytes, expected %d" % (len(data), FRAME_BYTES))
    a = array.array("H")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    c = Counter(a)
    n = len(a)
    mode_v, mode_n = c.most_common(1)[0]
    mean = sum(a) / n
    st = {"value_count": n, "min": min(a), "max": max(a), "mean": round(mean, 3), "distinct": len(c),
          "mode_value": mode_v, "mode_share": round(mode_n / n, 6), "saturated_share": round(c.get(65535, 0) / n, 6),
          "zero_share": round(c.get(0, 0) / n, 6)}
    if st["distinct"] < MIN_DISTINCT:
        raise RecipeError("degenerate frame: only %d distinct values" % st["distinct"])
    if st["mode_share"] >= MAX_MODE_SHARE:
        raise RecipeError("degenerate frame: value %d fills %.1f%%" % (mode_v, 100 * st["mode_share"]))
    return st


def check_frame(rows, frame_path):
    p = Path(frame_path)
    name = p.name[:-5] if p.name.endswith(".part") else p.name
    if not any(frame_name(r) == name for r in rows):
        raise RecipeError("frame %s not in frames.tsv" % name)
    return frame_stats(p.read_bytes())


def build(rows, data_root):
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID
    out_samples = root / "samples" / DATASET_ID
    out_index = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sums = {}
    for line in (dl / "frames.sha256").read_text().splitlines():
        digest, rel = line.split("  ", 1)
        sums[rel] = digest
    headers = {}
    index_rows = []
    per_series = Counter()
    per_series_bytes = Counter()
    for r in sorted(rows, key=lambda x: (x["series_id"], x["patient_id"], x["marker_slug"], x["frame_index"])):
        uuid = r["crdc_instance_uuid"]
        if uuid not in headers:
            headers[uuid] = check_header(rows, uuid, dl / "headers" / (uuid + ".hdr"), dl / "headers" / (uuid + ".http"))
        rel = "frames/%s/%s" % (r["series_id"], frame_name(r))
        data = (dl / rel).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if sums.get(rel) != digest:
            raise RecipeError("%s does not match the SHA-256 recorded at download" % rel)
        st = frame_stats(data)
        sdir = out_samples / r["series_id"]
        sdir.mkdir(parents=True, exist_ok=True)
        spath = sdir / frame_name(r).replace(".u16", ".bin")
        tmp = spath.with_suffix(".bin.tmp")
        tmp.write_bytes(data)  # stored frame is already raw little-endian uint16
        tmp.replace(spath)
        per_series[r["series_id"]] += 1
        per_series_bytes[r["series_id"]] += len(data)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": r["series_id"],
            "sample_path": str(spath.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": st["value_count"],
            "sample_shape": [1024, 1024],
            "sample_axes": ["row", "column"],
            "patient_id": r["patient_id"],
            "marker": r["marker"],
            "optical_path_id": int(r["optical_path_id"]),
            "crdc_instance_uuid": uuid,
            "sop_instance_uid": r["sop_instance_uid"],
            "frame_index": r["frame_index"],
            "tile_row": r["tile_row"],
            "tile_col": r["tile_col"],
            "source_byte_range": [r["byte_start"], r["byte_end"]],
            "sha256": digest,
            "min": st["min"], "max": st["max"], "mean": st["mean"], "distinct": st["distinct"],
            "mode_share": st["mode_share"], "saturated_share": st["saturated_share"],
        })
    expected = {s.name for s in out_samples.iterdir()} if out_samples.exists() else set()
    if expected != set(SERIES):
        raise RecipeError("unexpected series directories %r" % sorted(expected))
    for s in SERIES:
        names = {Path(x["sample_path"]).name for x in index_rows if x["series_id"] == s}
        extra = [p.name for p in (out_samples / s).iterdir() if p.name not in names]
        if extra:
            raise RecipeError("stale files in %s: %r" % (s, extra[:5]))
    out_index.mkdir(parents=True, exist_ok=True)
    tmp = out_index / "samples.jsonl.tmp"
    with open(tmp, "w") as f:
        for x in index_rows:
            f.write(json.dumps(x, sort_keys=True) + "\n")
    tmp.replace(out_index / "samples.jsonl")
    filtered.mkdir(parents=True, exist_ok=True)
    summary = {s: {"sample_count": per_series[s], "total_size_bytes": per_series_bytes[s]} for s in SERIES}
    (filtered / "build_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    for s, v in summary.items():
        print("series %s samples=%d bytes=%d" % (s, v["sample_count"], v["total_size_bytes"]))
    return summary


def main(argv):
    try:
        cmd = argv[0]
        rows = load_tsv(argv[1])
        if cmd == "check-tsv":
            print("frames.tsv ok: %d frames, %d instances" % (len(rows), len({r["crdc_instance_uuid"] for r in rows})))
        elif cmd == "check-header":
            geo = check_header(rows, argv[2], argv[3], argv[4])
            print("header ok %s frames=%d" % (argv[2], geo["frames"]))
        elif cmd == "check-frame":
            st = check_frame(rows, argv[2])
            print("frame ok %s min=%d max=%d distinct=%d" % (Path(argv[2]).name, st["min"], st["max"], st["distinct"]))
        elif cmd == "build":
            build(rows, argv[2])
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (RecipeError, D.DicomError) as e:
        print("FATAL: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
