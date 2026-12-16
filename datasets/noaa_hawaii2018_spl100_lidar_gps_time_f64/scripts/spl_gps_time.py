#!/usr/bin/env python3
"""NOAA/USGS Hawaii Island (Digital Coast 9635) Leica SPL100 per-point GPS time, float64.

Subcommands:
  etag     recompute the S3 ETag of a local file (single-part MD5 or
           multipart MD5-of-part-MD5s) and compare it with the pinned value
  inspect  header-level semantic validation of downloaded COPC tiles
           (called by download.sh; no point decoding)
  build    decode every tile with tools/laz/laszip.py and copy the 8-byte
           GPS time field (offset 22 of each 30-byte PDRF 6 record) of every
           point, in stored order, into one raw little-endian float64 sample
  verify   re-decode every tile, re-extract the field through a different
           code path, and byte-compare with the samples and the index

Pure standard library. The LAZ decoder is imported from the repository
(tools/laz/laszip.py), not copied. Tiles are decoded in parallel worker
processes; outputs are assembled in sources.tsv order, so results do not
depend on scheduling.
"""
import argparse
import array
import collections
import concurrent.futures
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib
from pathlib import Path

RECIPE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = RECIPE_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools" / "laz"))
import laszip  # noqa: E402

DATASET_ID = "noaa_hawaii2018_spl100_lidar_gps_time_f64"
SERIES_ID = "spl100_gps_time_f64"
SOURCE_BASE = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/"
KEY_PREFIX = "laz/geoid12b/9635/"
RECORD_LENGTH = 30
GPS_OFFSET = 22
EXPECTED_TILES = 26
EXPECTED_POINTS = 74_172_573
# Publisher STAC statistics are rounded to 10 significant digits, i.e. to
# 0.1 s at ~2.04e8 s; allow that rounding plus float summation noise.
STAC_MINMAX_TOL = 0.06
STAC_AVG_TOL = 0.11
# March 2018 (first SPL100 deployment, March flights) in adjusted standard
# GPS seconds (GPS seconds minus 1e9): 2018-03-01T00:00Z ~ 203,897,6xx s,
# 2018-04-01T00:00Z ~ 206,576,0xx s. Guards against wrong-epoch decodes and
# against tiles that mix in the Nov 2019 - Jan 2020 deployment.
GPS_WINDOW = (203_890_000.0, 206_580_000.0)
# Single-photon signature. The SPL100 fires at ~50.5 kHz and all beamlet
# returns of one pulse share a bit-identical timestamp, so the smallest
# positive time step in a tile is one pulse period (observed 1.979e-5 s in
# range probes of the root and deep COPC chunks). The publisher decimated
# the point cloud to ~8 pts/m2 and COPC spreads one pulse's returns over
# several octree nodes, so the equal-to-previous fraction is diluted in deep
# nodes (per-chunk 0.15-0.93 in the probe; whole tiles 0.695-0.926 in the
# 2026-12-16 build). Values per distinct timestamp stayed high (8.6-47.9 per
# tile), far above anything a linear-mode sensor (<= ~5 returns per pulse,
# typically ~1.1 values per timestamp) can produce, so the screener's
# multiplicity floor of 5 is enforced as the single-photon discriminator and
# the repeat-fraction floor is relaxed from the screener's 0.8 to 0.6.
# Realized values are reported in ingest_stats.json.
PULSE_PERIOD_RANGE = (1.95e-5, 2.01e-5)
MIN_REPEAT_FRACTION = 0.60
MIN_MULTIPLICITY = 5.0
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000
PART_SIZES_MIB = (8, 16, 5, 10, 15, 32, 64, 100)


def s3_etag(path: Path, expected: str) -> str:
    """Return the S3 ETag of path in the form of `expected` (MD5 or MD5-N)."""
    if "-" not in expected:
        h = hashlib.md5()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 22), b""):
                h.update(block)
        return h.hexdigest()
    parts = int(expected.split("-", 1)[1])
    size = path.stat().st_size
    tried = None
    for mib in PART_SIZES_MIB:
        part = mib << 20
        if math.ceil(size / part) != parts:
            continue
        digests = b""
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(part), b""):
                digests += hashlib.md5(block).digest()
        tried = f"{hashlib.md5(digests).hexdigest()}-{parts}"
        if tried == expected:
            return tried
    return tried or f"no-part-size-matches-{parts}"


def read_sources(path: Path) -> list:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            values = line.rstrip("\n").split("\t")
            values += [""] * (len(header) - len(values))
            row = dict(zip(header, values))
            row["size_bytes"] = int(row["size_bytes"])
            row["point_count"] = int(row["point_count"])
            for key in ("stac_gps_min", "stac_gps_max", "stac_gps_avg"):
                row[key] = float(row[key])
            if row.get("sha256") in ("", "-"):
                row["sha256"] = ""
            rows.append(row)
    if len(rows) != EXPECTED_TILES:
        raise SystemExit(f"sources.tsv lists {len(rows)} tiles, expected {EXPECTED_TILES}")
    if sum(r["point_count"] for r in rows) != EXPECTED_POINTS:
        raise SystemExit("sources.tsv point counts do not sum to the pinned total")
    if len({r["filename"] for r in rows}) != len(rows):
        raise SystemExit("duplicate filenames in sources.tsv")
    for r in rows:
        if (r["key"] != KEY_PREFIX + r["filename"] or not r["filename"].startswith("201803")
                or not r["filename"].endswith(".copc.laz")):
            raise SystemExit(f"unexpected key {r['key']}")
    return rows


def copc_info(hdr: dict) -> dict:
    for vlr in hdr["vlrs"]:
        if vlr["user_id"] == "copc" and vlr["record_id"] == 1:
            data = vlr["data"]
            if len(data) != 160:
                raise ValueError(f"COPC info VLR has length {len(data)}, expected 160")
            gmin, gmax = struct.unpack_from("<dd", data, 56)
            return {"gpstime_minimum": gmin, "gpstime_maximum": gmax}
    raise ValueError("COPC info VLR (copc/1) not found")


def check_header(path: Path, src: dict) -> dict:
    """Semantic header checks shared by inspect, build and verify."""
    name = src["filename"]
    hdr = laszip.read_header(str(path))
    if hdr["file_size"] != src["size_bytes"]:
        raise ValueError(f"{name}: size {hdr['file_size']} != pinned {src['size_bytes']}")
    if hdr["version"] != "1.4":
        raise ValueError(f"{name}: LAS version {hdr['version']}, expected 1.4")
    if hdr["point_format"] != 6 or not hdr["compressed"]:
        raise ValueError(f"{name}: point format raw {hdr['point_format_raw']}, expected compressed PDRF 6")
    if hdr["point_record_length"] != RECORD_LENGTH:
        raise ValueError(f"{name}: record length {hdr['point_record_length']}, expected 30 (no extra bytes)")
    ge = hdr["global_encoding"]
    if not ge & 1:
        raise ValueError(f"{name}: global_encoding {ge} lacks bit 0 (GPS time is not adjusted standard time)")
    if ge & 0b110:
        raise ValueError(f"{name}: global_encoding {ge} declares waveform data")
    if hdr["point_count"] != src["point_count"]:
        raise ValueError(f"{name}: header point count {hdr['point_count']} != STAC pc:count {src['point_count']}")
    lz = hdr["laszip"]
    items = [(it["type"], it["size"], it["version"]) for it in lz["items"]]
    if lz["compressor"] != 3 or lz["coder"] != 0 or items != [(10, 30, 3)] or not lz["variable_chunks"]:
        raise ValueError(f"{name}: LASzip layout compressor={lz['compressor']} items={items} "
                         f"chunk_size={lz['chunk_size']}, expected layered POINT14 v3 variable chunks")
    info = copc_info(hdr)
    for key in ("gpstime_minimum", "gpstime_maximum"):
        if not GPS_WINDOW[0] <= info[key] <= GPS_WINDOW[1]:
            raise ValueError(f"{name}: COPC {key} {info[key]} outside March 2018")
    return {"hdr": hdr, "copc": info, "global_encoding": ge}


def layer_checks(name: str, hdr: dict, lo: list, hi: list, by_return: list) -> None:
    """Cross-check the other decoded layers against the LAS header.

    The POINT14 v3 scanner-channel switch path of tools/laz/laszip.py is
    listed as unverified in tools/laz/README.md and these tiles use channels
    0-3; a desynchronised decoder would not reproduce the header XYZ bounds
    and points-by-return histogram exactly.
    """
    for axis in range(3):
        scale, offset = hdr["scale"][axis], hdr["offset"][axis]
        got_lo, got_hi = lo[axis] * scale + offset, hi[axis] * scale + offset
        tol = scale * 0.5 + 1e-6
        if abs(got_lo - hdr["min"][axis]) > tol or abs(got_hi - hdr["max"][axis]) > tol:
            raise ValueError(f"{name}: decoded axis {axis} bounds {got_lo}..{got_hi} != header "
                             f"{hdr['min'][axis]}..{hdr['max'][axis]}")
    expected = list(hdr["points_by_return_64"] or [])
    if sum(expected) == hdr["point_count"] and by_return[1:16] != expected[:15]:
        raise ValueError(f"{name}: decoded points-by-return {by_return[1:6]} != header {expected[:5]}")
    if by_return[0]:
        raise ValueError(f"{name}: {by_return[0]} points have return number 0")


def decode_build_path(path: Path, hdr: dict) -> tuple:
    """Build extraction: strided byte slices of each decoded chunk."""
    parts = []
    channels = set()
    chunks = 0
    lo, hi = [2**31] * 3, [-2**31 - 1] * 3
    by_return = [0] * 16
    for _, n, recs in laszip.iter_chunks(str(path), header=hdr):
        end = n * RECORD_LENGTH
        parts.append(b"".join([recs[o:o + 8] for o in range(GPS_OFFSET, end, RECORD_LENGTH)]))
        channels.update({(b >> 4) & 3 for b in recs[15::RECORD_LENGTH]})
        for axis in range(3):
            ints = array.array("i")
            ints.frombytes(b"".join([recs[o:o + 4] for o in range(4 * axis, end, RECORD_LENGTH)]))
            if sys.byteorder != "little":
                ints.byteswap()
            lo[axis], hi[axis] = min(lo[axis], min(ints)), max(hi[axis], max(ints))
        for value, cnt in collections.Counter(recs[14::RECORD_LENGTH]).items():
            by_return[value & 15] += cnt
        chunks += 1
    layer_checks(path.name, hdr, lo, hi, by_return)
    return b"".join(parts), sorted(channels), chunks


def decode_verify_path(path: Path, hdr: dict) -> bytes:
    """Verify extraction: struct.iter_unpack over whole records."""
    values = array.array("d")
    lo, hi = [2**31] * 3, [-2**31 - 1] * 3
    by_return = [0] * 16
    for _, _, recs in laszip.iter_chunks(str(path), header=hdr):
        xs, ys, zs, rets, gps = zip(*struct.iter_unpack("<iii2xB7xd", recs))
        for axis, col in enumerate((xs, ys, zs)):
            lo[axis], hi[axis] = min(lo[axis], min(col)), max(hi[axis], max(col))
        for r in rets:
            by_return[r & 15] += 1
        values.extend(gps)
    layer_checks(path.name, hdr, lo, hi, by_return)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def series_checks(name: str, raw: bytes, src: dict, info: dict) -> dict:
    """Content checks applied identically by build and verify."""
    n = len(raw) // 8
    if len(raw) % 8 or n != src["point_count"]:
        raise ValueError(f"{name}: decoded {n} values, expected header/STAC count {src['point_count']}")
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    if not all(math.isfinite(v) for v in vals):
        raise ValueError(f"{name}: non-finite GPS time")
    vmin, vmax = min(vals), max(vals)
    # COPC info VLR stores the exact gpstime extent of the file: a decoder
    # desync in the GPS-time layer would not reproduce it bit for bit.
    if vmin != info["gpstime_minimum"] or vmax != info["gpstime_maximum"]:
        raise ValueError(f"{name}: decoded GPS extent {vmin!r}..{vmax!r} != COPC info "
                         f"{info['gpstime_minimum']!r}..{info['gpstime_maximum']!r}")
    avg = math.fsum(vals) / n
    if (abs(vmin - src["stac_gps_min"]) > STAC_MINMAX_TOL or abs(vmax - src["stac_gps_max"]) > STAC_MINMAX_TOL
            or abs(avg - src["stac_gps_avg"]) > STAC_AVG_TOL):
        raise ValueError(f"{name}: GPS min/max/avg {vmin}/{vmax}/{avg} disagree with STAC "
                         f"{src['stac_gps_min']}/{src['stac_gps_max']}/{src['stac_gps_avg']}")
    distinct = len(set(raw[i:i + 8] for i in range(0, len(raw), 8)))
    if distinct < 2 or vmin == vmax:
        raise ValueError(f"{name}: constant GPS-time series")
    neg = zero = 0
    min_step = math.inf
    prev = vals[0]
    for v in vals[1:] if n > 1 else []:
        if v < prev:
            neg += 1
        elif v == prev:
            zero += 1
        elif v - prev < min_step:
            min_step = v - prev
        prev = v
    repeat_fraction = zero / (n - 1)
    multiplicity = n / distinct
    if not PULSE_PERIOD_RANGE[0] <= min_step <= PULSE_PERIOD_RANGE[1]:
        raise ValueError(f"{name}: minimum positive step {min_step!r} s is not one SPL100 pulse period")
    if repeat_fraction < MIN_REPEAT_FRACTION or multiplicity < MIN_MULTIPLICITY:
        raise ValueError(f"{name}: repeat fraction {repeat_fraction:.3f} / multiplicity {multiplicity:.2f} "
                         "lack the single-photon shared-timestamp signature")
    return {"value_count": n, "min": vmin, "max": vmax, "mean": avg, "distinct_values": distinct,
            "backward_steps": neg, "repeat_steps": zero, "repeat_fraction": round(repeat_fraction, 4),
            "multiplicity": round(multiplicity, 3), "min_positive_step": min_step}


def sample_relpath(src: dict) -> str:
    stem = src["filename"][: -len(".copc.laz")]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_gps_time_f64.bin"


def jobs_arg(value) -> int:
    if value:
        return max(1, int(value))
    return max(1, min(8, (os.cpu_count() or 1)))


def build_one(task: tuple) -> dict:
    download_dir, data_root, src = task
    path = Path(download_dir) / src["filename"]
    h = check_header(path, src)
    raw, channels, chunks = decode_build_path(path, h["hdr"])
    metrics = series_checks(src["filename"], raw, src, h["copc"])
    rel = sample_relpath(src)
    out = Path(data_root) / rel
    tmp = out.with_suffix(".bin.part")
    tmp.write_bytes(raw)
    tmp.replace(out)
    if out.stat().st_size != len(raw):
        raise ValueError(f"{rel}: output size mismatch")
    return {"src": src, "rel": rel, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "channels": channels, "chunks": chunks, "global_encoding": h["global_encoding"],
            "metrics": metrics}


def verify_one(task: tuple) -> dict:
    download_dir, data_root, src, pinned_sha = task
    name = src["filename"]
    path = Path(download_dir) / name
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pinned_sha:
        raise ValueError(f"{name}: tile SHA-256 differs from the pinned/inventory value")
    del data
    if s3_etag(path, src["s3_etag"]) != src["s3_etag"]:
        raise ValueError(f"{name}: recomputed S3 ETag differs from the pinned listing ETag")
    h = check_header(path, src)
    raw = decode_verify_path(path, h["hdr"])
    metrics = series_checks(name, raw, src, h["copc"])
    stored = (Path(data_root) / sample_relpath(src)).read_bytes()
    if stored != raw:
        raise ValueError(f"{name}: stored sample differs from the re-extracted GPS-time field")
    return {"name": name, "metrics": metrics, "size": len(stored), "sha256": hashlib.sha256(stored).hexdigest()}


def cmd_etag(args) -> int:
    got = s3_etag(Path(args.file), args.expected)
    if got != args.expected:
        print(f"ETag mismatch file={Path(args.file).name} expected={args.expected} actual={got}", file=sys.stderr)
        return 1
    return 0


def cmd_inspect(args) -> int:
    sources = read_sources(Path(args.sources))
    ges = {}
    for src in sources:
        info = check_header(Path(args.download_dir) / src["filename"], src)
        ges[info["global_encoding"]] = ges.get(info["global_encoding"], 0) + 1
    print(f"inspect ok tiles={len(sources)} points={sum(s['point_count'] for s in sources)} "
          f"global_encoding={ges}")
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    sources = read_sources(Path(args.sources))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in list(out_dir.glob("*.bin")) + list(out_dir.glob("*.part")):
        stale.unlink()
    tasks = [(args.download_dir, str(data_root), src) for src in sources]
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs_arg(args.jobs)) as pool:
        results = list(pool.map(build_one, tasks))
    rows, per_tile = [], []
    for i, res in enumerate(results, 1):
        src, metrics = res["src"], res["metrics"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": res["rel"],
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": res["size"],
            "value_count": metrics["value_count"],
            "sample_format": "raw homogeneous float64 LAS GPS-time array",
            "sample_geometry": "las_point_attribute_stream",
            "sample_rank": 1,
            "sample_shape": [metrics["value_count"]],
            "sample_axes": ["point"],
            "natural_record_kind": "copc_laz_tile",
            "source_format": "LAS 1.4 PDRF 6 (COPC, LASzip layered POINT14 v3)",
            "source_field": "GPS Time",
            "source_file": src["filename"],
            "source_url": SOURCE_BASE + src["key"],
            "source_bytes": src["size_bytes"],
            "source_s3_etag": src["s3_etag"],
            "global_encoding": res["global_encoding"],
            "scanner_channels": res["channels"],
            "copc_chunks": res["chunks"],
            "min": metrics["min"],
            "max": metrics["max"],
            "sha256": res["sha256"],
        }
        rows.append(row)
        per_tile.append({"source_file": src["filename"], "copc_chunks": res["chunks"],
                         "scanner_channels": res["channels"], **metrics})
        print(f"[{i}/{len(results)}] {src['filename']} points={metrics['value_count']} chunks={res['chunks']} "
              f"channels={res['channels']} repeat_fraction={metrics['repeat_fraction']} "
              f"multiplicity={metrics['multiplicity']} min_step={metrics['min_positive_step']:.4e} "
              f"backward_steps={metrics['backward_steps']} distinct={metrics['distinct_values']}", flush=True)
    counts = [r["value_count"] for r in rows]
    total_values, total_bytes = sum(counts), sum(r["sample_size_bytes"] for r in rows)
    median = statistics.median(counts)
    if total_values != EXPECTED_POINTS:
        raise ValueError(f"decoded {total_values} values, expected {EXPECTED_POINTS}")
    if total_values < MIN_TOTAL_VALUES or median < MIN_MEDIAN_VALUES:
        raise ValueError(f"below floor: values={total_values} median={median}")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise ValueError(f"primary bytes {total_bytes} exceed cap")
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    agg = hashlib.sha256()
    for row in rows:
        agg.update(bytes.fromhex(row["sha256"]))
    repeat_total = sum(t["repeat_steps"] for t in per_tile)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "primary_values": total_values,
        "primary_bytes": total_bytes,
        "median_sample_values": median,
        "min_sample_values": min(counts),
        "max_sample_values": max(counts),
        "samples_under_1000_values": sum(1 for c in counts if c < 1000),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "backward_steps_total": sum(t["backward_steps"] for t in per_tile),
        "repeat_steps_total": repeat_total,
        "repeat_fraction_overall": round(repeat_total / (total_values - len(rows)), 4),
        "multiplicity_overall": round(total_values / sum(t["distinct_values"] for t in per_tile), 3),
        "sha256_of_sample_sha256s": agg.hexdigest(),
        "tiles": per_tile,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
          f"min_values={min(counts)} repeat_fraction={stats['repeat_fraction_overall']} "
          f"multiplicity={stats['multiplicity_overall']} aggregate_sha256={agg.hexdigest()}")
    return 0


def pinned_sha256(sources: list, download_dir: Path) -> dict:
    """sources.tsv SHA-256 when pinned, else the download inventory's value."""
    inv = {}
    inv_path = download_dir.parent / "download_inventory.tsv"
    if inv_path.is_file():
        lines = inv_path.read_text(encoding="utf-8").splitlines()
        head = lines[0].split("\t")
        for line in lines[1:]:
            row = dict(zip(head, line.split("\t")))
            inv[row["filename"]] = row["sha256"]
    out = {}
    for src in sources:
        sha = src["sha256"] or inv.get(src["filename"], "")
        if len(sha) != 64:
            raise ValueError(f"{src['filename']}: no SHA-256 in sources.tsv or download_inventory.tsv")
        if src["sha256"] and inv.get(src["filename"]) not in (None, src["sha256"]):
            raise ValueError(f"{src['filename']}: download inventory SHA-256 differs from sources.tsv")
        out[src["filename"]] = sha
    return out


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads((RECIPE_DIR / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise ValueError("manifest must declare exactly one primary series " + SERIES_ID)
    if len(manifest["series"]) != 1:
        raise ValueError("manifest declares series other than " + SERIES_ID)
    series = series[0]
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_file = {r["source_file"]: r for r in rows}
    if len(rows) != len(sources) or set(by_file) != {s["filename"] for s in sources}:
        raise ValueError(f"index has {len(rows)} rows; expected one per pinned tile ({len(sources)})")
    if [r["source_file"] for r in rows] != [s["filename"] for s in sources]:
        raise ValueError("index rows are not in sources.tsv order")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    expected_names = sorted(Path(sample_relpath(s)).name for s in sources)
    if on_disk != expected_names:
        raise ValueError("sample directory content differs from the pinned tile list")
    shas = pinned_sha256(sources, download_dir)
    tasks = [(str(download_dir), str(data_root), src, shas[src["filename"]]) for src in sources]
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs_arg(args.jobs)) as pool:
        results = list(pool.map(verify_one, tasks))
    total_values = total_bytes = 0
    counts = []
    for i, (src, res) in enumerate(zip(sources, results), 1):
        name = src["filename"]
        row = by_file[name]
        metrics = res["metrics"]
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_relpath(src),
                  "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                  "element_size_bytes": 8, "role": "primary", "natural_record_kind": "copc_laz_tile",
                  "source_field": "GPS Time"}
        for key, value in expect.items():
            if row.get(key) != value:
                raise ValueError(f"{name}: index {key}={row.get(key)!r}, expected {value!r}")
        if row["value_count"] != metrics["value_count"] or row["sample_size_bytes"] != res["size"]:
            raise ValueError(f"{name}: index counts disagree with the sample")
        if res["size"] != 8 * metrics["value_count"]:
            raise ValueError(f"{name}: sample size is not 8 bytes per value")
        if row["sha256"] != res["sha256"]:
            raise ValueError(f"{name}: sample sha256 mismatch")
        if row["min"] != metrics["min"] or row["max"] != metrics["max"]:
            raise ValueError(f"{name}: index min/max disagree with stored float64 values")
        total_values += metrics["value_count"]
        total_bytes += res["size"]
        counts.append(metrics["value_count"])
        print(f"[{i}/{len(sources)}] verified {name} values={metrics['value_count']} "
              f"repeat_fraction={metrics['repeat_fraction']} multiplicity={metrics['multiplicity']}", flush=True)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise ValueError(f"manifest sample_count/total_size_bytes {series['sample_count']}/"
                         f"{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    median = statistics.median(counts)
    if (total_values != EXPECTED_POINTS or total_values < MIN_TOTAL_VALUES or median < MIN_MEDIAN_VALUES
            or total_bytes > MAX_PRIMARY_BYTES):
        raise ValueError(f"floor/cap failure values={total_values} median={median} bytes={total_bytes}")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("etag")
    p.add_argument("file")
    p.add_argument("expected")
    for name in ("inspect", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", default=str(RECIPE_DIR / "sources.tsv"))
        p.add_argument("--download-dir", required=True)
        if name != "inspect":
            p.add_argument("--data-root", required=True)
            p.add_argument("--jobs", default=os.environ.get("JOBS", ""))
    args = parser.parse_args()
    return {"etag": cmd_etag, "inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
