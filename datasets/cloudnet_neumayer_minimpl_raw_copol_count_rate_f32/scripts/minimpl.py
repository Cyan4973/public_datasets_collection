#!/usr/bin/env python3
"""Select, validate, build and verify Neumayer MiniMPL co-pol count-rate samples.

Pure standard library.  One sample per pinned hourly raw Droplet/Sigma
MiniMPL ``.mpl`` file (ACTRIS Cloudnet raw-files, Neumayer Station III, AWI
MiniMPL s/n 5081): the ``channel_2`` (co-polarized) float32 count-rate array
of every 30-s profile record in the file, profile-major, written exactly as
stored (little-endian IEEE binary32).  ``channel_1`` (cross-pol) is skipped.

.mpl layout (mpl2nc 1.4.2 HEADER_MPL, Sigma MPL System Software Manual): a
file is a sequence of profile records; each record is a 163-byte packed
little-endian header followed by channel_1[number_bins] and
channel_2[number_bins] float32 arrays.

Subcommands
  select       build sources.tsv from a raw-files API listing (discover.sh)
  selftest     synthetic .mpl round trip + negative cases (both decode routes)
  check-meta   validate one /api/raw-files/<uuid> record against sources.tsv
  check-file   validate one downloaded .mpl (size, md5, full decode)
  build        decode every pinned file, write samples + index + stats
  verify       independently re-derive every sample, the index and manifest

Decode routes
  build   whole-header struct.unpack_from with the full mpl2nc field format,
          record stride from header_size + 8 * number_bins
  verify  individual fields read at fixed byte offsets from a memoryview,
          channel_2 located from number_data_bins/number_channels, profiles
          gathered into an array('f') and re-serialised
"""
from __future__ import annotations

import argparse
import array
import datetime as dt
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "cloudnet_neumayer_minimpl_raw_copol_count_rate_f32"
SERIES_ID = "neumayer_minimpl_copol_count_rate_f32"
SOURCES_SHA256 = "9e26a7b78696d37069a68e4dfb7bc12d9abfa85a4b0f55b4a307f24e83a886e0"
SOURCES_HEADER = ["slot_start", "date", "uuid", "filename", "size", "md5"]

INSTRUMENT_UUID = "f997d051-867a-43ed-a62f-c713557795c5"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.f997d051867a43ed"
SERIAL = "5081"
SITE = "neumayer"
OK_STATUS = {"uploaded", "processed"}

# Selection rule (documented in README/manifest; discover.sh runs `select`).
SLOT_FIRST = dt.date(2024, 1, 1)
SLOT_LAST = dt.date(2026, 12, 14)
SLOT_DAYS = 7
HOUR = 12
MIN_PROFILES = 60

# Record format (mpl2nc HEADER_MPL order).
HEADER_FMT = "<8H I i 6I 2f H I 2f 3H 8f 2B 2f B H B 3H B 6f h 2f"
HEADER_NAMES = (
    "unit version year month day hours minutes seconds shots_sum trigger_frequency "
    "energy_monitor temp_0 temp_1 temp_2 temp_3 temp_4 background_average "
    "background_stddev number_channels number_bins bin_time range_calibration "
    "number_data_bins scan_scenario_flags num_background_bins azimuth_angle "
    "elevation_angle compass_degrees polarization_voltage_0 polarization_voltage_1 "
    "gps_latitude gps_longitude gps_altitude ad_data_bad_flag data_file_version "
    "background_average_2 background_stddev_2 mcs_mode first_data_bin system_type "
    "sync_pulses_seen_per_second first_background_bin header_size ws_used "
    "ws_inside_temp ws_outside_temp ws_inside_humidity ws_outside_humidity "
    "ws_dewpoint ws_wind_speed ws_wind_direction ws_barometric_pressure ws_rain_rate"
).split()
HEADER_SIZE = 163
N_BINS = 2000
N_CHANNELS = 2
RECORD_SIZE = HEADER_SIZE + N_CHANNELS * N_BINS * 4  # 16,163
BIN_TIME_BITS = struct.unpack("<I", struct.pack("<f", 1e-7))[0]
# Fixed byte offsets used by the verify route (derived by hand from the table).
OFF = {"unit": 0, "year": 4, "month": 6, "day": 8, "hours": 10, "minutes": 12,
       "seconds": 14, "shots_sum": 16, "number_channels": 56, "number_bins": 58,
       "bin_time": 62, "number_data_bins": 70, "system_type": 121, "header_size": 126}

# Value policy (shared by build and verify).
VALUE_MAX = 1000.0          # counts/us; observed maxima ~45 (near-field saturation)
MIN_DISTINCT = 200           # realized min 251 (nm240429_12, far range = background only)
LATTICE_DEN = 3735.0        # empirical: every probed value is f32(k / 3735), k integer

assert struct.calcsize(HEADER_FMT) == HEADER_SIZE, struct.calcsize(HEADER_FMT)
assert len(HEADER_NAMES) == len(struct.unpack(HEADER_FMT, bytes(HEADER_SIZE)))


class RecipeError(ValueError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# ---------------------------------------------------------------- sources
def file_name_for(date: str) -> str:
    y, m, d = date.split("-")
    return f"nm{y[2:]}{m}{d}_{HOUR:02d}.mpl"


def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_pin and SOURCES_SHA256 != "__SOURCES_SHA256__":
        actual = hashlib.sha256(raw).hexdigest()
        if actual != SOURCES_SHA256:
            fail(f"sources.tsv sha256 {actual} != pinned {SOURCES_SHA256}")
    lines = raw.decode("utf-8").splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        fail(f"unexpected sources.tsv header {lines[0]!r}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        slot, date, uuid, filename, size, md5 = line.split("\t")
        if filename != file_name_for(date):
            fail(f"unexpected filename {filename} for {date}")
        size = int(size)
        if size % RECORD_SIZE or not MIN_PROFILES <= size // RECORD_SIZE <= 120:
            fail(f"{filename}: size {size} is not 60..120 records of {RECORD_SIZE} B")
        s = dt.date.fromisoformat(slot)
        d = dt.date.fromisoformat(date)
        if not 0 <= (d - s).days < SLOT_DAYS or (s - SLOT_FIRST).days % SLOT_DAYS:
            fail(f"{filename}: date {date} outside slot {slot}")
        if not re.fullmatch(r"[0-9a-f]{32}", md5):
            fail(f"{filename}: bad md5 {md5}")
        rows.append({"slot": slot, "date": date, "uuid": uuid, "filename": filename,
                     "size": size, "md5": md5, "n_profiles": size // RECORD_SIZE})
    dates = [r["date"] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates) or len({r["slot"] for r in rows}) != len(rows):
        fail("sources.tsv dates/slots must be unique and sorted")
    return rows


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_record_identity(rec: dict) -> None:
    inst = rec.get("instrument") or {}
    site = rec.get("site") or {}
    if inst.get("uuid") != INSTRUMENT_UUID or inst.get("pid") != INSTRUMENT_PID:
        fail(f"{rec.get('filename')}: instrument {inst.get('uuid')} is not {INSTRUMENT_UUID}")
    if str(inst.get("serialNumber")) != SERIAL or inst.get("instrumentId") != "minimpl":
        fail(f"{rec.get('filename')}: serial/instrumentId mismatch")
    if site.get("id") != SITE:
        fail(f"{rec.get('filename')}: site {site.get('id')} is not {SITE}")
    if rec.get("status") not in OK_STATUS:
        fail(f"{rec.get('filename')}: status {rec.get('status')!r}")


# ----------------------------------------------------------------- select
def cmd_select(args) -> int:
    listing = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    by_date: dict[str, list[dict]] = {}
    rejected = []
    for rec in listing:
        try:
            check_record_identity(rec)
        except RecipeError as exc:
            rejected.append(str(exc))
            continue
        date = rec["measurementDate"]
        if rec["filename"] != file_name_for(date):
            continue
        size = int(rec["size"])
        if size % RECORD_SIZE or size // RECORD_SIZE < MIN_PROFILES or size // RECORD_SIZE > 120:
            rejected.append(f"{rec['filename']}: size {size} not 60..120 whole records")
            continue
        by_date.setdefault(date, []).append(rec)
    dup = [d for d, v in by_date.items() if len(v) > 1]
    if dup:
        fail(f"several {HOUR:02d} UTC files on {dup}")
    rows = []
    empty = []
    slot = SLOT_FIRST
    while slot <= SLOT_LAST:
        pick = None
        for i in range(SLOT_DAYS):
            day = (slot + dt.timedelta(days=i)).isoformat()
            if day in by_date:
                pick = by_date[day][0]
                break
        if pick is None:
            empty.append(slot.isoformat())
        else:
            rows.append([slot.isoformat(), pick["measurementDate"], pick["uuid"],
                         pick["filename"], str(int(pick["size"])), pick["checksum"]])
        slot += dt.timedelta(days=SLOT_DAYS)
    text = "\t".join(SOURCES_HEADER) + "\n" + "".join("\t".join(r) + "\n" for r in rows)
    Path(args.out).write_text(text, encoding="utf-8")
    total = sum(int(r[4]) for r in rows)
    values = sum(int(r[4]) // RECORD_SIZE * N_BINS for r in rows)
    print(json.dumps({"listing_records": len(listing), "selected": len(rows), "empty_slots": empty,
                      "rejected": rejected[:20], "partial": [r[3] for r in rows if int(r[4]) != 120 * RECORD_SIZE],
                      "download_bytes": total, "primary_values": values, "primary_bytes": values * 4,
                      "sources_sha256": hashlib.sha256(text.encode()).hexdigest()}, indent=1))
    return 0


# ------------------------------------------------------- decode: build route
def decode_build(raw: bytes, row: dict) -> tuple[bytes, dict]:
    """Return (channel_2 bytes, info) using full-header unpacking."""
    if len(raw) != row["size"]:
        fail(f"{row['filename']}: {len(raw)} bytes, expected {row['size']}")
    y, m, d = (int(x) for x in row["date"].split("-"))
    pos = 0
    out = bytearray()
    times = []
    shots = set()
    bg2 = []
    while pos < len(raw):
        if pos + HEADER_SIZE > len(raw):
            fail(f"{row['filename']}: truncated header at {pos}")
        h = dict(zip(HEADER_NAMES, struct.unpack_from(HEADER_FMT, raw, pos)))
        nb = h["number_bins"]
        if (h["unit"], h["number_channels"], nb, h["number_data_bins"], h["header_size"], h["system_type"]) != \
                (int(SERIAL), N_CHANNELS, N_BINS, N_BINS, HEADER_SIZE, 1):
            fail(f"{row['filename']}: record {len(times)} config "
                 f"{(h['unit'], h['number_channels'], nb, h['number_data_bins'], h['header_size'], h['system_type'])}")
        if struct.unpack("<I", struct.pack("<f", h["bin_time"]))[0] != BIN_TIME_BITS:
            fail(f"{row['filename']}: bin_time {h['bin_time']}")
        if (h["year"], h["month"], h["day"]) != (y, m, d):
            fail(f"{row['filename']}: record date {h['year']}-{h['month']}-{h['day']} != {row['date']}")
        if h["shots_sum"] <= 0:
            fail(f"{row['filename']}: shots_sum {h['shots_sum']}")
        times.append(h["hours"] * 3600 + h["minutes"] * 60 + h["seconds"])
        shots.add(h["shots_sum"])
        bg2.append(h["background_average_2"])
        start = pos + h["header_size"] + 4 * nb
        end = start + 4 * nb
        if end > len(raw):
            fail(f"{row['filename']}: truncated channel_2 in record {len(times) - 1}")
        out += raw[start:end]
        pos = end
    if len(times) != row["n_profiles"]:
        fail(f"{row['filename']}: {len(times)} records, expected {row['n_profiles']}")
    if times[0] // 3600 != HOUR:
        fail(f"{row['filename']}: first record at hour {times[0] // 3600}")
    if any(b <= a for a, b in zip(times, times[1:])):
        fail(f"{row['filename']}: record times not strictly increasing")
    info = {"n_profiles": len(times), "first_time_s": times[0], "last_time_s": times[-1],
            "max_step_s": max((b - a for a, b in zip(times, times[1:])), default=0),
            "shots_sum": sorted(shots), "background_average_2_mean": round(math.fsum(bg2) / len(bg2), 6)}
    return bytes(out), info


# ------------------------------------------------------ decode: verify route
def decode_verify(raw: bytes, row: dict) -> bytes:
    """Independent route: fixed offsets on a memoryview, array gather."""
    mv = memoryview(raw)
    n = len(mv) // RECORD_SIZE
    if n * RECORD_SIZE != len(mv) or n != row["n_profiles"]:
        fail(f"{row['filename']}: {len(mv)} bytes is not {row['n_profiles']} records")
    want_date = tuple(int(x) for x in row["date"].split("-"))
    vals = array.array("f")
    last_t = -1
    for r in range(n):
        base = r * RECORD_SIZE

        def u16(name):
            return int.from_bytes(mv[base + OFF[name]:base + OFF[name] + 2], "little")

        def u32(name):
            return int.from_bytes(mv[base + OFF[name]:base + OFF[name] + 4], "little")

        if u16("unit") != int(SERIAL) or u16("header_size") != HEADER_SIZE or mv[base + OFF["system_type"]] != 1:
            fail(f"{row['filename']}: record {r} unit/header_size/system_type")
        nch, nbins, ndata = u16("number_channels"), u32("number_bins"), u16("number_data_bins")
        if (nch, nbins, ndata) != (N_CHANNELS, N_BINS, N_BINS) or u32("bin_time") != BIN_TIME_BITS:
            fail(f"{row['filename']}: record {r} geometry")
        if (u16("year"), u16("month"), u16("day")) != want_date or u32("shots_sum") == 0:
            fail(f"{row['filename']}: record {r} date/shots")
        t = u16("hours") * 3600 + u16("minutes") * 60 + u16("seconds")
        if t <= last_t or (r == 0 and u16("hours") != HOUR):
            fail(f"{row['filename']}: record {r} time order")
        last_t = t
        ch2 = base + HEADER_SIZE + (nch - 1) * ndata * 4  # channel index 1 of 0..nch-1
        prof = array.array("f")
        prof.frombytes(mv[ch2:ch2 + ndata * 4])
        if sys.byteorder != "little":
            prof.byteswap()
        vals.extend(prof)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals.tobytes()


# ------------------------------------------------------------------ stats
def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def sample_stats(b: bytes, n_profiles: int) -> dict:
    a = array.array("f")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    if n != n_profiles * N_BINS:
        fail(f"value count {n} != {n_profiles} x {N_BINS}")
    bad = sum(1 for v in a if not 0.0 <= v <= VALUE_MAX)  # NaN fails the comparison
    if bad:
        fail(f"{bad} values non-finite, negative or > {VALUE_MAX} counts/us")
    vmin, vmax = min(a), max(a)
    mean = math.fsum(a) / n
    var = math.fsum((v - mean) * (v - mean) for v in a) / n
    distinct = len(set(a))
    if var <= 0 or vmin == vmax:
        fail("constant sample")
    if distinct < MIN_DISTINCT:
        fail(f"only {distinct} distinct values")
    if b[:N_BINS * 4] == b[-N_BINS * 4:]:
        fail("first and last profiles identical")
    # Count-rate lattice: value == f32(k / 3735) for integer k (non-fatal, reported).
    ks = [round(v * LATTICE_DEN) for v in a]
    off_lattice = sum(1 for v, k in zip(a, ks) if f32(k / LATTICE_DEN) != v)
    kmax = max(ks)
    return {
        "value_count": n,
        "min": vmin, "max": vmax,
        "mean": round(mean, 9), "std": round(math.sqrt(var), 9),
        "zero_count": a.count(0.0),
        "distinct_values": distinct,
        "lattice_den": LATTICE_DEN,
        "off_lattice_count": off_lattice,
        "k_min": min(ks), "k_max": kmax, "k_max_bits": kmax.bit_length(),
        "frac_k_lt_256": round(sum(1 for k in ks if k < 256) / n, 6),
        "frac_k_gt_65535": round(sum(1 for k in ks if k > 65535) / n, 6),
    }


# ----------------------------------------------------------- meta / file
def cmd_check_meta(args) -> int:
    rows = {r["uuid"]: r for r in load_sources(Path(args.sources))}
    rec = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    row = rows.get(rec.get("uuid"))
    if row is None:
        fail(f"uuid {rec.get('uuid')} not pinned")
    check_record_identity(rec)
    got = (rec.get("filename"), rec.get("measurementDate"), int(rec.get("size", -1)), rec.get("checksum"))
    want = (row["filename"], row["date"], row["size"], row["md5"])
    if got != want:
        fail(f"API record {got} != pin {want}")
    if rec.get("downloadUrl") != f"https://cloudnet.fmi.fi/api/download/raw/{row['uuid']}/{row['filename']}":
        fail(f"downloadUrl {rec.get('downloadUrl')}")
    return 0


def cmd_check_file(args) -> int:
    rows = {r["filename"]: r for r in load_sources(Path(args.sources))}
    row = rows[args.name]
    path = Path(args.file)
    if path.stat().st_size != row["size"]:
        fail(f"{row['filename']}: size {path.stat().st_size} != {row['size']}")
    if md5_file(path) != row["md5"]:
        fail(f"{row['filename']}: md5 mismatch")
    decode_build(path.read_bytes(), row)
    return 0


# ------------------------------------------------------------ build/verify
def series_dir(data_root: Path) -> Path:
    return data_root / "samples" / DATASET_ID / SERIES_ID


def sample_name(row: dict) -> str:
    return row["filename"][:-4] + ".f32"


def cmd_build(args) -> int:
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    sdir = series_dir(data_root)
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for p in (sdir, idx_dir, filt_dir):
        p.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.f32"):
        old.unlink()
    index_rows = []
    hashes = {}
    for row in rows:
        src = downloads / "mpl" / row["filename"]
        raw = src.read_bytes()
        if hashlib.md5(raw).hexdigest() != row["md5"]:
            fail(f"{row['filename']}: md5 mismatch")
        b, info = decode_build(raw, row)
        st = sample_stats(b, info["n_profiles"])
        sha = hashlib.sha256(b).hexdigest()
        if sha in hashes:
            fail(f"{row['filename']} duplicates {hashes[sha]}")
        hashes[sha] = row["filename"]
        out = sdir / sample_name(row)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(b)
        os.replace(tmp, out)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 32, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 4,
            "sample_size_bytes": len(b), "value_count": st["value_count"],
            "shape": [info["n_profiles"], N_BINS],
            "source_file": row["filename"], "source_uuid": row["uuid"], "source_md5": row["md5"],
            "measurement_date": row["date"], "slot_start": row["slot"],
            "sha256": sha, **{k: v for k, v in info.items()}, **{k: v for k, v in st.items() if k != "value_count"},
        })
        print(f"{row['filename']}: {info['n_profiles']} profiles, min {st['min']:.6g} max {st['max']:.6g} "
              f"mean {st['mean']:.4g} k {st['k_min']}..{st['k_max']} off_lattice {st['off_lattice_count']} "
              f"k<256 {st['frac_k_lt_256']:.3f}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(index_rows)
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))
    check_manifest(Path(args.manifest), summary)
    return 0


def summarize(index_rows: list[dict]) -> dict:
    sizes = sorted(r["value_count"] for r in index_rows)
    return {
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(sizes),
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "partial_hours": [r["source_file"] for r in index_rows if r["n_profiles"] != 120],
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "off_lattice_total": sum(r["off_lattice_count"] for r in index_rows),
        "k_max_bits_hist": {str(b): sum(1 for r in index_rows if r["k_max_bits"] == b)
                            for b in sorted({r["k_max_bits"] for r in index_rows})},
        "samples_k_min_ge_256": sum(1 for r in index_rows if r["k_min"] >= 256),
        "median_frac_k_lt_256": sorted(r["frac_k_lt_256"] for r in index_rows)[len(index_rows) // 2],
        "shots_sum_values": sorted({s for r in index_rows for s in r["shots_sum"]}),
        "first_date": index_rows[0]["measurement_date"] if index_rows else None,
        "last_date": index_rows[-1]["measurement_date"] if index_rows else None,
    }


def check_manifest(manifest: Path, summary: dict) -> None:
    doc = tomllib.loads(manifest.read_text(encoding="utf-8"))
    series = [s for s in doc["series"] if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series entry")
    s = series[0]
    if (s.get("sample_count"), s.get("total_size_bytes")) != (summary["sample_count"], summary["total_size_bytes"]):
        fail(f"manifest sample_count/total_size_bytes {(s.get('sample_count'), s.get('total_size_bytes'))} "
             f"!= realized {(summary['sample_count'], summary['total_size_bytes'])}")
    if s.get("output_path") != f"samples/{DATASET_ID}/{SERIES_ID}/":
        fail("manifest output_path mismatch")


def cmd_verify(args) -> int:
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    sdir = series_dir(data_root)
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, expected {len(rows)}")
    present = sorted(p.name for p in sdir.iterdir())
    if present != sorted(sample_name(r) for r in rows):
        fail("sample directory contents differ from the pinned file list")
    seen = set()
    for row, ix in zip(rows, index):
        src = downloads / "mpl" / row["filename"]
        if src.stat().st_size != row["size"] or md5_file(src) != row["md5"]:
            fail(f"{row['filename']}: source size/md5 mismatch")
        expect = decode_verify(src.read_bytes(), row)
        sample = data_root / ix["sample_path"]
        if sample != sdir / sample_name(row):
            fail(f"index sample_path {ix['sample_path']} out of order or misnamed")
        got = sample.read_bytes()
        if got != expect:
            fail(f"{sample.name}: bytes differ from independent re-derivation")
        st = sample_stats(got, row["n_profiles"])
        sha = hashlib.sha256(got).hexdigest()
        if sha in seen:
            fail(f"{sample.name}: duplicate sample")
        seen.add(sha)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                "endianness": "little", "float_format": "ieee754", "element_size_bytes": 4,
                "sample_size_bytes": len(got), "value_count": len(got) // 4, "sha256": sha,
                "n_profiles": row["n_profiles"], "source_file": row["filename"], "source_md5": row["md5"]}
        want.update({k: v for k, v in st.items() if k != "value_count"})
        for k, v in want.items():
            if ix.get(k) != v:
                fail(f"{sample.name}: index {k}={ix.get(k)!r}, recomputed {v!r}")
    summary = summarize(index)
    check_manifest(Path(args.manifest), summary)
    if summary["total_values"] < 10_000 or summary["median_values"] < 1_000:
        fail("below acceptance floor")
    if summary["total_size_bytes"] > 1_000_000_000:
        fail("above 1 GB cap")
    print(json.dumps(summary, indent=1))
    print(f"verify OK: {len(index)} samples re-derived byte-exactly")
    return 0


# --------------------------------------------------------------- selftest
def _synth_record(date: tuple[int, int, int], t: int, nbins: int, c1: list[float], c2: list[float],
                  nch: int = 2, header_size: int = HEADER_SIZE) -> bytes:
    vals = {name: 0 for name in HEADER_NAMES}
    vals.update(unit=int(SERIAL), version=440, year=date[0], month=date[1], day=date[2],
                hours=t // 3600, minutes=t // 60 % 60, seconds=t % 60, shots_sum=75000,
                trigger_frequency=2500, number_channels=nch, number_bins=nbins, bin_time=1e-7,
                number_data_bins=nbins, system_type=1, header_size=header_size,
                background_average_2=0.5, data_file_version=5)
    fmt_codes = re.findall(r"(\d*)([A-Za-z])", HEADER_FMT[1:].replace(" ", ""))
    kinds = [c for cnt, c in fmt_codes for _ in range(int(cnt or 1))]
    args = [float(vals[n]) if k == "f" else int(vals[n]) for n, k in zip(HEADER_NAMES, kinds)]
    head = struct.pack(HEADER_FMT, *args)
    return head + struct.pack(f"<{nbins}f", *c1) + struct.pack(f"<{nbins}f", *c2)


def cmd_selftest(_args) -> int:
    global N_BINS, RECORD_SIZE, MIN_DISTINCT
    saved = (N_BINS, RECORD_SIZE, MIN_DISTINCT)
    try:
        N_BINS = 16
        RECORD_SIZE = HEADER_SIZE + 2 * N_BINS * 4
        MIN_DISTINCT = 10
        date = (2025, 1, 15)
        recs, want = [], array.array("f")
        for r in range(3):
            c1 = [f32((r * 100 + i) / LATTICE_DEN) for i in range(N_BINS)]           # cross-pol: must be skipped
            c2 = [f32((r * 1000 + 7 * i + 3) / LATTICE_DEN) for i in range(N_BINS)]  # co-pol: emitted
            recs.append(_synth_record(date, HOUR * 3600 + 30 * r, N_BINS, c1, c2))
            want.extend(c2)
        raw = b"".join(recs)
        row = {"filename": "nm250115_12.mpl", "date": "2025-01-15", "size": len(raw), "n_profiles": 3}
        b1, info = decode_build(raw, row)
        b2 = decode_verify(raw, row)
        if b1 != want.tobytes() or b2 != b1:
            fail("selftest: decoded channel_2 differs from synthetic truth")
        if info["n_profiles"] != 3 or info["shots_sum"] != [75000] or info["max_step_s"] != 30:
            fail(f"selftest: info {info}")
        st = sample_stats(b1, 3)
        if st["off_lattice_count"] != 0 or st["k_min"] != 3 or st["k_max"] != 2000 + 7 * (N_BINS - 1) + 3:
            fail(f"selftest: lattice stats {st}")
        # Negative cases: each must be rejected by both routes.
        bad_cases = {
            "truncated": raw[:-4],
            "wrong_date": _synth_record((2025, 1, 16), HOUR * 3600, N_BINS, [0.0] * N_BINS, [0.0] * N_BINS) + raw[RECORD_SIZE:],
            "one_channel": raw[:RECORD_SIZE] + _synth_record(date, HOUR * 3600 + 30, N_BINS, [1.0] * N_BINS, [1.0] * N_BINS, nch=1) + raw[2 * RECORD_SIZE:],
            "time_order": recs[1] + recs[0] + recs[2],
            "wrong_hour": b"".join(_synth_record(date, 13 * 3600 + 30 * r, N_BINS, [0.0] * N_BINS, [float(r)] * N_BINS) for r in range(3)),
        }
        for name, data in bad_cases.items():
            for route in (decode_build, decode_verify):
                try:
                    route(data, dict(row, size=len(data)))
                except RecipeError:
                    continue
                fail(f"selftest: {route.__name__} accepted bad case {name}")
        for name, vals in {"negative": [-1.0], "nan": [float("nan")], "constant": None}.items():
            a = array.array("f", want)
            if vals is None:
                a = array.array("f", [0.5] * len(want))
            else:
                a[5] = vals[0]
            try:
                sample_stats(a.tobytes(), 3)
            except RecipeError:
                continue
            fail(f"selftest: sample_stats accepted {name}")
        off = array.array("f", want)
        off[4] = off[4] + 1e-3
        if sample_stats(off.tobytes(), 3)["off_lattice_count"] != 1:
            fail("selftest: off-lattice value not counted")
    finally:
        N_BINS, RECORD_SIZE, MIN_DISTINCT = saved
    print("selftest OK")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--listing", required=True)
    s.add_argument("--out", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("check-meta")
    s.add_argument("--sources", required=True)
    s.add_argument("--meta", required=True)
    s = sub.add_parser("check-file")
    s.add_argument("--sources", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--file", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--sources", required=True)
        s.add_argument("--downloads", required=True)
        s.add_argument("--data-root", required=True)
        s.add_argument("--manifest", required=True)
    args = p.parse_args()
    fn = {"select": cmd_select, "selftest": cmd_selftest, "check-meta": cmd_check_meta,
          "check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[args.cmd]
    try:
        return fn(args)
    except (RecipeError, KeyError, OSError, struct.error, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
