#!/usr/bin/env python3
"""CAPABL 2014 HBSR helper: payload validation (download), build, and verify.

Subcommands
  check-eml      --eml FILE
  check-listing  --files files.tsv --listing solr.json
  check-file     --files files.tsv --downloads DIR --file-name NAME [--header-only]
  build          --files ... --downloads ... --samples-dir ... --index ... --stats ... --data-root ...
  verify         --files ... --downloads ... --samples-dir ... --index ... --data-root ... --manifest ...

Missing-value policy (identical in build and verify):
  * values are preserved bit-exactly (only the byte order changes);
  * NaN (the file's declared 'Missing_or_Bad_Value_Place_Holder') and the
    int32-fill-minus-background sentinel (any value < FILL_THRESHOLD = -1e9,
    observed as about -2147483647.43) are kept in place and counted per sample;
  * non-fill values with |v| > OUTLIER_ABS (1e6) are stored glitch counts: kept
    bit-exactly and counted per sample (outlier_count);
  * +/-inf, finite non-fill values outside [PLAUSIBLE_MIN, PLAUSIBLE_MAX], a
    sample whose NaN+fill fraction exceeds MAX_MISSING_FRACTION, or whose
    outlier fraction exceeds MAX_OUTLIER_FRACTION are fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdf3  # noqa: E402

DATASET_ID = "arcticdata_icecaps_capabl_2014_high_channel_background_subtracted_counts_f64"
SERIES_ID = "capabl_2014_high_channel_hbsr_counts_f64"
VAR = "HBSR"
N_ALT = 1024
N_FILES = 63
HEADER_BYTES = 16384
FILL_THRESHOLD = -1.0e9
# Non-fill values must lie inside the int32-count envelope (the raw counts are
# int32; background is subtracted). Values with |v| > OUTLIER_ABS are genuine
# stored detector glitches (e.g. 20140605 profile 627, bins 957..1023, about
# 2.29e8): kept bit-exactly, counted per sample, capped at MAX_OUTLIER_FRACTION.
PLAUSIBLE_MIN = FILL_THRESHOLD
PLAUSIBLE_MAX = 2.2e9
OUTLIER_ABS = 1.0e6
MAX_OUTLIER_FRACTION = 0.01
MAX_MISSING_FRACTION = 0.5
LATTICE_DEN = 75
LATTICE_TOL = 1e-6
EML_SENTENCE = "This work is licensed under the Creative Commons Attribution 4.0 International License."
EML_TITLE = "Cloud and Aerosol Polarization and Backscatter LiDAR measurements taken at Summit Station, Greenland, 2014"


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_files(path: str) -> list[dict]:
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ("file_size", "n_time", "hbsr_begin", "hbsr_nbytes"):
                rec[k] = int(rec[k])
            rows.append(rec)
    if len(rows) != N_FILES:
        die(f"files.tsv has {len(rows)} rows, expected {N_FILES}")
    names = [r["file_name"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        die("files.tsv must be sorted by unique file_name")
    return rows


def _strip_quotes(v) -> str:
    return str(v).strip().strip("'").strip()


def hbsr_layout(prefix: bytes, file_size: int) -> dict:
    """Parse a header prefix and return the validated HBSR layout."""
    if prefix[:4] != b"CDF\x02":
        die(f"header magic {prefix[:4]!r} is not CDF-2 (64-bit offset)")
    h = cdf3.parse_header(prefix)
    dims = {d["name"]: d["length"] for d in h["dims"]}
    if dims.get("Alt") != N_ALT:
        die(f"Alt dimension {dims.get('Alt')} != {N_ALT}")
    n_time = dims.get("Time")
    if not n_time or not (900 <= n_time <= 1100):
        die(f"implausible Time dimension {n_time}")
    v = h["variables"].get(VAR)
    if v is None:
        die("HBSR variable missing")
    if v["nc_type"] != 6:
        die(f"HBSR nc_type {v['nc_type']} != 6 (double)")
    if v["dim_names"] != ["Time", "Alt"] or v["is_record"]:
        die(f"HBSR dims {v['dim_names']} (record={v['is_record']}) != ['Time','Alt'] fixed")
    if v["vsize"] != n_time * N_ALT * 8:
        die(f"HBSR vsize {v['vsize']} != Time*1024*8 = {n_time * N_ALT * 8}")
    if _strip_quotes(v["attributes"].get("Unit")) != "Counts":
        die(f"HBSR Unit {v['attributes'].get('Unit')!r} != 'Counts'")
    if _strip_quotes(v["attributes"].get("Long_Name")) != "High Relative Backscatter":
        die(f"HBSR Long_Name {v['attributes'].get('Long_Name')!r}")
    begin, nbytes, count = cdf3.fixed_variable_span(h, VAR)
    if nbytes != v["vsize"] or begin + nbytes > file_size:
        die("HBSR span inconsistent with vsize/file size")
    # the file ends exactly after its last fixed variable (no record section)
    if h["numrecs"] != 0:
        die(f"unexpected numrecs {h['numrecs']}")
    end = max(x["begin"] + x["vsize"] for x in h["variables"].values())
    if end != file_size:
        die(f"variable layout ends at {end}, object size is {file_size}")
    if h["header_size"] > HEADER_BYTES:
        die("header exceeds prefix size")
    gm = _strip_quotes(h["global_attributes"].get("Missing_or_Bad_Value_Place_Holder"))
    if gm != "NaN":
        die(f"unexpected missing-value placeholder {gm!r}")
    return {"n_time": n_time, "begin": begin, "nbytes": nbytes, "count": count,
            "header_size": h["header_size"],
            "date_created": h["global_attributes"].get("Date_Created")}


def paths_for(downloads: str, file_name: str) -> tuple[str, str]:
    stem = file_name[:-4]
    return (os.path.join(downloads, "headers", stem + ".header16k.bin"),
            os.path.join(downloads, "hbsr_be", stem + ".HBSR.be_f64.bin"))


def sample_rel(file_name: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{file_name[:-4]}.HBSR.f64le.bin"


# --------------------------------------------------------------------------
# value statistics (two independent implementations: build uses array,
# verify uses struct per element)

def stats_array(vals: array, n_time: int) -> dict:
    nan = fill = inf = outl = 0
    mn = math.inf
    mx = -math.inf
    mn_nf = math.inf
    mx_nf = -math.inf
    f32_exact = 0
    nonintegral = 0
    distinct = set()
    rows_single_frac = rows_checked = 0
    off_lattice = 0
    pack_f = struct.Struct("<f")
    for t in range(n_time):
        fracs = set()
        for v in vals[t * N_ALT:(t + 1) * N_ALT]:
            if v != v:
                nan += 1
                continue
            if v in (math.inf, -math.inf):
                inf += 1
                continue
            if v < mn:
                mn = v
            if v > mx:
                mx = v
            if v < FILL_THRESHOLD:
                fill += 1
                continue
            if v > OUTLIER_ABS or v < -OUTLIER_ABS:
                outl += 1
            if v < mn_nf:
                mn_nf = v
            if v > mx_nf:
                mx_nf = v
            if len(distinct) < 2_000_000:
                distinct.add(v)
            if v != math.floor(v):
                nonintegral += 1
            try:
                if pack_f.unpack(pack_f.pack(v))[0] == v:
                    f32_exact += 1
            except OverflowError:
                pass
            k = (v - math.floor(v)) * LATTICE_DEN
            kr = round(k)
            if abs(k - kr) > LATTICE_TOL * max(1.0, abs(v)):
                off_lattice += 1
            fracs.add(kr % LATTICE_DEN)
        if fracs:
            rows_checked += 1
            if len(fracs) == 1:
                rows_single_frac += 1
    return {"nan_count": nan, "fill_count": fill, "inf_count": inf, "outlier_count": outl,
            "min": mn if mn != math.inf else None, "max": mx if mx != -math.inf else None,
            "min_excluding_fill": mn_nf if mn_nf != math.inf else None,
            "max_excluding_fill": mx_nf if mx_nf != -math.inf else None,
            "distinct_non_missing": len(distinct), "float32_exact_count": f32_exact,
            "nonintegral_count": nonintegral, "off_lattice_count": off_lattice,
            "rows_with_values": rows_checked, "rows_single_fraction": rows_single_frac}


def check_values(name: str, st: dict, count: int) -> None:
    if st["inf_count"]:
        die(f"{name}: {st['inf_count']} infinite values")
    missing = st["nan_count"] + st["fill_count"]
    if missing > MAX_MISSING_FRACTION * count:
        die(f"{name}: NaN+fill fraction {missing / count:.3f} > {MAX_MISSING_FRACTION}")
    lo, hi = st["min_excluding_fill"], st["max_excluding_fill"]
    if lo is None or lo == hi:
        die(f"{name}: no finite non-fill values or constant sample")
    if lo < PLAUSIBLE_MIN or hi > PLAUSIBLE_MAX:
        die(f"{name}: non-fill values {lo}..{hi} outside plausible range")
    if st["outlier_count"] > MAX_OUTLIER_FRACTION * count:
        die(f"{name}: {st['outlier_count']} non-fill values with |v| > {OUTLIER_ABS:g}"
            f" exceed {MAX_OUTLIER_FRACTION:.0%} of the sample")
    if st["distinct_non_missing"] < 1000:
        die(f"{name}: only {st['distinct_non_missing']} distinct values")
    if st["nonintegral_count"] == 0:
        die(f"{name}: every value integral (background subtraction missing?)")


def read_span_sums(downloads: str) -> dict:
    """SHA-256 of each fetched HBSR span, recorded by download.sh."""
    path = os.path.join(downloads, "download_manifest.tsv")
    if not os.path.isfile(path):
        die(f"{path} missing (run download.sh to completion)")
    out = {}
    with open(path) as f:
        f.readline()
        for line in f:
            if line.strip():
                name, sha, nbytes = line.rstrip("\n").split("\t")
                out[name] = (sha, int(nbytes))
    return out


def load_be(path: str, nbytes: int, expect_sha256: str | None = None) -> array:
    with open(path, "rb") as f:
        raw = f.read()
    if len(raw) != nbytes:
        die(f"{os.path.basename(path)}: {len(raw)} bytes != {nbytes}")
    if expect_sha256 is not None and hashlib.sha256(raw).hexdigest() != expect_sha256:
        die(f"{os.path.basename(path)}: sha256 differs from download_manifest.tsv")
    a = array("d")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    return a


# --------------------------------------------------------------------------

def cmd_check_eml(a) -> None:
    text = open(a.eml, encoding="utf-8").read()
    if EML_SENTENCE not in " ".join(text.split()):
        die("EML lacks the CC BY 4.0 intellectualRights sentence")
    if EML_TITLE not in " ".join(text.split()):
        die("EML title mismatch")
    print("eml_ok license=CC-BY-4.0")


def cmd_check_listing(a) -> None:
    rows = read_files(a.files)
    docs = json.load(open(a.listing))["response"]["docs"]
    cdfs = {d["fileName"]: d for d in docs if d.get("fileName", "").endswith(".cdf")}
    if len(cdfs) != N_FILES:
        die(f"listing has {len(cdfs)} .cdf members, expected {N_FILES}")
    for r in rows:
        d = cdfs.get(r["file_name"])
        if d is None:
            die(f"{r['file_name']} missing from listing")
        if d["id"] != r["object_id"] or int(d["size"]) != r["file_size"] or d.get("checksum") != r["file_sha1"]:
            die(f"{r['file_name']}: listing id/size/checksum differ from pin")
        if d.get("obsoletedBy"):
            die(f"{r['file_name']} is obsoleted by {d['obsoletedBy']}")
    print(f"listing_ok members={len(cdfs)}")


def cmd_check_file(a) -> None:
    rows = {r["file_name"]: r for r in read_files(a.files)}
    r = rows.get(a.file_name) or die(f"{a.file_name} not pinned")
    hp, bp = paths_for(a.downloads, a.file_name)
    prefix = open(hp, "rb").read()
    if len(prefix) != HEADER_BYTES:
        die(f"{hp}: header prefix size {len(prefix)}")
    lay = hbsr_layout(prefix, r["file_size"])
    if (lay["n_time"], lay["begin"], lay["nbytes"]) != (r["n_time"], r["hbsr_begin"], r["hbsr_nbytes"]):
        die(f"{a.file_name}: header layout {lay} differs from pin")
    if a.header_only:
        print(f"header_ok {a.file_name} time={lay['n_time']} begin={lay['begin']} nbytes={lay['nbytes']}")
        return
    vals = load_be(bp, r["hbsr_nbytes"])
    st = stats_array(vals, r["n_time"])
    check_values(a.file_name, st, len(vals))
    print(f"span_ok {a.file_name} values={len(vals)} nan={st['nan_count']} fill={st['fill_count']}"
          f" outliers={st['outlier_count']}"
          f" range={st['min_excluding_fill']}..{st['max_excluding_fill']}"
          f" single_frac_rows={st['rows_single_fraction']}/{st['rows_with_values']}")


def cmd_build(a) -> None:
    rows = read_files(a.files)
    sums = read_span_sums(a.downloads)
    if sorted(sums) != [r["file_name"] for r in rows]:
        die("download_manifest.tsv file list differs from files.tsv")
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    keep = set()
    index_rows = []
    agg = {"samples": 0, "values": 0, "bytes": 0, "nan": 0, "fill": 0, "outliers": 0, "f32_exact": 0,
           "rows_with_values": 0, "rows_single_fraction": 0, "off_lattice": 0}
    for r in rows:
        hp, bp = paths_for(a.downloads, r["file_name"])
        lay = hbsr_layout(open(hp, "rb").read(), r["file_size"])
        if (lay["n_time"], lay["begin"], lay["nbytes"]) != (r["n_time"], r["hbsr_begin"], r["hbsr_nbytes"]):
            die(f"{r['file_name']}: header layout differs from pin")
        vals = load_be(bp, r["hbsr_nbytes"], sums[r["file_name"]][0])
        st = stats_array(vals, r["n_time"])
        check_values(r["file_name"], st, len(vals))
        if sys.byteorder != "little":
            vals.byteswap()
        raw = vals.tobytes()
        rel = sample_rel(r["file_name"])
        dst = os.path.join(a.data_root, rel)
        with open(dst + ".tmp", "wb") as f:
            f.write(raw)
        os.replace(dst + ".tmp", dst)
        keep.add(os.path.basename(dst))
        row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
               "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
               "endianness": "little", "element_size_bytes": 8,
               "sample_size_bytes": len(raw), "value_count": len(vals),
               "shape": [r["n_time"], N_ALT], "axes": ["Time", "Alt"],
               "source_file": r["file_name"], "source_object_id": r["object_id"],
               "source_hbsr_begin": r["hbsr_begin"],
               "sha256": hashlib.sha256(raw).hexdigest()}
        row.update(st)
        index_rows.append(row)
        agg["samples"] += 1
        agg["values"] += len(vals)
        agg["bytes"] += len(raw)
        agg["nan"] += st["nan_count"]
        agg["fill"] += st["fill_count"]
        agg["outliers"] += st["outlier_count"]
        agg["f32_exact"] += st["float32_exact_count"]
        agg["rows_with_values"] += st["rows_with_values"]
        agg["rows_single_fraction"] += st["rows_single_fraction"]
        agg["off_lattice"] += st["off_lattice_count"]
        print(f"sample {r['file_name']} values={len(vals)} nan={st['nan_count']} fill={st['fill_count']}"
              f" outliers={st['outlier_count']}"
              f" range={st['min_excluding_fill']}..{st['max_excluding_fill']} distinct={st['distinct_non_missing']}"
              f" single_frac_rows={st['rows_single_fraction']}/{st['rows_with_values']}")
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    with open(a.index + ".tmp", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    with open(a.stats, "w") as f:
        json.dump(agg, f, indent=1, sort_keys=True)
    print("build_ok " + json.dumps(agg, sort_keys=True))


def _manifest_series(path: str) -> dict:
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        die("python3 >= 3.11 required (tomllib)")
    with open(path, "rb") as f:
        m = tomllib.load(f)
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    die(f"manifest lacks series {SERIES_ID}")


def stats_struct(raw: bytes, n_time: int) -> dict:
    """Independent re-derivation from the little-endian sample bytes."""
    nan = fill = inf = outl = 0
    mn = math.inf
    mx = -math.inf
    f32 = 0
    rows_single = rows_checked = 0
    pk = struct.Struct("<f")
    for t in range(n_time):
        row = struct.unpack_from(f"<{N_ALT}d", raw, t * N_ALT * 8)
        fracs = set()
        for v in row:
            if math.isnan(v):
                nan += 1
                continue
            if math.isinf(v):
                inf += 1
                continue
            mn = min(mn, v)
            mx = max(mx, v)
            if v < FILL_THRESHOLD:
                fill += 1
                continue
            outl += abs(v) > OUTLIER_ABS
            try:
                f32 += pk.unpack(pk.pack(v))[0] == v
            except OverflowError:
                pass
            fracs.add(round((v % 1.0) * LATTICE_DEN) % LATTICE_DEN)
        if fracs:
            rows_checked += 1
            rows_single += len(fracs) == 1
    return {"nan_count": nan, "fill_count": fill, "inf_count": inf, "outlier_count": outl,
            "min": mn, "max": mx,
            "float32_exact_count": f32, "rows_with_values": rows_checked,
            "rows_single_fraction": rows_single}


def cmd_verify(a) -> None:
    rows = read_files(a.files)
    sums = read_span_sums(a.downloads)
    series = _manifest_series(a.manifest)
    idx = [json.loads(line) for line in open(a.index) if line.strip()]
    if len(idx) != len(rows):
        die(f"index has {len(idx)} rows, expected {len(rows)}")
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    expected_names = sorted(os.path.basename(sample_rel(r["file_name"])) for r in rows)
    if on_disk != expected_names:
        die("sample directory contents differ from the pinned file list")
    total_bytes = total_values = total_nan = total_fill = total_f32 = total_outl = 0
    single = checked = 0
    hashes = set()
    for r, row in zip(rows, idx):
        if row["sample_path"] != sample_rel(r["file_name"]) or row["source_file"] != r["file_name"]:
            die(f"index row order/path mismatch for {r['file_name']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754")):
            if row.get(k) != v:
                die(f"index {r['file_name']}: {k}={row.get(k)!r} != {v!r}")
        n = r["n_time"] * N_ALT
        _, bp = paths_for(a.downloads, r["file_name"])
        be = open(bp, "rb").read()
        if len(be) != r["hbsr_nbytes"] or r["hbsr_nbytes"] != n * 8:
            die(f"{r['file_name']}: source span size mismatch")
        if hashlib.sha256(be).hexdigest() != sums.get(r["file_name"], ("",))[0]:
            die(f"{r['file_name']}: source span sha256 differs from download_manifest.tsv")
        out = open(os.path.join(a.data_root, row["sample_path"]), "rb").read()
        if len(out) != n * 8 or row["value_count"] != n or row["sample_size_bytes"] != n * 8:
            die(f"{r['file_name']}: sample size mismatch")
        # bit-exact byte-order re-derivation, element by element
        for i in range(0, n * 8, 8):
            if be[i:i + 8] != out[i:i + 8][::-1]:
                die(f"{r['file_name']}: element {i // 8} is not the byte-swapped source value")
        h = hashlib.sha256(out).hexdigest()
        if h != row["sha256"]:
            die(f"{r['file_name']}: sha256 differs from index")
        if h in hashes:
            die(f"{r['file_name']}: duplicate sample content")
        hashes.add(h)
        st = stats_struct(out, r["n_time"])
        for k in ("nan_count", "fill_count", "inf_count", "outlier_count", "float32_exact_count",
                  "rows_with_values", "rows_single_fraction"):
            if st[k] != row[k]:
                die(f"{r['file_name']}: {k} recomputed {st[k]} != index {row[k]}")
        for k in ("min", "max"):
            if st[k] != row[k]:
                die(f"{r['file_name']}: {k} recomputed {st[k]!r} != index {row[k]!r}")
        if st["inf_count"]:
            die(f"{r['file_name']}: infinite values")
        if st["nan_count"] + st["fill_count"] > MAX_MISSING_FRACTION * n:
            die(f"{r['file_name']}: NaN+fill fraction too high")
        if st["outlier_count"] > MAX_OUTLIER_FRACTION * n:
            die(f"{r['file_name']}: glitch-outlier fraction too high")
        lo, hi = row["min_excluding_fill"], row["max_excluding_fill"]
        if lo is None or lo == hi or lo < PLAUSIBLE_MIN or hi > PLAUSIBLE_MAX:
            die(f"{r['file_name']}: degenerate or implausible non-fill range {lo}..{hi}")
        if row["distinct_non_missing"] < 1000:
            die(f"{r['file_name']}: too few distinct values")
        total_bytes += len(out)
        total_values += n
        total_nan += st["nan_count"]
        total_fill += st["fill_count"]
        total_outl += st["outlier_count"]
        total_f32 += st["float32_exact_count"]
        single += st["rows_single_fraction"]
        checked += st["rows_with_values"]
    non_missing = total_values - total_nan - total_fill
    if total_f32 > 0.05 * non_missing:
        die(f"float32-exact fraction {total_f32 / non_missing:.4f} > 0.05: float64 would be a widening")
    if checked == 0 or single < 0.9 * checked:
        die(f"only {single}/{checked} profiles carry a single k/{LATTICE_DEN} fractional offset")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        die(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')}"
            f" != realized {len(rows)}/{total_bytes}")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} nan={total_nan}"
          f" fill={total_fill} outliers={total_outl} float32_exact={total_f32} single_fraction_profiles={single}/{checked}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-eml")
    p.add_argument("--eml", required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--files", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--files", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--file-name", required=True)
    p.add_argument("--header-only", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--files", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"check-eml": cmd_check_eml, "check-listing": cmd_check_listing, "check-file": cmd_check_file,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
