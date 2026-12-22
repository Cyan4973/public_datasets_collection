#!/usr/bin/env python3
"""CXIDB ID 217 CSPAD raw frames: listing/licence checks, download validation, build.

Subcommands
  list-pure-water LISTING.html      print published R061..R092 *.h5 names (sorted)
  check-license PAGE.html           CC0 statement + JSON-LD cc0 licence on id-217.html
  check-readme README.TXT           README run-group statement (R061-R092 pure water)
  check-listing LISTING.html        every pinned file still listed
  pins                              print pinned file names
  validate FILE NAME                full semantic check of one downloaded file
  build DATA_ROOT                   emit one sample per shot + index + summary

No network I/O happens here; download.sh fetches with curl.
"""
from __future__ import annotations

import collections
import hashlib
import json
import mmap
import os
import re
import shutil
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cspad_h5 import CSPAD_SHAPE, PIXELS, SHOT_BYTES, H5Error, parse_layout  # noqa: E402

DATASET_ID = "cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
SERIES_ID = "cspad_raw_adc_i16"
HERE = os.path.dirname(os.path.abspath(__file__))
PINS = os.path.join(HERE, "pins.tsv")
ADC_MAX = 16383          # 14-bit ADC
MIN_DISTINCT = 256
MAX_MODE_SHARE = 0.5
MEAN_RANGE = (300.0, 8000.0)
NEARDUP_STRIDE = 97      # pixel subsample for the across-shot deviation report
MISS_THRESHOLD = 0.02    # dark-referenced census: share of pixels > dark+50 ADU below this = X-ray miss
NAME_RE = re.compile(r"R0(\d\d)Stage([1-7])\.h5")


class Invalid(Exception):
    pass


def load_pins():
    pins = []
    with open(PINS) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            pins.append({"file": f[0], "run": f[1], "stage": int(f[2]),
                         "content_length": int(f[3]), "shots": int(f[4]),
                         "last_modified": f[5], "etag": f[6], "reason": f[7]})
    names = [p["file"] for p in pins]
    if len(set(names)) != len(names):
        raise Invalid("duplicate pins")
    for p in pins:
        m = NAME_RE.fullmatch(p["file"])
        if not m or not 61 <= int(m.group(1)) <= 92 or int(m.group(2)) != p["stage"]:
            raise Invalid(f"pin {p['file']} is not a pure-water R061-R092 file")
    return pins


def list_pure_water(html: str):
    names = set(re.findall(r"X-ray_diffraction_data/(R0\d\dStage[1-7]\.h5)", html))
    return sorted(n for n in names if 61 <= int(n[1:4]) <= 92)


def check_license(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    need = ["CC0 Public Domain Dedication Waiver", "creativecommons.org/about/cc0", "217"]
    miss = [s for s in need if s not in t]
    if miss:
        raise Invalid(f"licence page lacks {miss}")
    print("licence ok: CC0 statement and JSON-LD cc0 present")


def check_readme(path):
    t = " ".join(open(path, encoding="utf-8", errors="replace").read().split())
    need = ["from to R061 to R092 are for pure water drops",
            "raw (uncorrected) output of the CSPAD 2D X-ray detector",
            "Shift3 files apply to runs from R061 to R092"]
    miss = [s for s in need if s not in t]
    if miss:
        raise Invalid(f"README.TXT lacks {miss}")
    print("README ok: pure-water run group and raw CSPAD statement present")


def check_listing(path):
    listed = set(list_pure_water(open(path, encoding="utf-8", errors="replace").read()))
    missing = [p["file"] for p in load_pins() if p["file"] not in listed]
    if missing:
        raise Invalid(f"pinned files no longer listed: {missing}")
    print(f"listing ok: {len(listed)} pure-water files published, all pins listed")


def open_det(path, pixel_shape=CSPAD_SHAPE):
    """Return (layout, array('h') of DetAllType in native order, mmap, fh)."""
    fh = open(path, "rb")
    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    lay = parse_layout(mm, pixel_shape=pixel_shape)
    a = array("h")
    a.frombytes(mm[lay.det.address:lay.det.address + lay.det.nbytes])
    if sys.byteorder != "little":
        a.byteswap()
    return lay, a, mm, fh


def validate(path, name):
    pin = {p["file"]: p for p in load_pins()}[name]
    size = os.path.getsize(path)
    if size != pin["content_length"]:
        raise Invalid(f"{name}: size {size} != pinned {pin['content_length']}")
    try:
        lay, a, mm, fh = open_det(path)
    except H5Error as e:
        raise Invalid(f"{name}: HDF5 structure: {e}")
    try:
        if lay.shots != pin["shots"]:
            raise Invalid(f"{name}: {lay.shots} shots in dataspace != pinned {pin['shots']}")
        lo, hi = min(a), max(a)
        if lo < 0 or hi > ADC_MAX:
            raise Invalid(f"{name}: values outside 0..{ADC_MAX} (min {lo}, max {hi})")
    finally:
        mm.close()
        fh.close()
    print(f"valid {name}: N={lay.shots} det@{lay.det.address:#x} min={lo} max={hi}")


def shot_of(a, n, k):
    """Shot k of a C-order (..., N) array: the shot axis is the fastest, stride N."""
    return a[k::n]


def aux_values(mm, lay):
    """Event number (integer-typed aux dataset) and pulse energy (float-typed)."""
    ev = en = None
    names = {}
    for name, d in lay.aux.items():
        vals = struct.unpack_from(f"<{lay.shots}{d.kind}", mm, d.address)
        if d.dclass == 0:
            ev, names["event_number"] = vals, name
        else:
            en, names["pulse_energy"] = vals, name
    return ev, en, names


def shot_stats(s):
    cnt = collections.Counter(s)
    mode, mode_n = cnt.most_common(1)[0]
    return {"min": min(s), "max": max(s), "mean": sum(s) / len(s), "distinct": len(cnt),
            "mode": mode, "mode_share": mode_n / len(s),
            "n_zero": cnt.get(0, 0), "n_adc_max": cnt.get(ADC_MAX, 0)}


def check_shot(tag, st):
    if st["min"] < 0 or st["max"] > ADC_MAX:
        raise Invalid(f"{tag}: value outside 0..{ADC_MAX}")
    if st["distinct"] < MIN_DISTINCT:
        raise Invalid(f"{tag}: only {st['distinct']} distinct values")
    if st["mode_share"] > MAX_MODE_SHARE:
        raise Invalid(f"{tag}: modal value {st['mode']} covers {st['mode_share']:.3f}")
    if not MEAN_RANGE[0] <= st["mean"] <= MEAN_RANGE[1]:
        raise Invalid(f"{tag}: mean {st['mean']:.1f} outside {MEAN_RANGE}")


def build(data_root):
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    out_rel = os.path.join("samples", DATASET_ID, SERIES_ID)
    out_dir = os.path.join(data_root, out_rel)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(flt_dir, exist_ok=True)
    rows, hashes, sub = [], {}, []
    for pin in load_pins():
        name = pin["file"]
        path = os.path.join(dl, name)
        if os.path.getsize(path) != pin["content_length"]:
            raise Invalid(f"{name}: size mismatch with pin")
        lay, a, mm, fh = open_det(path)
        try:
            n = lay.shots
            if n != pin["shots"]:
                raise Invalid(f"{name}: shots {n} != pin {pin['shots']}")
            ev, en, aux_names = aux_values(mm, lay)
        finally:
            mm.close()
            fh.close()
        stem = name[:-3]
        for k in range(n):
            s = shot_of(a, n, k)
            if len(s) != PIXELS:
                raise Invalid(f"{name} shot {k}: {len(s)} values")
            st = shot_stats(s)
            check_shot(f"{name} shot {k}", st)
            sub.append(s[::NEARDUP_STRIDE])
            if sys.byteorder != "little":
                s.byteswap()
            raw = s.tobytes()
            assert len(raw) == SHOT_BYTES
            digest = hashlib.sha256(raw).hexdigest()
            if digest in hashes:
                raise Invalid(f"{name} shot {k} duplicates {hashes[digest]}")
            hashes[digest] = f"{name}#{k}"
            rel = os.path.join(out_rel, f"{stem}_shot{k:03d}.bin")
            with open(os.path.join(data_root, rel), "wb") as fo:
                fo.write(raw)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": PIXELS,
                "sample_shape": [32, 185, 388],
                "source_file": name, "run": pin["run"], "stage": pin["stage"],
                "shot_index": k, "shots_in_file": n, "det_data_offset": lay.det.address,
                "event_number": None if ev is None else int(ev[k]),
                "pulse_energy_mJ": None if en is None else round(float(en[k]), 6),
                "aux_dataset_names": aux_names,
                "min": st["min"], "max": st["max"], "mean": round(st["mean"], 4),
                "distinct_values": st["distinct"], "n_zero": st["n_zero"],
                "n_adc_max_16383": st["n_adc_max"], "sha256": digest,
            })
        del a
        print(f"built {name}: {n} shots")
    nd_rep = neardup(sub, rows)
    census = dark_census(sub, rows)
    for r, c in zip(rows, census["per_shot"]):
        r["share_gt50_above_dark"] = round(c["share_gt50_above_dark"], 6)
        r["no_visible_scattering"] = c["no_visible_scattering"]
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fo:
        for r in rows:
            fo.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"dataset_id": DATASET_ID, "files": len(load_pins()), "samples": len(rows),
               "total_bytes": sum(r["sample_size_bytes"] for r in rows),
               "near_duplicate_report": nd_rep, "dark_referenced_census": census}
    with open(os.path.join(flt_dir, "build_summary.json"), "w") as fo:
        json.dump(summary, fo, indent=1, sort_keys=True)
    nd = summary["near_duplicate_report"]
    print(f"samples={len(rows)} bytes={summary['total_bytes']}")
    print("near-duplicate report (pixel subsample 1/%d): share |x - across-shot median| > 20/50/200 ADU:"
          " median %.4f / %.4f / %.4f, max %.4f / %.4f / %.4f" % (
              NEARDUP_STRIDE, nd["median_share_gt20"], nd["median_share_gt50"], nd["median_share_gt200"],
              nd["max_share_gt20"], nd["max_share_gt50"], nd["max_share_gt200"]))
    print("dark-referenced census (pixel subsample 1/%d, dark_ref = per-pixel 10th percentile over all shots):"
          % NEARDUP_STRIDE)
    print("  X-ray misses (share_gt50_above_dark < %.2f): %d of %d; per stage %s" % (
        MISS_THRESHOLD, census["miss_count"], len(rows), json.dumps(census["miss_count_by_stage"])))
    print("  shots with share_gt50_above_dark < 0.05: %d, < 0.10: %d" % (
        census["count_share_gt50_above_dark_lt_0.05"], census["count_share_gt50_above_dark_lt_0.10"]))
    print("  share_gt50_above_dark quantiles: %s" % json.dumps(census["share_gt50_above_dark_quantiles"]))
    print("  pulse energy mean (mJ): misses %s, hits %s" % (
        census["pulse_energy_mean_misses_mJ"], census["pulse_energy_mean_hits_mJ"]))
    print("  miss-vs-miss frames from different runs: %s" % json.dumps(census["miss_pairs_cross_run"]))


def neardup(sub, rows):
    """Per shot, share of (subsampled) pixels deviating from the across-shot median."""
    npx = len(sub[0])
    med = []
    for i in range(npx):
        col = sorted(s[i] for s in sub)
        med.append(col[len(col) // 2])
    per = []
    for s, r in zip(sub, rows):
        d = [abs(x - m) for x, m in zip(s, med)]
        per.append({"sample": os.path.basename(r["sample_path"]), "stage": r["stage"],
                    "share_gt20": sum(v > 20 for v in d) / npx,
                    "share_gt50": sum(v > 50 for v in d) / npx,
                    "share_gt200": sum(v > 200 for v in d) / npx,
                    "median_abs_dev": sorted(d)[npx // 2]})

    def med_of(key):
        v = sorted(p[key] for p in per)
        return v[len(v) // 2]
    rep = {"pixel_stride": NEARDUP_STRIDE, "pixels_used": npx, "per_shot": per}
    for t in ("20", "50", "200"):
        rep[f"median_share_gt{t}"] = med_of(f"share_gt{t}")
        rep[f"max_share_gt{t}"] = max(p[f"share_gt{t}"] for p in per)
    by_stage = collections.defaultdict(list)
    for p in per:
        by_stage[p["stage"]].append(p["share_gt50"])
    rep["mean_share_gt50_by_stage"] = {str(k): sum(v) / len(v) for k, v in sorted(by_stage.items())}
    return rep


def _q(v, f):
    v = sorted(v)
    return v[min(len(v) - 1, int(f * len(v)))]


def dark_census(sub, rows):
    """Dark-referenced per-shot census on the pixel subsample.

    dark_ref[p] is the per-pixel 10th percentile across all shots (sorted column,
    index len//10). A shot is an X-ray miss ("no_visible_scattering") when fewer
    than MISS_THRESHOLD of its subsampled pixels exceed dark_ref by more than
    50 ADU. Reporting only: no shot is filtered.
    """
    npx = len(sub[0])
    dark = []
    for i in range(npx):
        col = sorted(s[i] for s in sub)
        dark.append(col[len(col) // 10])
    per = []
    for s, r in zip(sub, rows):
        d = [x - m for x, m in zip(s, dark)]
        g50 = sum(v > 50 for v in d) / npx
        per.append({"sample": os.path.basename(r["sample_path"]), "stage": r["stage"],
                    "run": r["run"], "pulse_energy_mJ": r["pulse_energy_mJ"],
                    "share_gt20_above_dark": sum(v > 20 for v in d) / npx,
                    "share_gt50_above_dark": g50,
                    "median_dev_above_dark": sorted(d)[npx // 2],
                    "no_visible_scattering": g50 < MISS_THRESHOLD})
    misses = [i for i, p in enumerate(per) if p["no_visible_scattering"]]
    by_stage = collections.Counter(per[i]["stage"] for i in misses)
    shots_by_stage = collections.Counter(p["stage"] for p in per)

    def emean(sel):
        v = [per[i]["pulse_energy_mJ"] for i in sel if per[i]["pulse_energy_mJ"] is not None]
        return round(sum(v) / len(v), 4) if v else None
    # pixel-wise comparison of miss frames taken in different runs
    med_abs, within5, equal = [], [], []
    for a_i in range(len(misses)):
        for b_i in range(a_i + 1, len(misses)):
            a, b = misses[a_i], misses[b_i]
            if per[a]["run"] == per[b]["run"]:
                continue
            d = sorted(abs(x - y) for x, y in zip(sub[a], sub[b]))
            med_abs.append(d[npx // 2])
            within5.append(sum(v <= 5 for v in d) / npx)
            equal.append(sum(v == 0 for v in d) / npx)
    pairs = {"pairs": len(med_abs)}
    if med_abs:
        for key, vals in (("median_abs_diff_ADU", med_abs), ("share_within_5_ADU", within5),
                          ("share_identical", equal)):
            pairs[key] = {"p10": round(_q(vals, 0.1), 4), "median": round(_q(vals, 0.5), 4),
                          "p90": round(_q(vals, 0.9), 4)}
    g = [p["share_gt50_above_dark"] for p in per]
    return {"pixel_stride": NEARDUP_STRIDE, "pixels_used": npx,
            "dark_ref": "per-pixel 10th percentile across all shots (sorted column, index len//10)",
            "miss_rule": f"share_gt50_above_dark < {MISS_THRESHOLD}",
            "miss_count": len(misses), "samples": len(per),
            "count_share_gt50_above_dark_lt_0.05": sum(x < 0.05 for x in g),
            "count_share_gt50_above_dark_lt_0.10": sum(x < 0.10 for x in g),
            "miss_count_by_stage": {str(k): by_stage.get(k, 0) for k in sorted(shots_by_stage)},
            "shots_by_stage": {str(k): v for k, v in sorted(shots_by_stage.items())},
            "share_gt50_above_dark_quantiles": {
                "min": round(min(g), 4), "p10": round(_q(g, 0.1), 4), "p25": round(_q(g, 0.25), 4),
                "median": round(_q(g, 0.5), 4), "p75": round(_q(g, 0.75), 4),
                "p90": round(_q(g, 0.9), 4), "max": round(max(g), 4)},
            "pulse_energy_mean_misses_mJ": emean(misses),
            "pulse_energy_mean_hits_mJ": emean([i for i in range(len(per)) if i not in set(misses)]),
            "miss_pairs_cross_run": pairs,
            "per_shot": per}


def main(argv):
    cmd = argv[1]
    try:
        if cmd == "list-pure-water":
            print("\n".join(list_pure_water(open(argv[2], encoding="utf-8", errors="replace").read())))
        elif cmd == "check-license":
            check_license(argv[2])
        elif cmd == "check-readme":
            check_readme(argv[2])
        elif cmd == "check-listing":
            check_listing(argv[2])
        elif cmd == "pins":
            for p in load_pins():
                print(f"{p['file']}\t{p['content_length']}")
        elif cmd == "validate":
            validate(argv[2], argv[3])
        elif cmd == "build":
            build(argv[2])
        else:
            raise SystemExit(f"unknown command {cmd}")
    except Invalid as e:
        print(f"INVALID: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
