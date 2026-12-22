#!/usr/bin/env python3
"""EGS Collab Experiment 2 Silixa iDAS raw int16 recipe: validate, build, verify.

Subcommands:
  check-download FILE SIZE ETAG   validate one downloaded TDMS (S3 multipart
                                  ETag with 8 MiB parts, TDMS layout, iDAS
                                  configuration); print its SHA-256
  build                           emit one int16 sample per TDMS file
  verify                          independently re-derive and check outputs
"""

from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import operator
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tdms_reader as tdms  # noqa: E402

DATASET_ID = "gdr_egs_collab_exp2_silixa_idas_raw_i16"
SERIES_ID = "idas_differential_i16"
BASE_URL = "https://gdr-data-lake.s3.amazonaws.com/"
FULL_SIZE = 28_853_248
PART_SIZE = 8 * 1024 * 1024
CHANNELS = 960
TIME_STEPS = 15_000
EXPECTED_FILES = 30
SAMPLE_BYTES = CHANNELS * TIME_STEPS * 2

# Root properties that define the single acquisition regime. Every file must
# match exactly; any drift is fatal instead of silently mixing regimes.
EXPECTED_ROOT = {
    "SamplingFrequency[Hz]": 500.0,
    "MeasureLength[m]": 960,
    "GaugeLength": 10.0,
    "SpatialResolution[m]": 1.0,
    "Acoustic Output": "Differential",
    "Unit Calibration (nm)": 116.0,
    "Norm Offset": -7500,
    "Receiver Gain": "73;73;73\r\n",
    "Time Decimation": 20,
    "Precise Sampling Frequency (Hz)": 10000.0,
    "Start Distance (m)": -215.63041733551287,
    "Normalization": True,
    "Zone Type": "Single-Zone",
    "iDASVersion": "2.6.1.4",
}
CHANNEL_PATHS = [f"/'Measurement'/'{k}'" for k in range(CHANNELS)]


def fail(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def multipart_etag(path: Path) -> str:
    digests = []
    with path.open("rb") as fh:
        while True:
            block = fh.read(PART_SIZE)
            if not block:
                break
            digests.append(hashlib.md5(block).digest())
    if len(digests) == 1:
        return digests[0].hex()
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def validate_tdms(path: Path) -> dict:
    """Parse every segment and enforce the single iDAS regime.

    Returns {raw_regions: [(start, size)], time_steps, root_props, segments}.
    """
    size = path.stat().st_size
    with path.open("rb") as fh:
        try:
            segments = tdms.parse_file(fh, size)
        except tdms.TdmsError as exc:
            fail(f"{path.name}: TDMS parse error: {exc}")
    if not segments:
        fail(f"{path.name}: no TDMS segments")
    root_props = None
    regions = []
    rows = 0
    for i, seg in enumerate(segments):
        where = f"{path.name} segment {i}"
        if seg["endian"] != "<":
            fail(f"{where}: big-endian raw data")
        if not seg["toc"] & tdms.TOC_RAW:
            if seg["raw_size"]:
                fail(f"{where}: raw bytes without kTocRawData")
            continue
        if not seg["toc"] & tdms.TOC_INTERLEAVED:
            fail(f"{where}: raw data is not interleaved")
        objs = seg["objects"]
        if len(objs) != CHANNELS + 2 or objs[0]["path"] != "/" or objs[1]["path"] != "/'Measurement'":
            fail(f"{where}: unexpected object list ({len(objs)} objects)")
        if objs[0]["raw"] is not None or objs[1]["raw"] is not None:
            fail(f"{where}: root/group objects carry raw data")
        if [o["path"] for o in objs[2:]] != CHANNEL_PATHS:
            fail(f"{where}: channel paths are not /'Measurement'/'0'..'959' in order")
        raw_idx = {o["raw"] for o in objs[2:]}
        if len(raw_idx) != 1:
            fail(f"{where}: channels have differing raw indices {sorted(raw_idx)[:3]}")
        dtype, dim, nvalues = raw_idx.pop()
        if dtype != 0x02 or dim != 1 or nvalues <= 0:
            fail(f"{where}: channel raw index dtype={dtype} dim={dim} n={nvalues}; need I16 (type 2), dim 1")
        if seg["raw_size"] % (CHANNELS * 2):
            fail(f"{where}: raw size {seg['raw_size']} is not a whole number of 960-channel int16 rows")
        if i == 0 or root_props is None:
            root_props = objs[0]["props"]
        regions.append((seg["raw_start"], seg["raw_size"]))
        rows += seg["raw_size"] // (CHANNELS * 2)
    if root_props is None:
        fail(f"{path.name}: no raw data segment")
    for key, want in EXPECTED_ROOT.items():
        got = root_props.get(key)
        if isinstance(want, float):
            ok = isinstance(got, (int, float)) and math.isclose(float(got), want, rel_tol=0, abs_tol=1e-9)
        else:
            ok = got == want and type(got) is type(want)
        if not ok:
            fail(f"{path.name}: root property {key!r} = {got!r}, expected {want!r}")
    if rows != TIME_STEPS:
        fail(f"{path.name}: {rows} time steps, expected {TIME_STEPS} (30 s at 500 Hz)")
    return {
        "raw_regions": regions,
        "time_steps": rows,
        "root_props": root_props,
        "segments": len(segments),
        "incomplete_lead_in": any(s["incomplete_lead_in"] for s in segments),
    }


def read_raw(path: Path, regions) -> bytes:
    parts = []
    with path.open("rb") as fh:
        for start, size in regions:
            fh.seek(start)
            block = fh.read(size)
            if len(block) != size:
                fail(f"{path.name}: short raw read")
            parts.append(block)
    return b"".join(parts)


def int16_stats(raw: bytes) -> dict:
    values = array.array("h")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != CHANNELS * TIME_STEPS:
        fail("value count mismatch")
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    channel_std = []
    for c in range(CHANNELS):
        col = values[c::CHANNELS]
        n = len(col)
        s = sum(col)
        ss = sum(map(operator.mul, col, col))
        var = max(ss / n - (s / n) ** 2, 0.0)
        channel_std.append(math.sqrt(var))
    stds = sorted(channel_std)
    return {
        "min_value": min(values),
        "max_value": max(values),
        "distinct_values": len(counts),
        "top_value": top_value,
        "top_value_fraction": round(top_count / len(values), 6),
        "nonconstant_channels": sum(1 for v in channel_std if v > 0),
        "channel_std_min": round(stds[0], 3),
        "channel_std_median": round(stds[len(stds) // 2], 3),
        "channel_std_max": round(stds[-1], 3),
    }


def load_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(header, line.split("\t"))))
    if len(rows) != EXPECTED_FILES or len({r["key"] for r in rows}) != EXPECTED_FILES:
        fail(f"sources.tsv must list {EXPECTED_FILES} distinct keys")
    for r in rows:
        if int(r["size_bytes"]) != FULL_SIZE:
            fail(f"{r['key']}: unexpected pinned size")
    return sorted(rows, key=lambda r: r["key"])


def paths(args):
    root = Path(args.repo_root) / args.data_dir
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID / "tdms",
        "manifest": root / "downloads" / DATASET_ID / "download_manifest.tsv",
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def load_download_manifest(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing {path}; run download.sh")
    out = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(header, line.split("\t")))
            out[row["key"]] = row
    return out


def cmd_check_download(args) -> None:
    path = Path(args.file)
    if path.stat().st_size != int(args.size):
        fail(f"{path.name}: size {path.stat().st_size} != {args.size}")
    etag = multipart_etag(path)
    if etag != args.etag:
        fail(f"{path.name}: S3 multipart ETag {etag} != pinned {args.etag}")
    validate_tdms(path)
    print(sha256_file(path))


def cmd_build(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    p = paths(args)
    sources = load_sources(recipe_dir)
    dl = load_download_manifest(p["manifest"])
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    for stale in p["samples"].glob("*.bin"):
        stale.unlink()
    rows = []
    for src in sources:
        name = src["key"].rsplit("/", 1)[-1]
        tdms_path = p["downloads"] / name
        if not tdms_path.is_file():
            fail(f"missing download {tdms_path}")
        if tdms_path.stat().st_size != FULL_SIZE:
            fail(f"{name}: size changed")
        rec = dl.get(src["key"])
        if rec is None:
            fail(f"{name}: not in download_manifest.tsv")
        src_sha = sha256_file(tdms_path)
        if src_sha != rec["sha256"]:
            fail(f"{name}: SHA-256 differs from download_manifest.tsv")
        info = validate_tdms(tdms_path)
        raw = read_raw(tdms_path, info["raw_regions"])
        if len(raw) != SAMPLE_BYTES:
            fail(f"{name}: raw bytes {len(raw)} != {SAMPLE_BYTES}")
        stats = int16_stats(raw)
        out = p["samples"] / (name[: -len(".tdms")] + ".bin")
        out.write_bytes(raw)
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(p["root"])),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(raw) // 2,
                "layout": "time_major_channel_interleaved",
                "time_steps": info["time_steps"],
                "channels": CHANNELS,
                "sampling_frequency_hz": 500.0,
                "channel_spacing_m": 1.0,
                "gauge_length_m": 10.0,
                "target_utc": src["target_utc"],
                "acquisition_start": info["root_props"].get("ISO8601 Timestamp"),
                "source_key": src["key"],
                "source_url": BASE_URL + src["key"],
                "source_etag": src["etag"],
                "source_sha256": src_sha,
                "tdms_segments": info["segments"],
                "tdms_incomplete_lead_in": info["incomplete_lead_in"],
                "sample_sha256": hashlib.sha256(raw).hexdigest(),
                **stats,
            }
        )
        print(f"built {name} min={stats['min_value']} max={stats['max_value']} distinct={stats['distinct_values']} "
              f"top_frac={stats['top_value_fraction']} ch_std_med={stats['channel_std_median']}", flush=True)
    with p["index"].open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "min_value": min(r["min_value"] for r in rows),
        "max_value": max(r["max_value"] for r in rows),
    }
    (p["filtered"] / "build_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


def cmd_verify(args) -> None:
    import tomllib

    recipe_dir = Path(args.recipe_dir)
    p = paths(args)
    sources = load_sources(recipe_dir)
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series idas_differential_i16")
    series = series[0]
    if not p["index"].is_file():
        fail("missing samples.jsonl")
    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != EXPECTED_FILES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_FILES}")
    by_key = {r["source_key"]: r for r in rows}
    if set(by_key) != {s["key"] for s in sources}:
        fail("index source keys differ from sources.tsv")
    on_disk = sorted(x.name for x in p["samples"].glob("*.bin"))
    if len(on_disk) != EXPECTED_FILES:
        fail(f"{len(on_disk)} sample files on disk, expected {EXPECTED_FILES}")
    seen_hashes = set()
    total_bytes = 0
    for src in sources:
        name = src["key"].rsplit("/", 1)[-1]
        row = by_key[src["key"]]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                          ("value_count", CHANNELS * TIME_STEPS), ("sample_size_bytes", SAMPLE_BYTES)):
            if row.get(key) != want:
                fail(f"{name}: index {key}={row.get(key)!r}, expected {want!r}")
        sample = p["root"] / row["sample_path"]
        data = sample.read_bytes()
        if len(data) != SAMPLE_BYTES:
            fail(f"{name}: sample size {len(data)}")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["sample_sha256"]:
            fail(f"{name}: sample SHA-256 mismatch with index")
        if digest in seen_hashes:
            fail(f"{name}: duplicate sample content")
        seen_hashes.add(digest)
        # Independent re-derivation from the source TDMS file.
        tdms_path = p["downloads"] / name
        if sha256_file(tdms_path) != row["source_sha256"]:
            fail(f"{name}: source SHA-256 changed since build")
        info = validate_tdms(tdms_path)
        if hashlib.sha256(read_raw(tdms_path, info["raw_regions"])).hexdigest() != digest:
            fail(f"{name}: sample bytes differ from the TDMS raw-data region")
        stats = int16_stats(data)
        for key, value in stats.items():
            if row.get(key) != value:
                fail(f"{name}: index {key}={row.get(key)!r}, recomputed {value!r}")
        if stats["min_value"] == stats["max_value"]:
            fail(f"{name}: constant sample")
        if stats["distinct_values"] < 1000:
            fail(f"{name}: degenerate sample ({stats['distinct_values']} distinct values)")
        if stats["top_value_fraction"] >= 0.5:
            fail(f"{name}: one value fills {stats['top_value_fraction']:.1%} of the sample")
        if stats["nonconstant_channels"] < 900:
            fail(f"{name}: only {stats['nonconstant_channels']} non-constant channels")
        total_bytes += len(data)
        print(f"ok {name} distinct={stats['distinct_values']} range=[{stats['min_value']},{stats['max_value']}]", flush=True)
    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes, {total_bytes // 2} int16 values")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-download")
    c.add_argument("file")
    c.add_argument("size")
    c.add_argument("etag")
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
