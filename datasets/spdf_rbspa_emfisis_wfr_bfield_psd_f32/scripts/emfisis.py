#!/usr/bin/env python3
"""RBSP-A EMFISIS WFR L2 spectral-matrix-diagonal: search-coil magnetic PSD.

Subcommands
  check-license HTML          NASA Science Data license page must state CC0.
  check-datacite JSON         parent DOI 10.48322/be1v-n754 must say cc0-1.0.
  etag FILE ETAG              exit 0 iff FILE matches the S3 ETag (single MD5
                              or multipart MD5-of-8-MiB-part-MD5s "-N").
  validate --file F --date D  semantic check of one downloaded daily CDF.
  build --downloads DIR --recipe-dir DIR --data-root DIR
                              emit samples + index from local files only.

Data facts relied on (checked per file, fatal otherwise): CDF v3, data
encoding 1 (NETWORK, big-endian), uncompressed file, Data_version 1.6.4;
BuBu/BvBv/BwBw are CDF_REAL4 [65], record-varying, GZIP-compressed,
UNITS nT^2/Hz, FILLVAL -1e31, VALIDMIN 1e-30, VALIDMAX 1e31 (float32), with
one record per Epoch (CDF_TIME_TT2000) record; WFR_frequencies is a
non-record-varying REAL4 [65] grid 2.136 Hz .. 11.24 kHz identical in every
file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "spdf_rbspa_emfisis_wfr_bfield_psd_f32"
AXES = (("BuBu", "bubu_f32"), ("BvBv", "bvbv_f32"), ("BwBw", "bwbw_f32"))
NBINS = 65
VERSION = "1.6.4"
SOURCES_SHA256 = "dd9b05fdde50d9730163e6c0ba5752e7724b195e4b2bb9f56baf54e09c941a01"
F32 = lambda x: struct.unpack("<f", struct.pack("<f", x))[0]  # noqa: E731
FILLVAL = F32(-1e31)
VALIDMIN = F32(1e-30)
VALIDMAX = F32(1e31)
MIN_KEPT_FRACTION = 0.5  # a day whose valid records are fewer than this is dropped
PART_SIZE = 8 * 1024 * 1024


class RecipeError(RuntimeError):
    pass


def fail(msg: str):
    raise RecipeError(msg)


# --------------------------------------------------------------- integrity
def s3_etag(path: Path, parts_expected: int | None) -> str:
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if parts_expected is None:
            h = hashlib.md5()
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
            return h.hexdigest()
        digests = []
        while True:
            block = fh.read(PART_SIZE)
            if not block:
                break
            digests.append(hashlib.md5(block).digest())
    if len(digests) != parts_expected or size == 0:
        return f"parts={len(digests)}"
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def etag_matches(path: Path, etag: str) -> bool:
    m = re.fullmatch(r"([0-9a-f]{32})(?:-(\d+))?", etag)
    if not m:
        fail(f"malformed ETag {etag}")
    parts = int(m.group(2)) if m.group(2) else None
    return s3_etag(path, parts) == etag


def load_sources(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "sources.tsv"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != SOURCES_SHA256:
        fail(f"sources.tsv SHA-256 {digest} != pinned {SOURCES_SHA256}")
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    if header != ["date", "version", "key", "size_bytes", "s3_etag", "last_modified"]:
        fail(f"sources.tsv header {header}")
    rows = []
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t")))
        row["size_bytes"] = int(row["size_bytes"])
        if row["version"] != "v" + VERSION:
            fail(f"sources.tsv row {row['date']} has version {row['version']}")
        rows.append(row)
    if len(rows) != 40 or len({r["date"] for r in rows}) != 40:
        fail("sources.tsv must list 40 distinct days")
    return rows


def local_name(row: dict) -> str:
    return row["key"].rsplit("/", 1)[1]


# --------------------------------------------------------------- semantics
def open_day(raw: bytes, date: str) -> cdf3.CDF:
    if raw[:8] != bytes.fromhex("cdf300010000ffff"):
        fail(f"{date}: not an uncompressed CDF v3 file")
    cdf = cdf3.CDF(raw)
    if cdf.encoding != 1 or cdf.byte_order != ">":
        fail(f"{date}: data encoding {cdf.encoding}, expected 1 (NETWORK)")
    ga = cdf.global_attributes
    want_id = f"rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_{date}_v{VERSION}.cdf"
    if [s.lower() for s in ga.get("Logical_file_id", [])] != [want_id]:
        fail(f"{date}: Logical_file_id {ga.get('Logical_file_id')}")
    if ga.get("Data_version") != [VERSION]:
        fail(f"{date}: Data_version {ga.get('Data_version')}")
    if ga.get("Source_name") != ["RBSPA>Radiation Belt Storm Probes A"]:
        fail(f"{date}: Source_name {ga.get('Source_name')}")
    if ga.get("Data_type") != ["L2>Level 2 Data"]:
        fail(f"{date}: Data_type {ga.get('Data_type')}")
    if ga.get("RBSP_dataType") != ["WFRspectralMatrix"]:
        fail(f"{date}: RBSP_dataType {ga.get('RBSP_dataType')}")
    if not any("wfr_spectra_calibrator.pro" in s for s in ga.get("Software_used", [])):
        fail(f"{date}: Software_used {ga.get('Software_used')}")
    epoch = cdf.variables.get("Epoch")
    if epoch is None or epoch.data_type != 33 or epoch.dims:
        fail(f"{date}: Epoch is not a scalar CDF_TIME_TT2000")
    for name, _series in AXES:
        var = cdf.variables.get(name)
        if var is None:
            fail(f"{date}: variable {name} missing")
        a = var.attributes
        checks = [
            (var.data_type == 21, "data type"),
            (var.dims == [NBINS], "dims"),
            (var.record_varies and var.compressed, "record variance / compression"),
            (var.max_rec == epoch.max_rec, "record count vs Epoch"),
            (a.get("UNITS") == "nT^2/Hz", "UNITS"),
            (a.get("FILLVAL") == FILLVAL, "FILLVAL"),
            (a.get("VALIDMIN") == VALIDMIN, "VALIDMIN"),
            (a.get("VALIDMAX") == VALIDMAX, "VALIDMAX"),
            (a.get("DEPEND_0") == "Epoch" and a.get("DEPEND_1") == "WFR_frequencies", "DEPEND"),
        ]
        for ok, what in checks:
            if not ok:
                fail(f"{date}: {name} {what} unexpected ({var}, {a})")
    freq = cdf.variables.get("WFR_frequencies")
    if freq is None or freq.data_type != 21 or freq.dims != [NBINS] or freq.max_rec != 0:
        fail(f"{date}: WFR_frequencies layout")
    return cdf


def frequency_grid(cdf: cdf3.CDF) -> tuple[bytes, tuple]:
    raw, _ = cdf.read_records("WFR_frequencies")
    values = struct.unpack(f">{NBINS}f", raw)
    if not (2.0 < values[0] < 2.2 and 11000 < values[-1] < 11500
            and all(values[i] < values[i + 1] for i in range(NBINS - 1))):
        fail(f"WFR_frequencies grid unexpected: {values[0]} .. {values[-1]}")
    return raw, values


def be_to_le_f32(raw_be: bytes) -> array:
    arr = array("f")
    if arr.itemsize != 4:
        fail("platform float is not 4 bytes")
    arr.frombytes(raw_be)
    if sys.byteorder == "little":
        arr.byteswap()
    return arr  # native == little-endian on the supported platforms


def decode_day(raw: bytes, date: str) -> dict:
    """Decode one daily file; return per-axis LE bytes of the kept records.

    Missing-value policy: a record (one 6 s spectrum time) is kept only if
    all 65 values of all three axes lie in [VALIDMIN, VALIDMAX] (this rejects
    FILLVAL -1e31, NaN/inf, zeros and negatives). If fewer than
    MIN_KEPT_FRACTION of the day's records are valid, the day is dropped.
    """
    if sys.byteorder != "little":
        fail("this builder requires a little-endian host")
    cdf = open_day(raw, date)
    freq_raw, _ = frequency_grid(cdf)
    n_rec = cdf.variables["Epoch"].max_rec + 1
    axes = {}
    for name, _series in AXES:
        rec_raw, _ = cdf.read_records(name)
        if len(rec_raw) != n_rec * NBINS * 4:
            fail(f"{date}: {name} decoded {len(rec_raw)} bytes for {n_rec} records")
        axes[name] = be_to_le_f32(rec_raw)
    valid = []
    fill_values = 0
    other_invalid = 0
    for name, _series in AXES:
        arr = axes[name]
        for x in arr:
            if x == FILLVAL:
                fill_values += 1
            elif not (VALIDMIN <= x <= VALIDMAX):
                other_invalid += 1
    for r in range(n_rec):
        lo, hi = r * NBINS, (r + 1) * NBINS
        ok = True
        for name, _series in AXES:
            for x in axes[name][lo:hi]:
                if not (VALIDMIN <= x <= VALIDMAX):
                    ok = False
                    break
            if not ok:
                break
        valid.append(ok)
    kept = sum(valid)
    out = {
        "date": date,
        "records": n_rec,
        "kept_records": kept,
        "dropped_records": n_rec - kept,
        "fill_values": fill_values,
        "other_invalid_values": other_invalid,
        "frequency_grid_sha256": hashlib.sha256(freq_raw).hexdigest(),
        "dropped_day": kept < MIN_KEPT_FRACTION * n_rec,
        "axes": {},
    }
    if out["dropped_day"]:
        return out
    for name, series in AXES:
        arr = axes[name]
        if kept == n_rec:
            kept_arr = arr
        else:
            kept_arr = array("f")
            for r in range(n_rec):
                if valid[r]:
                    kept_arr.extend(arr[r * NBINS:(r + 1) * NBINS])
        out["axes"][name] = kept_arr.tobytes()
    return out


def sample_stats(data: bytes) -> dict:
    arr = array("f")
    arr.frombytes(data)
    if sys.byteorder != "little":
        arr.byteswap()
    counts: dict[float, int] = {}
    for x in arr:
        counts[x] = counts.get(x, 0) + 1
    top_value, top_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    n_rec = len(arr) // NBINS
    floor_hits = 0
    for b in range(NBINS):
        col = arr[b::NBINS]
        m = min(col)
        floor_hits += sum(1 for x in col if x == m)
    return {
        "min": min(arr),
        "max": max(arr),
        "distinct_values": len(counts),
        "top_value": top_value,
        "top_value_fraction": top_count / len(arr),
        "bin_floor_fraction": floor_hits / len(arr),
        "records": n_rec,
    }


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


def cmd_check_datacite(path: Path) -> None:
    attrs = json.loads(path.read_text())["data"]["attributes"]
    title = attrs["titles"][0]["title"]
    rights = [r.get("rightsIdentifier") for r in attrs.get("rightsList", [])]
    if "Van Allen Probe A" not in title or "Waveform Receiver (WFR) Cross Spectral Matrix" not in title:
        fail(f"DataCite title {title!r}")
    if "cc0-1.0" not in rights:
        fail(f"DataCite rights {rights}")
    print(f"datacite ok: {title} rights={rights}")


def cmd_validate(path: Path, date: str) -> None:
    raw = path.read_bytes()
    cdf = open_day(raw, date)
    _, freq = frequency_grid(cdf)
    n_rec = cdf.variables["Epoch"].max_rec + 1
    for name, _series in AXES:
        rec_raw, stats = cdf.read_records(name)  # inflates every CVVR
        if len(rec_raw) != n_rec * NBINS * 4:
            fail(f"{date}: {name} size")
    if not 10000 <= n_rec <= 14500:
        fail(f"{date}: {n_rec} records is not a 6 s survey day")
    print(f"validated {date}: {n_rec} records, {stats['blocks']} blocks/var, f={freq[0]:.3f}..{freq[-1]:.0f} Hz")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for _name, series in AXES:
        sdir = samples_root / series
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.f32"):
            old.unlink()
    index_rows = []
    day_stats = []
    grid = None
    for row in rows:
        path = downloads / "days" / local_name(row)
        if not path.is_file() or path.stat().st_size != row["size_bytes"]:
            fail(f"missing or wrong-size local file {path}")
        res = decode_day(path.read_bytes(), row["date"])
        if grid is None:
            grid = res["frequency_grid_sha256"]
        elif grid != res["frequency_grid_sha256"]:
            fail(f"{row['date']}: WFR_frequencies grid differs from the first day")
        summary = {k: v for k, v in res.items() if k != "axes"}
        day_stats.append(summary)
        print(f"{row['date']}: records={res['records']} kept={res['kept_records']} "
              f"fill_values={res['fill_values']} other_invalid={res['other_invalid_values']}"
              f"{' DROPPED' if res['dropped_day'] else ''}")
        if res["dropped_day"]:
            continue
        for name, series in AXES:
            data = res["axes"][name]
            rel = f"samples/{DATASET_ID}/{series}/{row['date']}.f32"
            (data_root / rel).write_bytes(data)
            st = sample_stats(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": len(data) // 4,
                "float_format": "ieee754",
                "date": row["date"],
                "sample_shape": [st["records"], NBINS],
                "source_key": row["key"],
                "source_version": row["version"],
                "source_variable": name,
                "units": "nT^2/Hz",
                "source_records": res["records"],
                "kept_records": res["kept_records"],
                "dropped_records": res["dropped_records"],
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct_values"],
                "top_value_fraction": round(st["top_value_fraction"], 6),
                "bin_floor_fraction": round(st["bin_floor_fraction"], 6),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {"frequency_grid_sha256": grid, "days": day_stats}, indent=1) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    per_series = {s: sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == s) for _n, s in AXES}
    print(f"built {len(index_rows)} samples, {total} bytes, "
          f"{sum(r['value_count'] for r in index_rows)} values; per series {per_series}; "
          f"dropped days {[d['date'] for d in day_stats if d['dropped_day']]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("html")
    sub.add_parser("check-datacite").add_argument("json")
    e = sub.add_parser("etag")
    e.add_argument("file")
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--date", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(Path(a.html))
        elif a.cmd == "check-datacite":
            cmd_check_datacite(Path(a.json))
        elif a.cmd == "etag":
            return 0 if etag_matches(Path(a.file), a.etag) else 1
        elif a.cmd == "validate":
            cmd_validate(Path(a.file), a.date)
        elif a.cmd == "build":
            cmd_build(Path(a.downloads), Path(a.recipe_dir), Path(a.data_root))
    except (RecipeError, cdf3.CDFError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
