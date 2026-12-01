#!/usr/bin/env python3
"""DANDI:001851 free-flight Drosophila wing/body kinematics: metadata checks, NWB decode, build.

Subcommands (pure standard library; the network is only ever touched by curl in
discover.sh / download.sh):

  discover        turn the cached listing pages + per-asset metadata into assets.tsv
  check-metadata  validate the cached version metadata and listing against assets.tsv
  inventory       decode every downloaded NWB file and apply the value policy
  build           emit samples, the sample index and ingest stats

HDF5 parsing reuses the accepted recipe reader
datasets/dandi_000013_whisker_base_angle_f64/scripts/nwb_hdf5.py by import.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import shutil
import struct
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "dandi_000013_whisker_base_angle_f64" / "scripts"))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001851_fly_freeflight_wing_body_kinematics_f64"
DANDISET = "001851"
VERSION = "0.260521.0237"
NAME = "A multi-muscular, redundant strategy for free-flight roll stability behavioral data archive"
LICENSE = ["spdx:CC-BY-4.0"]
CITATION = ("Ludlow, Brianna (2026) A multi-muscular, redundant strategy for free-flight roll stability "
            "behavioral data archive (Version 0.260521.0237) [Data set]. DANDI Archive. "
            "https://doi.org/10.48324/dandi.001851/0.260521.0237")
ASSET_TOTAL = 1663
NWB_COUNT = 866
MP4_COUNT = 797
NWB_TOTAL_BYTES = 268161831
NWB_SUFFIX = "_behavior+image+ogen.nwb"

# Fixed channel order (channel-major layout: each channel's frames contiguous).
WING_SERIES = "wing_angles_deg_f64"
BODY_SERIES = "body_orientation_deg_f64"
WING_GROUP = "/acquisition/WingAngles"
BODY_GROUP = "/acquisition/BodyOrientation"
WING_CHANNELS = [
    ("SpatialSeriesLeftWingStroke", "Left wing stroke angle"),
    ("SpatialSeriesLeftWingDeviation", "Left wing deviation angle"),
    ("SpatialSeriesLeftWingPitch", "Left wing pitch angle"),
    ("SpatialSeriesRightWingStroke", "Right wing stroke angle"),
    ("SpatialSeriesRightWingDeviation", "Right wing deviation angle"),
    ("SpatialSeriesRightWingPitch", "Right wing pitch angle"),
]
BODY_CHANNELS = [
    ("SpatialSeriesBodyRoll", "Body Roll angle in the lab reference frame"),
    ("SpatialSeriesBodyPitch", "Body Pitch angle in the lab reference frame"),
    ("SpatialSeriesBodyYaw", "Body Yaw angle in the lab reference frame"),
]

# Value / timing policy (shared contract with verify_fly.py, which re-implements it).
ANGLE_LIMIT = 720.0          # finite |angle| above this is fatal; the source stores some angles
                             # unwrapped (full survey of 866 trials: -372.5..+401.9 deg, continuous)
MAX_NAN_FRACTION = 0.5       # a trial with any channel above this NaN share is excluded
MIN_FRAMES = 16              # a trial shorter than 2 ms (16 frames) is excluded
MIN_DISTINCT = 3             # a trial with any channel of < 3 distinct finite values is excluded
FRAME_STEP = 1.0 / 8000.0
STEP_TOLERANCE = 1e-9
T_MIN, T_MAX = -0.0100001, 0.0400001

ASSET_COLUMNS = ["order", "asset_id", "blob_id", "size", "sha256", "dandi_etag", "path"]


def die(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        die(f"cannot read JSON {path}: {exc}")


def blob_url(blob_id: str) -> str:
    return f"https://dandiarchive.s3.amazonaws.com/blobs/{blob_id[0:3]}/{blob_id[3:6]}/{blob_id}"


def stem_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if not name.endswith(NWB_SUFFIX):
        die(f"unexpected NWB name {path}")
    return name[: -len(NWB_SUFFIX)]


def read_assets(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "assets.tsv").read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ASSET_COLUMNS:
        die("assets.tsv header mismatch")
    rows = [dict(zip(ASSET_COLUMNS, line.split("\t"))) for line in lines[1:] if line]
    for row in rows:
        row["order"] = int(row["order"])
        row["size"] = int(row["size"])
    if len(rows) != NWB_COUNT or [r["order"] for r in rows] != list(range(1, NWB_COUNT + 1)):
        die(f"assets.tsv must pin exactly {NWB_COUNT} ordered assets, has {len(rows)}")
    if sum(r["size"] for r in rows) != NWB_TOTAL_BYTES:
        die("assets.tsv size total mismatch")
    stems = [stem_of(r["path"]) for r in rows]
    if len(set(stems)) != len(stems) or len({r["asset_id"] for r in rows}) != len(rows):
        die("assets.tsv has duplicate stems or asset ids")
    return rows


# ------------------------------------------------------------------ metadata
def listing_assets(meta_dir: Path) -> list[dict]:
    pages = [load_json(meta_dir / f"assets_page{n}.json") for n in (1, 2)]
    # The API reports the total only on page 1 (page 2 carries count: null).
    if pages[0].get("count") != ASSET_TOTAL or pages[1].get("count") not in (None, ASSET_TOTAL):
        die(f"listing counts {pages[0].get('count')}/{pages[1].get('count')} != {ASSET_TOTAL}")
    if pages[1].get("next") is not None:
        die("listing has more than two pages")
    results = pages[0]["results"] + pages[1]["results"]
    if len(results) != ASSET_TOTAL or len({r["asset_id"] for r in results}) != ASSET_TOTAL:
        die(f"listing pages hold {len(results)} assets (unique {len({r['asset_id'] for r in results})})")
    return results


def check_version(meta_dir: Path) -> None:
    meta = load_json(meta_dir / "dandiset_version.json")
    checks = {
        "identifier": f"DANDI:{DANDISET}",
        "version": VERSION,
        "name": NAME,
        "license": LICENSE,
        "citation": CITATION,
    }
    for key, expected in checks.items():
        if meta.get(key) != expected:
            die(f"version metadata {key}={meta.get(key)!r}, expected {expected!r}")
    access = [a.get("status") for a in meta.get("access", [])]
    if access != ["dandi:OpenAccess"]:
        die(f"version access {access}")


def nwb_and_mp4(results: list[dict]) -> tuple[list[dict], int]:
    nwb = sorted((r for r in results if r["path"].endswith(".nwb")), key=lambda r: r["path"])
    mp4 = sum(1 for r in results if r["path"].endswith(".mp4"))
    if len(nwb) != NWB_COUNT or mp4 != MP4_COUNT or len(nwb) + mp4 != ASSET_TOTAL:
        die(f"listing has {len(nwb)} .nwb and {mp4} .mp4 assets")
    return nwb, mp4


def cmd_discover(args) -> int:
    meta_dir = Path(args.download_dir) / "metadata"
    check_version(meta_dir)
    nwb, _ = nwb_and_mp4(listing_assets(meta_dir))
    out = ["\t".join(ASSET_COLUMNS)]
    for order, item in enumerate(nwb, 1):
        record = load_json(meta_dir / "assets" / f"{item['asset_id']}.json")
        digest = record.get("digest", {})
        urls = record.get("contentUrl", [])
        expect = {
            "identifier": item["asset_id"], "path": item["path"], "contentSize": item["size"],
            "encodingFormat": "application/x-nwb",
        }
        for key, value in expect.items():
            if record.get(key) != value:
                die(f"asset {item['asset_id']}: {key}={record.get(key)!r} != {value!r}")
        if blob_url(item["blob"]) not in urls:
            die(f"asset {item['asset_id']}: blob url not in contentUrl {urls}")
        if [a.get("status") for a in record.get("access", [])] != ["dandi:OpenAccess"]:
            die(f"asset {item['asset_id']}: not OpenAccess")
        species = {p.get("species", {}).get("name") for p in record.get("wasAttributedTo", []) if "species" in p}
        if species != {"Drosophila melanogaster - Fruit fly"}:
            die(f"asset {item['asset_id']}: species {species}")
        sha = digest.get("dandi:sha2-256", "")
        etag = digest.get("dandi:dandi-etag", "")
        if len(sha) != 64 or not etag:
            die(f"asset {item['asset_id']}: missing digests")
        out.append("\t".join(str(v) for v in (order, item["asset_id"], item["blob"], item["size"], sha, etag,
                                              item["path"])))
    (Path(args.recipe_dir) / "assets.tsv").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"discover ok assets={len(nwb)} bytes={sum(i['size'] for i in nwb)}")
    return 0


def cmd_check_metadata(args) -> int:
    meta_dir = Path(args.download_dir) / "metadata"
    check_version(meta_dir)
    nwb, mp4 = nwb_and_mp4(listing_assets(meta_dir))
    pinned = read_assets(Path(args.recipe_dir))
    live = [(r["asset_id"], r["blob"], r["size"], r["path"]) for r in nwb]
    want = [(r["asset_id"], r["blob_id"], r["size"], r["path"]) for r in pinned]
    if live != want:
        diff = [(a, b) for a, b in zip(live, want) if a != b][:3]
        die(f"live .nwb listing differs from assets.tsv: {diff}")
    print(f"check-metadata ok version={VERSION} license={LICENSE[0]} nwb={len(nwb)} "
          f"nwb_bytes={sum(r['size'] for r in nwb)} mp4_skipped={mp4}")
    return 0


# -------------------------------------------------------------------- decode
def read_f64_deflate(f: H.H5File, address: int, unit: str) -> tuple[int, bytes, dict]:
    info = f.dataset(address)
    n, chunk = H.validate_1d_deflate(info, H.H5T_IEEE_F64LE, 8)
    attrs = info["attributes"]
    if attrs.get("unit") != unit:
        raise ValueError(f"unit {attrs.get('unit')!r} != {unit!r}")
    plan = H.chunk_plan_1d(f.chunks(int(info["chunk_btree"]), 1), n, chunk)
    out = bytearray()
    for item in plan:
        data = H.inflate_exact(f.read(item["address"], item["stored_bytes"]), chunk * 8)
        out += data[: item["valid_elements"] * 8]
    if len(out) != 8 * n:
        raise ValueError("decoded length mismatch")
    return n, bytes(out), attrs


def read_group(f: H.H5File, path: str, channels: list[tuple[str, str]]) -> tuple[list[bytes], bytes, int]:
    address = f.resolve(path)
    attrs = f.attributes(f.messages(address))
    if attrs.get("neurodata_type") != "CompassDirection":
        raise ValueError(f"{path}: neurodata_type {attrs.get('neurodata_type')!r}")
    links = f.group_links(address)
    if sorted(links) != sorted(name for name, _ in channels):
        raise ValueError(f"{path}: members {sorted(links)}")
    data_out: list[bytes] = []
    stamps = None
    frames = None
    for name, description in channels:
        series = links[name]
        if series is None:
            raise ValueError(f"{path}/{name} is a soft link")
        sattrs = f.attributes(f.messages(series))
        if sattrs.get("neurodata_type") != "SpatialSeries" or sattrs.get("description") != description:
            raise ValueError(f"{path}/{name}: type/description {sattrs.get('neurodata_type')!r} "
                             f"{sattrs.get('description')!r}")
        members = f.group_links(series)
        if "data" not in members or "timestamps" not in members:
            raise ValueError(f"{path}/{name}: members {sorted(members)}")
        n, data, dattrs = read_f64_deflate(f, members["data"], "degrees")
        if dattrs.get("conversion") != 1.0 or dattrs.get("offset", 0.0) != 0.0:
            raise ValueError(f"{path}/{name}: conversion/offset {dattrs.get('conversion')}/{dattrs.get('offset')}")
        tn, ts, _ = read_f64_deflate(f, members["timestamps"], "seconds")
        if tn != n:
            raise ValueError(f"{path}/{name}: timestamps length {tn} != data length {n}")
        if frames is None:
            frames, stamps = n, ts
        elif n != frames or ts != stamps:
            raise ValueError(f"{path}/{name}: frame count or timestamps differ from sibling series")
        data_out.append(data)
    return data_out, stamps, frames


def decode_trial(raw: bytes, expected_size: int | None = None) -> dict:
    """Return wing/body channel bytes, shared timestamps and frame count of one NWB trial."""
    f = H.H5File(raw, expected_size)
    wing, wing_ts, wing_n = read_group(f, WING_GROUP, WING_CHANNELS)
    body, body_ts, body_n = read_group(f, BODY_GROUP, BODY_CHANNELS)
    if wing_n != body_n or wing_ts != body_ts:
        raise ValueError("wing and body series disagree on frames/timestamps")
    return {"frames": wing_n, "wing": wing, "body": body, "timestamps": wing_ts}


def timestamp_stats(ts: bytes, frames: int) -> dict:
    values = struct.unpack(f"<{frames}d", ts)
    if any(not math.isfinite(v) for v in values):
        raise ValueError("non-finite timestamp")
    for a, b in zip(values, values[1:]):
        if abs((b - a) - FRAME_STEP) > STEP_TOLERANCE:
            raise ValueError(f"timestamp step {b - a!r} is not 1/8000 s")
    if values[0] < T_MIN or values[-1] > T_MAX:
        raise ValueError(f"timestamps {values[0]}..{values[-1]} outside -10..+40 ms window")
    return {"t_first_s": values[0], "t_last_s": values[-1]}


def channel_stats(data: bytes) -> dict:
    n = len(data) // 8
    values = struct.unpack(f"<{n}d", data)
    nan = 0
    finite = []
    for v in values:
        if v != v:
            nan += 1
        elif math.isinf(v):
            raise ValueError("infinite angle")
        elif abs(v) > ANGLE_LIMIT:
            raise ValueError(f"angle {v!r} beyond +-{ANGLE_LIMIT} deg")
        else:
            finite.append(v)
    f32 = sum(1 for v in finite if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {"values": n, "nan": nan, "distinct": len(set(finite)), "f32_exact": f32,
            "min": min(finite) if finite else None, "max": max(finite) if finite else None}


def trial_policy(trial: dict) -> tuple[str, dict]:
    """Return (exclusion reason or '', per-series stats). Fatal problems raise ValueError."""
    frames = trial["frames"]
    tstats = timestamp_stats(trial["timestamps"], frames)
    reason = ""
    if frames < MIN_FRAMES:
        reason = f"frames<{MIN_FRAMES}"
    series = {}
    for key, sid in (("wing", WING_SERIES), ("body", BODY_SERIES)):
        chans = [channel_stats(c) for c in trial[key]]
        for c in chans:
            if not reason and c["nan"] > MAX_NAN_FRACTION * frames:
                reason = f"nan_fraction>{MAX_NAN_FRACTION}"
            if not reason and c["distinct"] < MIN_DISTINCT:
                reason = f"distinct<{MIN_DISTINCT}"
        finite_min = [c["min"] for c in chans if c["min"] is not None]
        finite_max = [c["max"] for c in chans if c["max"] is not None]
        series[sid] = {
            "value_count": frames * len(chans),
            "nan_count": sum(c["nan"] for c in chans),
            "float32_exact_values": sum(c["f32_exact"] for c in chans),
            "min": min(finite_min) if finite_min else None,
            "max": max(finite_max) if finite_max else None,
            "channel_min": [c["min"] for c in chans],
            "channel_max": [c["max"] for c in chans],
        }
    return reason, {"timestamps": tstats, "series": series}


def nwb_path(download_dir: Path, asset: dict) -> Path:
    return download_dir / "nwb" / f"{asset['asset_id']}.nwb"


def load_trial(download_dir: Path, asset: dict, check_sha: bool = True) -> tuple[bytes, dict]:
    path = nwb_path(download_dir, asset)
    if not path.is_file():
        die(f"missing download {path}; rerun download.sh")
    raw = path.read_bytes()
    if len(raw) != asset["size"]:
        die(f"{path}: size {len(raw)} != pinned {asset['size']}")
    if check_sha and hashlib.sha256(raw).hexdigest() != asset["sha256"]:
        die(f"{path}: sha256 mismatch")
    try:
        trial = decode_trial(raw, asset["size"])
    except ValueError as exc:
        die(f"{asset['path']}: {exc}")
    return raw, trial


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    assets = read_assets(Path(args.recipe_dir))
    lines = ["order\tasset_id\tframes\tstatus\tt_first_s\twing_nan\tbody_nan"]
    lengths = collections.Counter()
    excluded = 0
    for asset in assets:
        _, trial = load_trial(download_dir, asset)
        try:
            reason, stats = trial_policy(trial)
        except ValueError as exc:
            die(f"{asset['path']}: {exc}")
        lengths[trial["frames"]] += 1
        excluded += bool(reason)
        s = stats["series"]
        lines.append(f"{asset['order']}\t{asset['asset_id']}\t{trial['frames']}\t{reason or 'kept'}\t"
                     f"{stats['timestamps']['t_first_s']!r}\t{s[WING_SERIES]['nan_count']}\t"
                     f"{s[BODY_SERIES]['nan_count']}")
    (download_dir / "inventory.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    common = ", ".join(f"{k}:{v}" for k, v in lengths.most_common(6))
    print(f"inventory ok files={len(assets)} excluded={excluded} frames(min={min(lengths)} max={max(lengths)}) "
          f"common=[{common}]")
    return 0


# --------------------------------------------------------------------- build
def subject_fields(path: str) -> dict:
    # sub-fly-DDMMYYYY-NNN_ses-DDMMYYYY-<driver>-UAS-<effector>-<intensity>-NNN
    session = stem_of(path).split("_ses-", 1)[1]
    parts = session.split("-")
    return {"driver_line": parts[1], "effector": parts[3] if len(parts) > 3 else ""}


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    assets = read_assets(recipe_dir)
    if sample_root.exists():
        shutil.rmtree(sample_root)
    for sid in (WING_SERIES, BODY_SERIES):
        (sample_root / sid).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    seen: dict[str, dict[str, str]] = {WING_SERIES: {}, BODY_SERIES: {}}
    lengths = collections.Counter()
    excluded: list[dict] = []
    duplicates: list[dict] = []
    dup_of: dict[str, list[str]] = {}
    totals = {sid: {"samples": 0, "values": 0, "bytes": 0, "nan": 0, "f32_exact": 0}
              for sid in (WING_SERIES, BODY_SERIES)}
    for asset in assets:
        _, trial = load_trial(download_dir, asset)
        try:
            reason, stats = trial_policy(trial)
        except ValueError as exc:
            die(f"{asset['path']}: {exc}")
        if reason:
            excluded.append({"asset_id": asset["asset_id"], "path": asset["path"], "frames": trial["frames"],
                             "reason": reason})
            continue
        stem = stem_of(asset["path"])
        fields = subject_fields(asset["path"])
        digests = {sid: hashlib.sha256(b"".join(trial[key])).hexdigest()
                   for key, sid in (("wing", WING_SERIES), ("body", BODY_SERIES))}
        first = {sid: seen[sid].get(digests[sid]) for sid in digests}
        if first[WING_SERIES] or first[BODY_SERIES]:
            # Upstream lists some trials twice under two driver-line labels (byte-identical
            # SpatialSeries). Keep the first in path order; anything short of a whole-trial
            # duplicate within the same subject folder is fatal.
            kept = first[WING_SERIES]
            if kept is None or first[BODY_SERIES] != kept or kept.split("/")[0] != asset["path"].split("/")[0]:
                die(f"{stem}: partial or cross-subject duplicate (wing={first[WING_SERIES]}, body={first[BODY_SERIES]})")
            duplicates.append({"asset_id": asset["asset_id"], "path": asset["path"], "duplicate_of": kept})
            dup_of.setdefault(kept, []).append(asset["path"])
            continue
        lengths[trial["frames"]] += 1
        for key, sid, channels in (("wing", WING_SERIES, WING_CHANNELS), ("body", BODY_SERIES, BODY_CHANNELS)):
            payload = b"".join(trial[key])
            digest = digests[sid]
            seen[sid][digest] = asset["path"]
            rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            (data_root / rel).write_bytes(payload)
            s = stats["series"][sid]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(payload) // 8,
                "shape": [len(channels), trial["frames"]],
                "layout": "channel_major",
                "channel_order": [name.replace("SpatialSeries", "") for name, _ in channels],
                "frames": trial["frames"],
                "frame_rate_hz": 8000,
                "t_first_s": stats["timestamps"]["t_first_s"],
                "t_last_s": stats["timestamps"]["t_last_s"],
                "min": s["min"],
                "max": s["max"],
                "nan_count": s["nan_count"],
                "nan_fraction": round(s["nan_count"] / s["value_count"], 6),
                "float32_exact_values": s["float32_exact_values"],
                "sha256": digest,
                "source_asset_id": asset["asset_id"],
                "source_path": asset["path"],
                "source_sha256": asset["sha256"],
                "driver_line": fields["driver_line"],
                "effector": fields["effector"],
            })
            t = totals[sid]
            t["samples"] += 1
            t["values"] += len(payload) // 8
            t["bytes"] += len(payload)
            t["nan"] += s["nan_count"]
            t["f32_exact"] += s["float32_exact_values"]

    for row in rows:
        row["duplicate_source_paths"] = dup_of.get(row["source_path"], [])
    rows.sort(key=lambda r: (r["series_id"] != WING_SERIES, r["sample_path"]))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_out = {
        "dataset_id": DATASET_ID,
        "version": VERSION,
        "nwb_files": len(assets),
        "excluded_trials": excluded,
        "skipped_upstream_duplicates": duplicates,
        "frame_count_distribution": {str(k): v for k, v in sorted(lengths.items())},
        "series": totals,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats_out, indent=1, sort_keys=True) + "\n",
                                                    encoding="utf-8")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    for series in manifest["series"]:
        t = totals.get(series["id"])
        if t is None:
            continue
        print(f"build series={series['id']} samples={t['samples']} values={t['values']} bytes={t['bytes']} "
              f"nan={t['nan']} f32_exact={t['f32_exact']} (manifest {series['sample_count']} / "
              f"{series['total_size_bytes']})")
    frames = sorted(lengths.elements())
    print(f"build frames min={frames[0]} median={frames[len(frames) // 2]} max={frames[-1]} "
          f"kept_trials={len(frames)} excluded={len(excluded)} upstream_duplicates={len(duplicates)} "
          f"distinct_lengths={len(lengths)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("discover", "check-metadata", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    return {"discover": cmd_discover, "check-metadata": cmd_check_metadata, "inventory": cmd_inventory,
            "build": cmd_build}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
