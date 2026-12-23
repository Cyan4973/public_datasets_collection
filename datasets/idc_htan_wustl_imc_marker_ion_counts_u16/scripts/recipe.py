#!/usr/bin/env python3
"""Download validation and build for idc_htan_wustl_imc_marker_ion_counts_u16.

Subcommands:
  check-tsv <instances.tsv>
  check-object <instances.tsv> <file>      (file name <crdc_instance_uuid>.dcm[.part])
  build <instances.tsv> <data_root>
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
import dicom_imc as D  # noqa: E402

DATASET_ID = "idc_htan_wustl_imc_marker_ion_counts_u16"
SERIES_ID = "imc_histone_h3_ion_counts_u16"
COLUMNS = ["roi", "patient_id", "panel_channels", "crdc_series_uuid", "crdc_instance_uuid", "series_instance_uid",
           "sop_instance_uid", "optical_path_id", "marker", "rows", "cols", "object_size", "s3_etag", "pixel_offset"]
INT_COLS = ("roi", "panel_channels", "rows", "cols", "object_size", "pixel_offset")
EXPECTED_ROIS = 78
EXPECTED_PANELS = {27: 37, 28: 41}
MARKER = "Histone H3"
OPTICAL_PATH_ID = "45"
# Degeneracy thresholds (verify_samples.py re-implements them independently).
MIN_DISTINCT = 16
MAX_MODE_SHARE = 0.8


class RecipeError(Exception):
    pass


def load_tsv(path):
    with open(path, newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        if next(reader) != COLUMNS:
            raise RecipeError("unexpected instances.tsv header")
        rows = [dict(zip(COLUMNS, r)) for r in reader if r]
    for r in rows:
        for k in INT_COLS:
            r[k] = int(r[k])
    if [r["roi"] for r in rows] != list(range(EXPECTED_ROIS)):
        raise RecipeError("expected ROIs 0..%d in order" % (EXPECTED_ROIS - 1))
    if dict(Counter(r["panel_channels"] for r in rows)) != EXPECTED_PANELS:
        raise RecipeError("panel counts %r != %r" % (dict(Counter(r["panel_channels"] for r in rows)), EXPECTED_PANELS))
    for key in ("crdc_series_uuid", "crdc_instance_uuid", "series_instance_uid", "sop_instance_uid"):
        if len({r[key] for r in rows}) != len(rows):
            raise RecipeError("duplicate %s" % key)
    for r in rows:
        if r["marker"] != MARKER or r["optical_path_id"] != OPTICAL_PATH_ID:
            raise RecipeError("ROI %d is %r/%r, not %s/%s" % (r["roi"], r["marker"], r["optical_path_id"], MARKER,
                                                              OPTICAL_PATH_ID))
        if not re.fullmatch(r"[0-9a-f]{32}", r["s3_etag"]):
            raise RecipeError("bad etag %r" % r["s3_etag"])
        if r["pixel_offset"] + 2 * r["rows"] * r["cols"] > r["object_size"]:
            raise RecipeError("ROI %d PixelData exceeds object size" % r["roi"])
    return rows


def sample_name(r):
    return "roi%02d_%s.bin" % (r["roi"], r["crdc_instance_uuid"])


def pixel_stats(pix):
    a = array.array("H")
    a.frombytes(pix)
    if sys.byteorder != "little":
        a.byteswap()
    c = Counter(a)
    n = len(a)
    mode_n = max(c.values())
    mode_v = min(k for k, v in c.items() if v == mode_n)  # ties -> smallest value
    gt255 = sum(v for k, v in c.items() if k > 255)
    st = {"value_count": n, "min": min(c), "max": max(c), "mean": round(sum(a) / n, 4), "distinct": len(c),
          "zero_share": round(c.get(0, 0) / n, 6), "mode_value": mode_v, "mode_share": round(mode_n / n, 6),
          "count_gt_255": gt255, "share_gt_255": round(gt255 / n, 6), "saturated_count": c.get(65535, 0)}
    if st["distinct"] < MIN_DISTINCT:
        raise RecipeError("degenerate image: only %d distinct values" % st["distinct"])
    if st["mode_share"] >= MAX_MODE_SHARE:
        raise RecipeError("degenerate image: value %d fills %.1f%%" % (mode_v, 100 * st["mode_share"]))
    return st


def check_object(rows, path):
    """Validate one whole downloaded object; return (row, pixel bytes, stats)."""
    p = Path(path)
    name = p.name[:-5] if p.name.endswith(".part") else p.name
    mine = [r for r in rows if r["crdc_instance_uuid"] + ".dcm" == name]
    if len(mine) != 1:
        raise RecipeError("%s is not a pinned instance" % name)
    r = mine[0]
    buf = p.read_bytes()
    if len(buf) != r["object_size"]:
        raise RecipeError("%s has %d bytes, pinned %d" % (name, len(buf), r["object_size"]))
    md5 = hashlib.md5(buf).hexdigest()
    if md5 != r["s3_etag"]:
        raise RecipeError("%s MD5 %s != pinned S3 ETag %s" % (name, md5, r["s3_etag"]))
    h = D.parse(buf, full=True)
    geo = D.check_imc_instance(h, size=len(buf), expect={
        "SOPInstanceUID": r["sop_instance_uid"],
        "SeriesInstanceUID": r["series_instance_uid"],
        "PatientID": r["patient_id"],
        "Rows": r["rows"],
        "Columns": r["cols"],
        "pixel_offset": r["pixel_offset"],
    })
    if geo["optical_path_id"] != OPTICAL_PATH_ID or geo["optical_path_desc"] != MARKER:
        raise RecipeError("%s optical path %r/%r" % (name, geo["optical_path_id"], geo["optical_path_desc"]))
    off = h["pixel_offset"]
    pix = buf[off:off + h["pixel_length"]]
    return r, pix, pixel_stats(pix)


def build(rows, data_root):
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID / "instances"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    out_index = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sdir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    for r in rows:
        _, pix, st = check_object(rows, dl / (r["crdc_instance_uuid"] + ".dcm"))
        spath = sdir / sample_name(r)
        tmp = spath.with_name(spath.name + ".tmp")
        tmp.write_bytes(pix)  # native PixelData is already raw little-endian uint16
        tmp.replace(spath)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(spath.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(pix),
            "value_count": st["value_count"],
            "sample_shape": [r["rows"], r["cols"]],
            "sample_axes": ["row", "column"],
            "roi": r["roi"],
            "panel_channels": r["panel_channels"],
            "marker": MARKER,
            "optical_path_id": int(OPTICAL_PATH_ID),
            "crdc_series_uuid": r["crdc_series_uuid"],
            "crdc_instance_uuid": r["crdc_instance_uuid"],
            "sop_instance_uid": r["sop_instance_uid"],
            "source_byte_range": [r["pixel_offset"], r["pixel_offset"] + len(pix) - 1],
            "sha256": hashlib.sha256(pix).hexdigest(),
            **{k: st[k] for k in ("min", "max", "mean", "distinct", "zero_share", "mode_value", "mode_share",
                                  "count_gt_255", "share_gt_255", "saturated_count")},
        })
    names = {Path(x["sample_path"]).name for x in index_rows}
    extra = [p.name for p in sdir.iterdir() if p.name not in names]
    if extra:
        raise RecipeError("stale files in %s: %r" % (sdir, extra[:5]))
    others = [p.name for p in sdir.parent.iterdir() if p.name != SERIES_ID]
    if others:
        raise RecipeError("unexpected series directories %r" % others)
    out_index.mkdir(parents=True, exist_ok=True)
    tmp = out_index / "samples.jsonl.tmp"
    with open(tmp, "w") as f:
        for x in index_rows:
            f.write(json.dumps(x, sort_keys=True) + "\n")
    tmp.replace(out_index / "samples.jsonl")
    n = sum(x["value_count"] for x in index_rows)
    summary = {
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(x["sample_size_bytes"] for x in index_rows),
        "value_count": n,
        "median_value_count": sorted(x["value_count"] for x in index_rows)[len(index_rows) // 2],
        "zero_share": round(sum(x["zero_share"] * x["value_count"] for x in index_rows) / n, 6),
        "share_gt_255": round(sum(x["count_gt_255"] for x in index_rows) / n, 6),
        "count_gt_255": sum(x["count_gt_255"] for x in index_rows),
        "saturated_count": sum(x["saturated_count"] for x in index_rows),
        "samples_with_saturation": sum(1 for x in index_rows if x["saturated_count"]),
        "max_value": max(x["max"] for x in index_rows),
        "per_sample_max_min": min(x["max"] for x in index_rows),
        "samples_with_max_le_255": sum(1 for x in index_rows if x["max"] <= 255),
        "max_zero_share": max(x["zero_share"] for x in index_rows),
        "max_mode_share": max(x["mode_share"] for x in index_rows),
    }
    filtered.mkdir(parents=True, exist_ok=True)
    (filtered / "build_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return summary


def main(argv):
    try:
        cmd = argv[0]
        rows = load_tsv(argv[1])
        if cmd == "check-tsv":
            print("instances.tsv ok: %d ROIs" % len(rows))
        elif cmd == "check-object":
            r, _, st = check_object(rows, argv[2])
            print("object ok roi=%d %dx%d max=%d distinct=%d zero=%.3f gt255=%d sat=%d" % (
                r["roi"], r["rows"], r["cols"], st["max"], st["distinct"], st["zero_share"], st["count_gt_255"],
                st["saturated_count"]))
        elif cmd == "build":
            build(rows, argv[2])
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (RecipeError, D.DicomError, OSError) as e:
        print("FATAL: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
