#!/usr/bin/env python3
"""Emit one float64 LE contour-vertex-x sample per pinned MIM RTSTRUCT object.

Also reports (informational; nothing is deduplicated):

* Contour copies. Each contour is identified by the sha1 of its packed float64
  (x, y, z) ContourData, which is alignment-independent.
  - per within-study pair (planning CT vs. CBCT fractions; one study per
    patient): the share of the smaller sample's x values that lie in contours
    whose xyz hash also occurs in the other sample, plus the shared exact
    (x, y, z) vertex-set share;
  - dataset level: x values in contours whose xyz hash already occurred in an
    earlier-ordinal sample (the redundant value count), broken down by ROI
    name, and a translation-invariant variant hashing each contour's integer
    milli-mm x and y delta sequences;
  - per sample: exact_copy_value_share = share of its x values in contours
    whose xyz hash occurs in any other sample.
* ROI composition: x-value counts per ROIName (ReferencedROINumber mapped via
  StructureSetROISequence), per sample and in total.
* Plane orientation: per sample, the median and max |.| of the x and y
  components of the contour plane normals (oriented nz >= 0; axial = (0,0,1)),
  over all contours and over the oblique ones, so the tilt axis is explicit.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rtstruct_dicom as R  # noqa: E402

DATASET_ID = "tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64"
SERIES_ID = "mim_rtstruct_contour_x_f64"


def load_pins(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def vertex_keys(vals: list[float]) -> set[int]:
    """Pack exact 0.001 mm lattice vertices into one int per (x, y, z)."""
    out = set()
    for i in range(0, len(vals), 3):
        x, y, z = (round(v * 1000) + (1 << 21) for v in vals[i:i + 3])
        out.add((x << 44) | (y << 22) | z)
    return out


def contour_hash(values: list[float]) -> bytes:
    return hashlib.sha1(struct.pack(f"<{len(values)}d", *values)).digest()


def delta_hash(values: list[float]) -> bytes:
    """Translation-invariant contour key: integer milli-mm x and y deltas."""
    xi = [round(v * 1000) for v in values[0::3]]
    yi = [round(v * 1000) for v in values[1::3]]
    dx = [b - a for a, b in zip(xi, xi[1:])]
    dy = [b - a for a, b in zip(yi, yi[1:])]
    return hashlib.sha1(struct.pack(f"<{len(dx) + len(dy)}q", *dx, *dy) + struct.pack("<q", len(xi))).digest()


def median(xs: list) -> float:
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--zip-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    pins = load_pins(Path(args.pins))
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()

    by_study: dict[str, list[dict]] = collections.OrderedDict()
    for pin in pins:
        by_study.setdefault(pin["study_instance_uid"], []).append(pin)

    rows = {}
    pair_overlaps = []
    # per ordinal: list of (xyz hash, delta hash, x value count, roi name)
    contour_keys: dict[str, list[tuple[bytes, bytes, int, str]]] = {}
    for study, spins in by_study.items():
        keys = {}
        for pin in spins:
            ordinal, uid = pin["ordinal"], pin["series_instance_uid"]
            zpath = Path(args.zip_dir) / f"{ordinal}_{uid}.zip"
            data, lic = R.read_series_zip(zpath)
            R.check_license(lic, zpath.name)
            info, vals = R.validate_object(data, uid, int(pin["file_size"]), pin["software_versions"],
                                           pin["dicom_sha256"])
            xs = vals[0::3]
            if len(set(xs)) < 2:
                raise SystemExit(f"FATAL: {uid}: constant x")
            payload = struct.pack(f"<{len(xs)}d", *xs)
            # stored dtype is float64 = the parsed binary64, so min/max are exact
            stored = struct.unpack(f"<{len(xs)}d", payload)
            out = samples_dir / f"rtstruct_{ordinal}.bin"
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(payload)
            os.replace(tmp, out)
            keys[ordinal] = vertex_keys(vals)
            contour_keys[ordinal] = [(contour_hash(c["values"]), delta_hash(c["values"]), len(c["values"]) // 3,
                                      c["roi_name"]) for c in info["contours"]]
            roi_counts = collections.Counter()
            for c in info["contours"]:
                roi_counts[c["roi_name"]] += len(c["values"]) // 3
            normals = [c["normal"] for c in info["contours"]]
            obl = [c["normal"] for c in info["contours"] if len(set(c["values"][2::3])) > 1]
            rows[ordinal] = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(xs),
                "contour_count": len(info["contours"]),
                "roi_count": len(info["rois"]),
                "z_plane_count": len(set(vals[2::3])),
                "oblique_contour_count": sum(1 for c in info["contours"] if len(set(c["values"][2::3])) > 1),
                "max_contour_tilt_deg": round(max(c["tilt_deg"] for c in info["contours"]), 4),
                "plane_normal_median_x": round(median([n[0] for n in normals]), 5),
                "plane_normal_median_y": round(median([n[1] for n in normals]), 5),
                "plane_normal_max_abs_x": round(max(abs(n[0]) for n in normals), 5),
                "plane_normal_max_abs_y": round(max(abs(n[1]) for n in normals), 5),
                "oblique_plane_normal_median_x": round(median([n[0] for n in obl]), 5) if obl else None,
                "oblique_plane_normal_median_y": round(median([n[1] for n in obl]), 5) if obl else None,
                "roi_names": sorted(roi_counts),
                "roi_x_value_counts": dict(sorted(roi_counts.items())),
                "distinct_value_count": len(set(stored)),
                "min_value": min(stored),
                "max_value": max(stored),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_series_instance_uid": uid,
                "source_study_instance_uid": study,
                "source_series_description": pin["series_description"],
                "source_software_version": info["software"],
                "source_dicom_sha256": hashlib.sha256(data).hexdigest(),
                "transfer_syntax": info["transfer_syntax"],
                "sample_axes": ["contour_vertex"],
                "sample_shape": [len(xs)],
            }
            print(f"built ordinal={ordinal} software={info['software']} desc={pin['series_description']} "
                  f"contours={len(info['contours'])} x_values={len(xs)}", flush=True)
        for a, b in combinations(sorted(keys), 2):
            inter = len(keys[a] & keys[b])
            share = inter / min(len(keys[a]), len(keys[b]))
            small, other = (a, b) if rows[a]["value_count"] <= rows[b]["value_count"] else (b, a)
            other_h = {h for h, _d, _n, _r in contour_keys[other]}
            copied = sum(n for h, _d, n, _r in contour_keys[small] if h in other_h)
            pair_overlaps.append({"a": a, "b": b, "shared_vertex_share": round(share, 6),
                                  "smaller": small,
                                  "smaller_exact_copy_x_values": copied,
                                  "smaller_exact_copy_value_share": round(copied / rows[small]["value_count"], 6)})

    # dataset-level contour copy accounting (ordinal order)
    owners: dict[bytes, set] = collections.defaultdict(set)
    for o, ck in contour_keys.items():
        for h, _d, _n, _r in ck:
            owners[h].add(o)
    seen_h: set = set()
    seen_d: set = set()
    redundant = redundant_delta = 0
    redundant_by_roi = collections.Counter()
    for o in sorted(contour_keys):
        ck = contour_keys[o]
        for h, d, n, r in ck:
            if h in seen_h:
                redundant += n
                redundant_by_roi[r] += n
            if d in seen_d:
                redundant_delta += n
        seen_h.update(h for h, _d, _n, _r in ck)
        seen_d.update(d for _h, d, _n, _r in ck)
        copied = sum(n for h, _d, n, _r in ck if len(owners[h]) > 1)
        rows[o]["exact_copy_x_values"] = copied
        rows[o]["exact_copy_value_share"] = round(copied / rows[o]["value_count"], 6)

    ordered = [rows[k] for k in sorted(rows)]
    if [r["sample_path"].rsplit("_", 1)[1][:3] for r in ordered] != [p["ordinal"] for p in pins]:
        raise SystemExit("FATAL: index order does not follow pins")
    tmp = index_path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in ordered:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)

    counts = [r["value_count"] for r in ordered]
    total_values = sum(counts)
    shares = [p["shared_vertex_share"] for p in pair_overlaps]
    cshares = [p["smaller_exact_copy_value_share"] for p in pair_overlaps]
    roi_totals = collections.Counter()
    for r in ordered:
        roi_totals.update(r["roi_x_value_counts"])
        if sum(r["roi_x_value_counts"].values()) != r["value_count"]:
            raise SystemExit(f"FATAL: {r['sample_path']}: ROI counts do not sum to value_count")
    by_version = collections.Counter(r["source_software_version"] for r in ordered)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(ordered),
        "total_values": total_values,
        "total_size_bytes": total_values * 8,
        "total_contours": sum(r["contour_count"] for r in ordered),
        "min_sample_values": min(counts),
        "median_sample_values": median(counts),
        "max_sample_values": max(counts),
        "samples_by_software_version": dict(sorted(by_version.items())),
        "values_by_software_version": {v: sum(r["value_count"] for r in ordered if r["source_software_version"] == v)
                                       for v in sorted(by_version)},
        "samples_with_oblique_contours": sum(1 for r in ordered if r["oblique_contour_count"]),
        "oblique_contours": sum(r["oblique_contour_count"] for r in ordered),
        "max_contour_tilt_deg": max(r["max_contour_tilt_deg"] for r in ordered),
        "studies": len(by_study),
        "within_study_pairs": len(pair_overlaps),
        "within_study_shared_vertex_share_mean": round(sum(shares) / len(shares), 6) if shares else None,
        "within_study_shared_vertex_share_median": median(shares) if shares else None,
        "within_study_shared_vertex_share_max": max(shares) if shares else None,
        "within_study_pairs_over_50pct_shared": sum(1 for s in shares if s > 0.5),
        "within_study_exact_copy_value_share_mean": round(sum(cshares) / len(cshares), 6) if cshares else None,
        "within_study_exact_copy_value_share_median": median(cshares) if cshares else None,
        "within_study_exact_copy_value_share_max": max(cshares) if cshares else None,
        "within_study_pairs_over_50pct_exact_copy": sum(1 for s in cshares if s > 0.5),
        "exact_contour_redundant_x_values": redundant,
        "exact_contour_redundant_share": round(redundant / total_values, 6),
        "exact_contour_redundant_x_values_by_roi": dict(redundant_by_roi.most_common()),
        "translation_invariant_redundant_x_values": redundant_delta,
        "translation_invariant_redundant_share": round(redundant_delta / total_values, 6),
        "samples_exact_copy_share_over_50pct": {r["sample_path"].rsplit("_", 1)[1][:3]: r["exact_copy_value_share"]
                                                for r in ordered if r["exact_copy_value_share"] > 0.5},
        "x_values_by_roi_name": dict(roi_totals.most_common()),
        "x_value_share_by_roi_name": {k: round(v / total_values, 6) for k, v in roi_totals.most_common()},
        "samples_by_roi_name": dict(collections.Counter(n for r in ordered for n in r["roi_names"]).most_common()),
        "within_study_pair_overlaps": pair_overlaps,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = {k: v for k, v in stats.items() if k != "within_study_pair_overlaps"}
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
