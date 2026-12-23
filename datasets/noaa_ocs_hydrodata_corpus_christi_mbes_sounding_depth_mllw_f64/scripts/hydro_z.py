"""Port of Corpus Christi MBES sounding Z (m, MLLW) from NOAA OCS GeoParquet: checks, build, verify.

Subcommands
  check-stac   validate one fetched STAC item against its surveys.tsv row (license etc.)
  check-file   validate one fetched parquet (size, sha256, schema, CRS, full decode, value policy)
  build        decode every pinned survey, write one little-endian float64 sample per survey
  verify       independently re-decode every survey and check samples, index and manifest

Pure standard library. The Z value of each WKB PointZ is emitted as its 8 stored
little-endian IEEE-754 bytes, in stored row order. Nothing is sorted, rounded or
re-encoded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hydropq  # noqa: E402

DATASET_ID = "noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64"
SERIES_ID = "sounding_depth_mllw_f64"
INSTITUTION = "Port of Corpus Christi"
LICENSE = "CC-BY-4.0"
BASE = "https://noaa-ocs-hydrodata-pds.s3.amazonaws.com/"
EPSG = 6343  # NAD83(2011) / UTM zone 14N
EXPECTED_LEAVES = {"Uncertainty": (4, 1, 0), "Classification": (1, 1, 0), "geometry": (6, 1, 0)}
Z_MIN, Z_MAX = -40.0, 5.0  # m relative to MLLW; Corpus Christi Ship Channel is dredged to ~-17 m
MIN_VALUES = 1000
ALLOWED_PAGES = {"dictionary", "v1_dict", "v1_plain"}
# Sequence-regime check (repair 2026-12-23): in stored row order, the fraction of adjacent
# soundings closer than LOCAL_STEP_M in X/Y. Ping/swath-ordered surveys measure 0.805..0.925;
# surveys whose rows are a random spatial permutation measure 0.0023..0.0211. Only the
# ping-ordered regime is collected; rows are never reordered.
LOCAL_STEP_M = 5.0
MIN_LOCAL_STEP_FRACTION = 0.5
# Tick-lattice check (repair 2, 2026-12-23): all surveys store mm decimals, but two processing
# regimes exist. Metric surveys sit on a ~1 cm grid (ft_lattice_share 0.094..0.103); feet-derived
# surveys store 0.1 ft (0.03048 m) steps rounded to mm (ft_lattice_share 0.978..0.988, distinct
# gaps of 30/31 mm). Only the metric regime is collected; feet-derived surveys are excluded whole.
FT_STEP_M = 0.03048
FT_TOL_M = 0.0005
MAX_FT_LATTICE_SHARE = 0.5


class RecipeError(RuntimeError):
    pass


def load_surveys(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "surveys.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 10:
                raise RecipeError(f"surveys.tsv: bad row {line!r}")
            rows.append({"survey_id": f[0], "start": f[1], "end": f[2], "survey_name": f[3], "project_id": f[4],
                         "license": f[5], "key": f[6], "size": int(f[7]), "etag": f[8], "sha256": f[9]})
    ids = [r["survey_id"] for r in rows]
    if not rows or len(set(ids)) != len(ids) or ids != sorted(ids):
        raise RecipeError("surveys.tsv must list unique survey ids in sorted order")
    excluded = set()
    with open(os.path.join(recipe_dir, "excluded_surveys.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and not line.startswith("#"):
                excluded.add(line.split("\t", 1)[0])
    if excluded & set(ids):
        raise RecipeError(f"surveys.tsv lists excluded surveys {sorted(excluded & set(ids))}")
    for r in rows:
        if r["license"] != LICENSE or r["key"] != f"03-Staging/Qualified/{r['survey_id']}/{r['survey_id']}_MB_MLLW_1of1.parquet":
            raise RecipeError(f"surveys.tsv: unexpected license/key for {r['survey_id']}")
    return rows


def survey_row(recipe_dir, sid):
    for r in load_surveys(recipe_dir):
        if r["survey_id"] == sid:
            return r
    raise RecipeError(f"{sid} not in surveys.tsv")


def parquet_path(downloads, row):
    return os.path.join(downloads, "parquet", f"{row['survey_id']}_MB_MLLW_1of1.parquet")


def stac_path(downloads, row):
    return os.path.join(downloads, "stac", f"{row['survey_id']}.json")


def check_stac(path, row):
    d = json.load(open(path, encoding="utf-8"))
    sid = row["survey_id"]
    if d.get("type") != "Feature" or d.get("id") != sid:
        raise RecipeError(f"{sid}: STAC item id/type mismatch")
    p = d.get("properties", {})
    if p.get("Source Institution") != INSTITUTION:
        raise RecipeError(f"{sid}: Source Institution {p.get('Source Institution')!r}")
    if p.get("Data License Type") != LICENSE:
        raise RecipeError(f"{sid}: Data License Type {p.get('Data License Type')!r} (only CC-BY-4.0 accepted)")
    if (p.get("start"), p.get("end"), p.get("Survey Name")) != (row["start"], row["end"], row["survey_name"]):
        raise RecipeError(f"{sid}: STAC dates/name changed")
    a = d.get("assets", {}).get(f"{sid}_MB_MLLW_1of1.parquet")
    if not a or a.get("href") != BASE + row["key"] or a.get("SHA256") != row["sha256"]:
        raise RecipeError(f"{sid}: STAC parquet asset href/SHA256 differs from the pin")
    return p


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(1 << 22):
            h.update(block)
    return h.hexdigest()


def decode_survey(path, row, check_sha=True):
    """Fully decode and validate one survey parquet. Returns a dict with the rows and metadata."""
    sid = row["survey_id"]
    buf = open(path, "rb").read()
    if len(buf) != row["size"]:
        raise RecipeError(f"{sid}: {len(buf)} bytes, pinned {row['size']}")
    if check_sha:
        digest = hashlib.sha256(buf).hexdigest()
        if digest != row["sha256"]:
            raise RecipeError(f"{sid}: sha256 {digest} != pinned {row['sha256']}")
        if hashlib.md5(buf).hexdigest() != row["etag"]:
            raise RecipeError(f"{sid}: md5 differs from the pinned S3 ETag")
    meta, _ = hydropq.read_footer(buf)
    created_by = meta.get(6, b"").decode()
    if not created_by.startswith("parquet-cpp-arrow"):
        raise RecipeError(f"{sid}: unexpected writer {created_by!r}")
    leaves = hydropq.schema_leaves(meta)
    got = {k: (v["type"], v["max_def"], v["max_rep"]) for k, v in leaves.items()}
    if got != EXPECTED_LEAVES:
        raise RecipeError(f"{sid}: schema {got} != {EXPECTED_LEAVES}")
    kv = hydropq.key_value_metadata(meta)
    geo = json.loads(kv.get("geo", "{}"))
    gcol = geo.get("columns", {}).get("geometry", {})
    crs_id = (gcol.get("crs") or {}).get("id") or {}
    if geo.get("primary_column") != "geometry" or gcol.get("encoding") != "WKB":
        raise RecipeError(f"{sid}: geo metadata is not a WKB primary geometry column")
    if (crs_id.get("authority"), crs_id.get("code")) != ("EPSG", EPSG):
        raise RecipeError(f"{sid}: CRS {crs_id} is not EPSG:{EPSG}")
    if gcol.get("geometry_types") not in (["Point"], ["Point Z"]):
        raise RecipeError(f"{sid}: geometry_types {gcol.get('geometry_types')}")
    bbox = gcol.get("bbox")
    rgs = hydropq.row_groups(meta)
    if len(rgs) != 1:
        raise RecipeError(f"{sid}: {len(rgs)} row groups (expected 1)")
    num_rows = meta[3]
    if rgs[0]["num_rows"] != num_rows:
        raise RecipeError(f"{sid}: row group rows != file rows")
    col = rgs[0]["columns"]["geometry"]
    if col["codec"] not in (0, 1) or col["num_values"] != num_rows:
        raise RecipeError(f"{sid}: geometry chunk codec {col['codec']} values {col['num_values']}")
    st = col["statistics"]
    if st.get(3, 0) != 0:
        raise RecipeError(f"{sid}: geometry null_count {st.get(3)}")
    pages = {}
    rows = hydropq.read_wkb_column(buf, col, leaves["geometry"], pages)
    if set(pages) - ALLOWED_PAGES:
        raise RecipeError(f"{sid}: unexpected page kinds {pages}")
    if len(rows) != num_rows:
        raise RecipeError(f"{sid}: decoded {len(rows)} rows, footer {num_rows}")
    # Footer BYTE_ARRAY statistics: parquet-cpp-arrow 15 stores the byte-wise extreme WKB blobs
    # of the column (as observed, min_value = unsigned-lexicographic max and vice versa). Both
    # must be the unsigned-lexicographic extremes of the fully decoded rows.
    if 5 not in st or 6 not in st or {st[5], st[6]} != {min(rows), max(rows)}:
        raise RecipeError(f"{sid}: decoded WKB extremes differ from the footer statistics")
    return {"rows": rows, "num_rows": num_rows, "bbox": bbox, "pages": pages, "created_by": created_by,
            "crs": f"EPSG:{EPSG}", "geometry_types": gcol.get("geometry_types")}


def value_policy(sid, xyz, bbox):
    """Value checks shared by build and verify. Returns summary stats of Z."""
    n = len(xyz)
    if n < MIN_VALUES:
        raise RecipeError(f"{sid}: only {n} soundings (< {MIN_VALUES})")
    xs = [p[0] for p in xyz]
    ys = [p[1] for p in xyz]
    zs = [p[2] for p in xyz]
    for v in zs:
        if not math.isfinite(v) or not (Z_MIN <= v <= Z_MAX):
            raise RecipeError(f"{sid}: Z {v!r} outside [{Z_MIN}, {Z_MAX}] m")
        if round(v * 1000) / 1000 != v:
            raise RecipeError(f"{sid}: Z {v!r} is not on the 0.001 m lattice")
    if bbox is None or len(bbox) != 4:
        raise RecipeError(f"{sid}: geo bbox missing")
    if [min(xs), min(ys), max(xs), max(ys)] != list(bbox):
        raise RecipeError(f"{sid}: X/Y extent {[min(xs), min(ys), max(xs), max(ys)]} != geo bbox {bbox}")
    med = statistics.median(zs)
    if not med < 0:
        raise RecipeError(f"{sid}: median Z {med} >= 0 (sign convention: negative = below MLLW)")
    distinct_set = set(zs)
    distinct = len(distinct_set)
    if distinct < 10:
        raise RecipeError(f"{sid}: degenerate Z ({distinct} distinct values)")
    fls = ft_lattice_share(distinct_set)
    if not fls < MAX_FT_LATTICE_SHARE:
        raise RecipeError(f"{sid}: ft_lattice_share {fls:.6f} >= {MAX_FT_LATTICE_SHARE}: Z is on the 0.1 ft "
                          f"(0.03048 m) lattice rounded to mm (feet-derived); survey must be excluded whole")
    lsf = local_step_fraction(xs, ys)
    if lsf < MIN_LOCAL_STEP_FRACTION:
        raise RecipeError(f"{sid}: local_step_fraction {lsf:.6f} < {MIN_LOCAL_STEP_FRACTION}: stored row order is "
                          f"not ping/swath order (random spatial permutation); survey must be excluded, never reordered")
    adj = sum(1 for i in range(1, n) if zs[i] == zs[i - 1]) / (n - 1)
    mode_share = max(_counts(zs).values()) / n
    return {"min": min(zs), "max": max(zs), "median": med, "distinct_values": distinct,
            "adjacent_repeat_fraction": round(adj, 6), "mode_share": round(mode_share, 6),
            "positive_count": sum(1 for v in zs if v > 0), "local_step_fraction": round(lsf, 6),
            "ft_lattice_share": round(fls, 6)}


def ft_lattice_share(distinct_set):
    """Share of distinct Z within FT_TOL_M of the 0.1 ft lattice round(z/0.03048)*0.03048."""
    near = sum(1 for v in distinct_set if abs(v - round(v / FT_STEP_M) * FT_STEP_M) <= FT_TOL_M)
    return near / len(distinct_set)


def local_step_fraction(xs, ys):
    """Fraction of adjacent rows (stored order) whose horizontal distance is below LOCAL_STEP_M."""
    n = len(xs)
    near = sum(1 for i in range(1, n) if math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1]) < LOCAL_STEP_M)
    return near / (n - 1)


def _counts(vals):
    c = {}
    for v in vals:
        c[v] = c.get(v, 0) + 1
    return c


# ------------------------------------------------------------------ cmds ----


def cmd_check_stac(a):
    row = survey_row(a.recipe_dir, a.survey)
    check_stac(a.stac, row)
    print(f"stac_ok {a.survey} license={LICENSE}")


def cmd_check_file(a):
    row = survey_row(a.recipe_dir, a.survey)
    info = decode_survey(a.parquet, row)
    xyz = hydropq.wkb_xyz(info["rows"])
    s = value_policy(row["survey_id"], xyz, info["bbox"])
    print(f"parquet_ok {a.survey} rows={info['num_rows']} pages={info['pages']} z=[{s['min']}, {s['max']}] "
          f"local_step_fraction={s['local_step_fraction']} ft_lattice_share={s['ft_lattice_share']}")


def sample_rel(sid):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin"


def cmd_build(a):
    surveys = load_surveys(a.recipe_dir)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows = []
    page_totals = {}
    for row in surveys:
        sid = row["survey_id"]
        props = check_stac(stac_path(a.downloads, row), row)
        info = decode_survey(parquet_path(a.downloads, row), row)
        zbytes = hydropq.wkb_z_bytes(info["rows"])  # exact stored bytes, row order
        xyz = hydropq.wkb_xyz(info["rows"])
        s = value_policy(sid, xyz, info["bbox"])
        rel = sample_rel(sid)
        tmp = os.path.join(a.data_root, rel + ".part")
        with open(tmp, "wb") as fh:
            fh.write(zbytes)
        os.replace(tmp, os.path.join(a.data_root, rel))
        for k, v in info["pages"].items():
            page_totals[k] = page_totals.get(k, 0) + v
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(zbytes), "value_count": len(zbytes) // 8,
            "survey_id": sid, "survey_name": row["survey_name"], "survey_start": row["start"],
            "survey_end": row["end"], "project_id": row["project_id"], "license": props["Data License Type"],
            "source_url": BASE + row["key"], "source_sha256": row["sha256"], "crs": info["crs"],
            "page_kinds": info["pages"], "min": s["min"], "max": s["max"], "median": s["median"],
            "distinct_values": s["distinct_values"], "adjacent_repeat_fraction": s["adjacent_repeat_fraction"],
            "mode_share": s["mode_share"], "positive_count": s["positive_count"],
            "local_step_fraction": s["local_step_fraction"], "ft_lattice_share": s["ft_lattice_share"],
            "sha256": hashlib.sha256(zbytes).hexdigest(),
        })
        print(f"{sid} {row['start']} {row['survey_name']!r}: {len(zbytes) // 8} soundings z=[{s['min']}, {s['max']}] "
              f"local_step_fraction={s['local_step_fraction']} ft_lattice_share={s['ft_lattice_share']} pages={info['pages']}")
    with open(a.index + ".part", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".part", a.index)
    sizes = sorted(r["sample_size_bytes"] for r in index_rows)
    vals = sorted(r["value_count"] for r in index_rows)
    stats = {"samples": len(index_rows), "total_values": sum(vals), "total_bytes": sum(sizes),
             "median_values": statistics.median(vals), "min_values": vals[0], "max_values": vals[-1],
             "largest_share": round(sizes[-1] / sum(sizes), 6), "page_kinds": page_totals,
             "local_step_fraction_min": min(r["local_step_fraction"] for r in index_rows),
             "local_step_fraction_max": max(r["local_step_fraction"] for r in index_rows),
             "ft_lattice_share_min": min(r["ft_lattice_share"] for r in index_rows),
             "ft_lattice_share_max": max(r["ft_lattice_share"] for r in index_rows),
             "years": _counts([r["survey_start"][:4] for r in index_rows])}
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


def cmd_verify(a):
    surveys = load_surveys(a.recipe_dir)
    manifest = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise RecipeError("manifest must declare exactly the one series")
    ms = series[0]
    idx = [json.loads(line) for line in open(a.index, encoding="utf-8") if line.strip()]
    if [r["survey_id"] for r in idx] != [r["survey_id"] for r in surveys]:
        raise RecipeError("index rows do not match surveys.tsv one-to-one in order")
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir))
    if on_disk != sorted(f"{r['survey_id']}.bin" for r in surveys):
        raise RecipeError("sample directory holds files other than one .bin per pinned survey")
    total_bytes = 0
    total_values = 0
    digests = set()
    for row, ir in zip(surveys, idx):
        sid = row["survey_id"]
        check_stac(stac_path(a.downloads, row), row)
        info = decode_survey(parquet_path(a.downloads, row), row)
        # independent path: unpack (x, y, z) doubles and re-pack z (doubles round-trip exactly)
        xyz = hydropq.wkb_xyz(info["rows"])
        s = value_policy(sid, xyz, info["bbox"])
        expect = struct.pack(f"<{len(xyz)}d", *[p[2] for p in xyz])
        got = open(os.path.join(a.data_root, ir["sample_path"]), "rb").read()
        if got != expect:
            raise RecipeError(f"{sid}: sample bytes differ from the re-decoded Z column")
        stored = struct.unpack(f"<{len(got) // 8}d", got)
        # independent recompute of the order-regime statistic from the unpacked (x, y) doubles
        near = 0
        for (x0, y0, _), (x1, y1, _) in zip(xyz, xyz[1:]):
            if (x1 - x0) ** 2 + (y1 - y0) ** 2 < LOCAL_STEP_M ** 2:
                near += 1
        lsf = round(near / (len(xyz) - 1), 6)
        if lsf != s["local_step_fraction"] or lsf < MIN_LOCAL_STEP_FRACTION:
            raise RecipeError(f"{sid}: local_step_fraction recompute {lsf} (policy {s['local_step_fraction']})")
        # independent recompute of the tick-lattice statistic in integer millimetres from the
        # unpacked sample doubles (every stored Z is an exact mm decimal, checked by the policy):
        # distance to the 0.1 ft lattice in units of 0.01 mm is |100*mm - k*3048|, k = nearest step.
        mm_set = sorted({round(v * 1000) for v in stored})
        on_ft = 0
        for m in mm_set:
            k = (2 * 100 * m + 3048) // (2 * 3048)  # round-half-up of 100*m/3048
            if min(abs(100 * m - k * 3048), abs(100 * m - (k - 1) * 3048), abs(100 * m - (k + 1) * 3048)) <= 50:
                on_ft += 1
        fls = round(on_ft / len(mm_set), 6)
        gaps = [b - a for a, b in zip(mm_set, mm_set[1:])]
        ft_gap_share = sum(1 for g in gaps if g in (30, 31)) / len(gaps)
        if fls != s["ft_lattice_share"] or not fls < MAX_FT_LATTICE_SHARE or not ft_gap_share < 0.5:
            raise RecipeError(f"{sid}: ft_lattice_share recompute {fls} (policy {s['ft_lattice_share']}), "
                              f"30/31 mm distinct-gap share {ft_gap_share:.4f}: feet-derived lattice")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_rel(sid),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": len(got) // 8,
            "min": min(stored), "max": max(stored), "distinct_values": s["distinct_values"],
            "local_step_fraction": lsf, "ft_lattice_share": fls,
            "sha256": hashlib.sha256(got).hexdigest(), "source_sha256": row["sha256"], "crs": f"EPSG:{EPSG}",
        }
        for k, v in want.items():
            if ir.get(k) != v:
                raise RecipeError(f"{sid}: index field {k}={ir.get(k)!r}, expected {v!r}")
        if ir["sha256"] in digests:
            raise RecipeError(f"{sid}: duplicate sample content")
        digests.add(ir["sha256"])
        total_bytes += len(got)
        total_values += len(got) // 8
    vals = sorted(r["value_count"] for r in idx)
    if statistics.median(vals) < MIN_VALUES:
        raise RecipeError("median sample below 1,000 values")
    if ms["sample_count"] != len(idx) or ms["total_size_bytes"] != total_bytes:
        raise RecipeError(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                          f"!= realized {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise RecipeError("primary output above 1 GB")
    print(f"verify_ok samples={len(idx)} values={total_values} bytes={total_bytes} median_values={statistics.median(vals)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-stac")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--survey", required=True)
    p.add_argument("--stac", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--survey", required=True)
    p.add_argument("--parquet", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--recipe-dir", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    try:
        {"check-stac": cmd_check_stac, "check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    except (RecipeError, OSError, hydropq.ParquetError, hydropq.SnappyError, hydropq.ThriftError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
