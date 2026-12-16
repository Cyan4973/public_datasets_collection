#!/usr/bin/env python3
"""Wind/WAVES TNR Level-2 (wi_l2_wav_tnr): calibrated voltage PSD, float64.

Subcommands
  check-license HTML          NASA Science Data license page must state CC0.
  etag FILE ETAG              exit 0 iff the MD5 of FILE equals the (single-
                              part) S3 ETag.
  validate --file F --date D  structural + identity check of one daily CDF.
  build --downloads DIR --recipe-dir DIR --data-root DIR
                              emit samples + index from local files only.

Data facts relied on (checked per file, fatal otherwise): uncompressed CDF
v3, data encoding 6 (IBMPC, little-endian), Logical_source WI_L2_WAV_TNR,
Data_version equal to the file-name version, the two MODS entries of the 2025
NASA/GSFC reprocessing; PSD_V2 is CDF_DOUBLE [96], record-varying,
GZIP-compressed, UNITS V^2/Hz, FILLVAL -1e31, VALIDMIN 0, VALIDMAX 1,
DEPEND_0 Epoch, DEPEND_1 FREQUENCY, one record per Epoch (CDF_TIME_TT2000)
record; MODE/ANT/ANT_A/ANT_B are CDF_INT2 scalars per record; FREQUENCY is a
non-record-varying CDF_DOUBLE [96] grid (4087.6 Hz .. 250.5 kHz, ratio
1.0443) byte-identical in every file (pinned SHA-256).

Day gates (a failing day is skipped and recorded, never mixed in):
  * every record MODE == 2 (32-channel TNRA) and ANT_A == 1 (TNRA on the Ex
    dipole). ANT and ANT_B (the TNRB dipole, unused in MODE 2) are recorded
    only;
  * Epoch strictly increasing and at least 95 % of consecutive intervals in
    [4.405, 4.425] s (the standard TNR cadence; excludes 2.2 s days);
  * at least 95 % of the records valid (record policy below).
Record policy: a spectrum (record) is kept only if all 96 values are finite
and lie in (0, VALIDMAX=1]; this rejects FILLVAL -1e31, zeros, negatives,
NaN/inf. Kept records are copied byte-for-byte (already little-endian).
Width: every stored value is fl(double(float32 f) * 1e-12) (the 2025 GSFC
writer scaled float32 uV^2/Hz into CDF_DOUBLE V^2/Hz); build counts this and
plain float32-exactness over every value into the index (width_counts).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "spdf_wind_waves_tnr_l2_psd_f64"
SERIES = "tnr_psd_v2_f64"
NCH = 96
COUNT = 33
SOURCES_SHA256 = "351aa2b1f907ff1cf32f6ee5160981e59695450002fae8fe135e71daefcf2470"
FREQ_SHA256 = "e4d49d14d3f9e0359a327aa40f7af7ad8365303662be7d19e731adaf5b4c6d58"
FILLVAL = -1e31
VALIDMAX = 1.0
MODE_OK, ANT_A_OK = 2, 1
CADENCE_NS = (4_405_000_000, 4_425_000_000)
MIN_CADENCE_FRACTION = 0.95
MIN_VALID_FRACTION = 0.95
MODS = [
    "2025-09-09: Coded by Vratislav Krupar (vratislav.krupar@nasa.gov)",
    "2025-11-14: Updated for ISTP: MODE/ANT FORMAT & FORM_PTR; FREQ_LABEL in Hz; Parents attribute.",
]
RULES_PREFIX = "Data provided are publicly available."
SOURCE_HEADER = ["date", "version", "key", "size_bytes", "s3_etag", "last_modified"]


class RecipeError(RuntimeError):
    pass


def fail(msg: str):
    raise RecipeError(msg)


# --------------------------------------------------------------- integrity
def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_sources(recipe_dir: Path, pinned: str | None = SOURCES_SHA256) -> list[dict]:
    path = recipe_dir / "sources.tsv"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if pinned is not None and digest != pinned:
        fail(f"sources.tsv SHA-256 {digest} != pinned {pinned}")
    lines = path.read_text().splitlines()
    if lines[0].split("\t") != SOURCE_HEADER:
        fail(f"sources.tsv header {lines[0]!r}")
    rows = []
    for line in lines[1:]:
        row = dict(zip(SOURCE_HEADER, line.split("\t")))
        row["size_bytes"] = int(row["size_bytes"])
        if not re.fullmatch(r"\d{8}", row["date"]) or not re.fullmatch(r"v\d{2}", row["version"]):
            fail(f"sources.tsv row {line!r}")
        want = f"spdf/cdaweb/data/wind/waves/tnr_l2/{row['date'][:4]}/wi_l2_wav_tnr_{row['date']}_{row['version']}.cdf"
        if row["key"] != want or not re.fullmatch(r"[0-9a-f]{32}", row["s3_etag"]):
            fail(f"sources.tsv row {row['date']}: key/etag")
        rows.append(row)
    if len(rows) != COUNT or len({r["date"] for r in rows}) != COUNT:
        fail(f"sources.tsv must list {COUNT} distinct days")
    return rows


def local_name(row: dict) -> str:
    return row["key"].rsplit("/", 1)[1]


# --------------------------------------------------------------- semantics
def open_day(raw: bytes, date: str, version: str) -> cdf3.CDF:
    if raw[:8] != bytes.fromhex("cdf300010000ffff"):
        fail(f"{date}: not an uncompressed CDF v3 file")
    cdf = cdf3.CDF(raw)
    if cdf.encoding != 6 or cdf.byte_order != "<":
        fail(f"{date}: data encoding {cdf.encoding}, expected 6 (IBMPC)")
    ga = cdf.global_attributes
    checks = [
        (ga.get("Logical_file_id") == [f"wi_l2_wav_tnr_{date}_{version}"], "Logical_file_id"),
        (ga.get("Logical_source") == ["WI_L2_WAV_TNR"], "Logical_source"),
        (ga.get("Descriptor") == ["wav_tnr"], "Descriptor"),
        (ga.get("Data_type") == ["L2>Level 2"], "Data_type"),
        (ga.get("Source_name") == ["WIND>Wind Interplanetary Plasma Laboratory"], "Source_name"),
        (ga.get("Data_version") == [version[1:]], "Data_version"),
        (ga.get("Generated_by") == ["NASA/GSFC"], "Generated_by"),
        (ga.get("MODS") == MODS, "MODS"),
        (len(ga.get("Rules_of_use", [])) == 1 and ga["Rules_of_use"][0].startswith(RULES_PREFIX), "Rules_of_use"),
    ]
    for ok, what in checks:
        if not ok:
            fail(f"{date}: global attribute {what} unexpected: {ga.get(what)}")
    epoch = cdf.variables.get("Epoch")
    if epoch is None or epoch.data_type != 33 or epoch.dims or not epoch.record_varies:
        fail(f"{date}: Epoch is not a record-varying scalar CDF_TIME_TT2000")
    var = cdf.variables.get("PSD_V2")
    if var is None:
        fail(f"{date}: PSD_V2 missing")
    a = var.attributes
    checks = [
        (var.data_type == 45, "data type"),
        (var.dims == [NCH] and var.dim_varys == [-1], "dims"),
        (var.record_varies and var.compressed, "record variance / compression"),
        (var.max_rec == epoch.max_rec, "record count vs Epoch"),
        (a.get("UNITS") == "V^2/Hz", "UNITS"),
        (a.get("FILLVAL") == FILLVAL, "FILLVAL"),
        (a.get("VALIDMIN") == 0.0 and a.get("VALIDMAX") == VALIDMAX, "VALIDMIN/MAX"),
        (a.get("DEPEND_0") == "Epoch" and a.get("DEPEND_1") == "FREQUENCY", "DEPEND"),
    ]
    for ok, what in checks:
        if not ok:
            fail(f"{date}: PSD_V2 {what} unexpected ({var}, {a})")
    for name in ("MODE", "ANT", "ANT_A", "ANT_B"):
        v = cdf.variables.get(name)
        if v is None or v.data_type != 2 or v.dims or v.max_rec != epoch.max_rec:
            fail(f"{date}: {name} layout")
    freq = cdf.variables.get("FREQUENCY")
    if freq is None or freq.data_type != 45 or freq.dims != [NCH] or freq.record_varies or freq.max_rec != 0:
        fail(f"{date}: FREQUENCY layout")
    return cdf


def int16s(cdf: cdf3.CDF, name: str) -> tuple:
    raw, _ = cdf.read_records(name)
    return struct.unpack(f"<{len(raw) // 2}h", raw)


def decode_day(raw: bytes, date: str, version: str, freq_sha: str = FREQ_SHA256) -> dict:
    """Decode one daily file; return gates, counts and the LE bytes of kept records."""
    if sys.byteorder != "little":
        fail("this builder requires a little-endian host")
    cdf = open_day(raw, date, version)
    freq_raw, _ = cdf.read_records("FREQUENCY")
    if hashlib.sha256(freq_raw).hexdigest() != freq_sha:
        fail(f"{date}: FREQUENCY grid differs from the pinned grid")
    n = cdf.variables["Epoch"].max_rec + 1
    ep_raw, _ = cdf.read_records("Epoch")
    epochs = struct.unpack(f"<{n}q", ep_raw)
    psd_raw, pstats = cdf.read_records("PSD_V2")
    if len(psd_raw) != n * NCH * 8:
        fail(f"{date}: PSD_V2 decoded {len(psd_raw)} bytes for {n} records")
    codes = {name: int16s(cdf, name) for name in ("MODE", "ANT", "ANT_A", "ANT_B")}
    for name, vals in codes.items():
        if len(vals) != n:
            fail(f"{date}: {name} has {len(vals)} records, Epoch {n}")
    counts = {name: {str(k): vals.count(k) for k in sorted(set(vals))} for name, vals in codes.items()}
    intervals = [epochs[i + 1] - epochs[i] for i in range(n - 1)]
    monotonic = all(d > 0 for d in intervals)
    cad = sum(1 for d in intervals if CADENCE_NS[0] <= d <= CADENCE_NS[1]) / max(1, len(intervals))
    vals = struct.unpack(f"<{n * NCH}d", psd_raw)
    valid = []
    fill = zero = other = 0
    for r in range(n):
        ok = True
        for x in vals[r * NCH:(r + 1) * NCH]:
            if 0.0 < x <= VALIDMAX:
                continue
            ok = False
            if x == FILLVAL:
                fill += 1
            elif x == 0.0:
                zero += 1
            else:
                other += 1
        valid.append(ok)
    kept = sum(valid)
    reasons = []
    if set(codes["MODE"]) != {MODE_OK}:
        reasons.append(f"MODE {counts['MODE']}")
    if set(codes["ANT_A"]) != {ANT_A_OK}:
        reasons.append(f"ANT_A {counts['ANT_A']}")
    if not monotonic:
        reasons.append("Epoch not strictly increasing")
    if cad < MIN_CADENCE_FRACTION:
        reasons.append(f"cadence fraction {cad:.4f}")
    if kept < MIN_VALID_FRACTION * n:
        reasons.append(f"valid records {kept}/{n}")
    out = {
        "date": date,
        "version": version,
        "records": n,
        "kept_records": kept,
        "dropped_records": n - kept,
        "fill_values": fill,
        "zero_values": zero,
        "other_invalid_values": other,
        "cadence_fraction": round(cad, 6),
        "code_counts": counts,
        "cvvr_blocks": pstats["cvvr_blocks"],
        "skip_reasons": reasons,
        "skipped_day": bool(reasons),
        "data": b"",
    }
    if reasons:
        return out
    if kept == n:
        out["data"] = psd_raw
    else:
        out["data"] = b"".join(psd_raw[r * NCH * 8:(r + 1) * NCH * 8] for r in range(n) if valid[r])
    return out


def sample_stats(data: bytes) -> dict:
    n = len(data) // 8
    vals = struct.unpack(f"<{n}d", data)
    counts: dict[float, int] = {}
    for x in vals:
        counts[x] = counts.get(x, 0) + 1
    top_count = max(counts.values())
    f32_exact, f32_scaled_exact = width_counts(vals)
    return {
        "min": min(vals),
        "max": max(vals),
        "distinct_values": len(counts),
        "top_value_fraction": top_count / n,
        "records": n // NCH,
        "float32_exact_values": f32_exact,
        "float32_x_1e12_exact_values": f32_scaled_exact,
    }


def width_counts(vals: tuple) -> tuple[int, int]:
    """Over EVERY value x: (#x exactly representable as float32,
    #x == fl(double(float32(x * 1e12)) * 1e-12)). Values are in (0, 1], so
    x * 1e12 <= 1e12 never overflows float32. struct 'f' rounds to nearest."""
    n = len(vals)
    as_f32 = struct.unpack(f"<{n}f", struct.pack(f"<{n}f", *vals))
    exact = sum(1 for x, f in zip(vals, as_f32) if f == x)
    scaled = struct.unpack(f"<{n}f", struct.pack(f"<{n}f", *[x * 1e12 for x in vals]))
    scaled_exact = sum(1 for x, f in zip(vals, scaled) if f * 1e-12 == x)
    return exact, scaled_exact


# --------------------------------------------------------------- commands
def cmd_check_license(path: Path) -> None:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", path.read_text(errors="replace")))
    needles = ["data that is provided from a NASA-led mission",
               "are licensed as Creative Commons Zero",
               "There are no restrictions on the usage of these data"]
    for n in needles:
        if n not in text:
            fail(f"license page lacks {n!r}")
    print("license ok: NASA Science Data license page states CC0 for NASA-led mission data")


def cmd_validate(path: Path, date: str, version: str) -> None:
    raw = path.read_bytes()
    cdf = open_day(raw, date, version)
    freq_raw, _ = cdf.read_records("FREQUENCY")
    if hashlib.sha256(freq_raw).hexdigest() != FREQ_SHA256:
        fail(f"{date}: FREQUENCY grid differs from the pinned grid")
    n = cdf.variables["Epoch"].max_rec + 1
    psd_raw, stats = cdf.read_records("PSD_V2")  # inflates every CVVR
    if len(psd_raw) != n * NCH * 8:
        fail(f"{date}: PSD_V2 size")
    for name in ("MODE", "ANT", "ANT_A", "ANT_B"):
        if len(int16s(cdf, name)) != n:
            fail(f"{date}: {name} size")
    if not 15000 <= n <= 25000:
        fail(f"{date}: {n} records is not a 4.4 s TNR day")
    print(f"validated {date} {version}: {n} records, {stats['cvvr_blocks']} CVVRs")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    sdir = data_root / "samples" / DATASET_ID / SERIES
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sdir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.f64"):
        old.unlink()
    index_rows = []
    day_stats = []
    for row in rows:
        path = downloads / "days" / local_name(row)
        if not path.is_file() or path.stat().st_size != row["size_bytes"]:
            fail(f"missing or wrong-size local file {path}")
        res = decode_day(path.read_bytes(), row["date"], row["version"])
        data = res.pop("data")
        day_stats.append(res)
        print(f"{row['date']} {row['version']}: records={res['records']} kept={res['kept_records']} "
              f"cadence={res['cadence_fraction']} codes={res['code_counts']}"
              f"{' SKIPPED ' + '; '.join(res['skip_reasons']) if res['skipped_day'] else ''}")
        if res["skipped_day"]:
            continue
        rel = f"samples/{DATASET_ID}/{SERIES}/{row['date']}.f64"
        (data_root / rel).write_bytes(data)
        st = sample_stats(data)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(data) // 8,
            "float_format": "ieee754",
            "date": row["date"],
            "sample_shape": [st["records"], NCH],
            "source_key": row["key"],
            "source_version": row["version"],
            "source_s3_etag": row["s3_etag"],
            "source_variable": "PSD_V2",
            "units": "V^2/Hz",
            "source_records": res["records"],
            "kept_records": res["kept_records"],
            "dropped_records": res["dropped_records"],
            "cadence_fraction": res["cadence_fraction"],
            "ant_b_counts": res["code_counts"]["ANT_B"],
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "top_value_fraction": round(st["top_value_fraction"], 6),
            "float32_exact_values": st["float32_exact_values"],
            "float32_x_1e12_exact_values": st["float32_x_1e12_exact_values"],
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    n_values = sum(r["value_count"] for r in index_rows)
    f32_total = sum(r["float32_exact_values"] for r in index_rows)
    f32s_total = sum(r["float32_x_1e12_exact_values"] for r in index_rows)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {"frequency_grid_sha256": FREQ_SHA256,
         "emitted_values": n_values,
         "float32_exact_values": f32_total,
         "float32_x_1e12_exact_values": f32s_total,
         "days": day_stats}, indent=1) + "\n")
    print(f"built {len(index_rows)} samples, {total} bytes, {n_values} values; "
          f"skipped days {[d['date'] for d in day_stats if d['skipped_day']]}")
    print(f"width: float32-exact values {f32_total}/{n_values}; "
          f"fl(float32(x*1e12)*1e-12) == x for {f32s_total}/{n_values}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("html")
    e = sub.add_parser("etag")
    e.add_argument("file")
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--date", required=True)
    v.add_argument("--version", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(Path(a.html))
        elif a.cmd == "etag":
            return 0 if md5_file(Path(a.file)) == a.etag else 1
        elif a.cmd == "validate":
            cmd_validate(Path(a.file), a.date, a.version)
        elif a.cmd == "build":
            cmd_build(Path(a.downloads), Path(a.recipe_dir), Path(a.data_root))
    except (RecipeError, cdf3.CDFError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
