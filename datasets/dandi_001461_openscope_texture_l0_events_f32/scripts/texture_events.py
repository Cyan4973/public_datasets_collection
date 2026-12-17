#!/usr/bin/env python3
"""DANDI:001461 (Allen Institute OpenScope - Texture) ROI event traces, one float32 sample per ROI.

Subcommands (all offline; network I/O is done by download.sh with curl):

  check-metadata  validate the live dandiset version JSON (license, access,
                  version), the asset listing and every pinned asset's JSON
  meta-plan       walk the HDF5 metadata of every pinned NWB file from cached
                  64 KiB blocks; exit 3 with block_requests.tsv when a block
                  is missing, else check every structural pin and write
                  data_ranges.tsv (one exact contiguous byte range per plane)
  inventory       validate each fetched plane range (size, decodes as finite
                  float32, not all zero) and record its SHA-256
  build           de-interleave each plane's [frames x ROIs] row-major matrix
                  into one little-endian float32 sample per ROI column

The structural pins (sessions.tsv, planes.tsv) were produced by
scripts/discover.py from the same read_layout() walk.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001461_openscope_texture_l0_events_f32"
SERIES_ID = "aind_roi_event_trace_f32"
DANDISET = "001461"
VERSION = "0.260918.1833"
DANDISET_NAME = "Allen Institute OpenScope - Texture"
LICENSE = "spdx:CC-BY-4.0"
EXPECTED_ASSET_COUNT = 140
PLANE_RE = re.compile(r"^VIS[a-z]+_[0-9]$")
UNIT = "a.u."
# Drop rule shared with verify_events.py: a ROI column is kept only if every
# value is finite and at least 0.1% of its frames are nonzero
# (nonzero * 1000 >= frames). All-zero columns are therefore dropped too.
NONZERO_PER_MILLE = 1
BLOCK_SIZE = H.BLOCK_SIZE  # the self-test lowers this to exercise multi-block walks


def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        values = line.split("\t")
        if len(values) != len(header):
            raise ValueError(f"{path}: bad column count in {line[:80]!r}")
        rows.append(dict(zip(header, values)))
    return rows


def write_tsv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as handle:
        handle.write("\t".join(header) + "\n")
        for row in rows:
            handle.write("\t".join(str(value) for value in row) + "\n")
    tmp.replace(path)


def load_pins(recipe_dir: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    planes: dict[str, list[dict[str, str]]] = {}
    for row in read_tsv(recipe_dir / "planes.tsv"):
        planes.setdefault(row["asset_id"], []).append(row)
    if set(planes) != {s["asset_id"] for s in sessions}:
        raise ValueError("planes.tsv and sessions.tsv disagree on the asset set")
    return sessions, planes


# --------------------------------------------------------------------- HDF5
def read_layout(f: H.H5File) -> dict[str, object]:
    """Locate every /processing/<plane>/event_timeseries/data matrix of one NWB file.

    Raises H.MissingBlock when a metadata block is not cached and ValueError on
    any structural surprise.
    """
    identifier = f.scalar_string(f.resolve("/identifier"))
    processing = f.group_links(f.resolve("/processing"))
    planes: dict[str, dict[str, int]] = {}
    for name in sorted(processing):
        if not PLANE_RE.match(name):
            continue
        address = processing[name]
        if address is None:
            raise ValueError(f"plane {name} is a soft link")
        links = f.group_links(address)
        if "event_timeseries" not in links or links["event_timeseries"] is None:
            raise ValueError(f"plane {name} has no event_timeseries")
        ets_address = links["event_timeseries"]
        ets_attrs = f.attributes(f.messages(ets_address))
        if ets_attrs.get("neurodata_type") != "RoiResponseSeries":
            raise ValueError(f"{name}/event_timeseries is {ets_attrs.get('neurodata_type')!r}, not RoiResponseSeries")
        ets = f.group_links(ets_address)
        for needed in ("data", "rois", "timestamps"):
            if ets.get(needed) is None:
                raise ValueError(f"{name}/event_timeseries lacks {needed}")
        info = f.dataset(ets["data"])
        shape = tuple(info["shape"])
        if len(shape) != 2 or shape[0] < 1000 or shape[1] < 1:
            raise ValueError(f"{name} event data has unexpected shape {shape}")
        dtype = bytes(info["datatype"])
        if dtype[:20] != H.H5T_IEEE_F32LE or any(dtype[20:]):
            raise ValueError(f"{name} event data is not H5T_IEEE_F32LE ({dtype.hex()})")
        if info["filters"]:
            raise ValueError(f"{name} event data has a filter pipeline {info['filters']}")
        if info["layout_class"] != 1:
            raise ValueError(f"{name} event data layout class {info['layout_class']} is not contiguous")
        frames, rois = shape
        address_data = int(info["contiguous_address"])
        nbytes = int(info["contiguous_size"])
        if nbytes != frames * rois * 4:
            raise ValueError(f"{name} contiguous size {nbytes} != {frames}x{rois}x4")
        if address_data == H.UNDEFINED_ADDRESS or address_data + nbytes > f.size:
            raise ValueError(f"{name} event data not allocated inside the file")
        attrs = info["attributes"]
        if attrs.get("unit") != UNIT or float(attrs.get("conversion", -1)) != 1.0 or float(attrs.get("offset", -1)) != 0.0:
            raise ValueError(f"{name} event data attributes changed: {attrs}")
        ts = f.dataset(ets["timestamps"])
        if tuple(ts["shape"]) != (frames,):
            raise ValueError(f"{name} timestamps shape {ts['shape']} != ({frames},)")
        ri = f.dataset(ets["rois"])
        if tuple(ri["shape"]) != (rois,):
            raise ValueError(f"{name} rois shape {ri['shape']} != ({rois},)")
        planes[name] = {"frames": frames, "rois": rois, "address": address_data, "nbytes": nbytes}
    if not planes:
        raise ValueError("no imaging-plane processing modules found")
    frame_counts = {p["frames"] for p in planes.values()}
    if len(frame_counts) != 1:
        raise ValueError(f"planes disagree on frame count: {sorted(frame_counts)}")
    return {"identifier": identifier, "planes": planes}


def check_layout_against_pins(session: dict[str, str], pinned: list[dict[str, str]], layout: dict[str, object]) -> None:
    aid = session["asset_id"]
    if layout["identifier"] != session["nwb_identifier"]:
        raise ValueError(f"{aid}: NWB identifier {layout['identifier']!r} != pinned {session['nwb_identifier']!r}")
    got = layout["planes"]
    want = {row["plane"]: row for row in pinned}
    if set(got) != set(want):
        raise ValueError(f"{aid}: plane set {sorted(got)} != pinned {sorted(want)}")
    for name, row in want.items():
        g = got[name]
        for key, pin in (("frames", "frames"), ("rois", "rois"), ("address", "data_address"), ("nbytes", "data_bytes")):
            if g[key] != int(row[pin]):
                raise ValueError(f"{aid} {name}: {key}={g[key]} != pinned {row[pin]}")
    if sum(g["rois"] for g in got.values()) != int(session["rois"]):
        raise ValueError(f"{aid}: ROI total mismatch")
    if sum(g["nbytes"] for g in got.values()) != int(session["event_bytes"]):
        raise ValueError(f"{aid}: event byte total mismatch")
    if next(iter(got.values()))["frames"] != int(session["frames"]):
        raise ValueError(f"{aid}: frame count mismatch")


# ------------------------------------------------------------ subcommands
def cmd_check_metadata(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    meta = download_dir / "metadata"
    sessions, _ = load_pins(recipe_dir)
    version = json.loads((meta / "dandiset_version.json").read_text())
    if version.get("version") != VERSION or version.get("identifier") != f"DANDI:{DANDISET}":
        raise SystemExit(f"ERROR: unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DANDISET_NAME:
        raise SystemExit(f"ERROR: unexpected dandiset name {version.get('name')!r}")
    if version.get("license") != [LICENSE]:
        raise SystemExit(f"ERROR: license is {version.get('license')!r}, expected [{LICENSE!r}]")
    access = [a.get("status") for a in version.get("access", [])]
    if "dandi:OpenAccess" not in access:
        raise SystemExit(f"ERROR: access status {access!r} is not dandi:OpenAccess")
    listing = json.loads((meta / "assets_listing.json").read_text())
    if listing.get("count") != EXPECTED_ASSET_COUNT or listing.get("next"):
        raise SystemExit(f"ERROR: asset listing count {listing.get('count')} (next={listing.get('next')})")
    by_id = {r["asset_id"]: r for r in listing["results"]}
    for s in sessions:
        aid = s["asset_id"]
        row = by_id.get(aid)
        if row is None or row["path"] != s["path"] or int(row["size"]) != int(s["size_bytes"]):
            raise SystemExit(f"ERROR: pinned asset {aid} missing or changed in the listing")
        asset = json.loads((meta / f"asset_{aid}.json").read_text())
        digest = asset.get("digest", {})
        if (asset.get("path") != s["path"] or int(asset.get("contentSize", -1)) != int(s["size_bytes"])
                or digest.get("dandi:dandi-etag") != s["dandi_etag"]
                or digest.get("dandi:sha2-256") != s["dandi_sha256"]
                or s["blob_url"] not in asset.get("contentUrl", [])
                or asset.get("encodingFormat") != "application/x-nwb"):
            raise SystemExit(f"ERROR: asset {aid} metadata differs from sessions.tsv")
    print(f"metadata ok version={VERSION} license={LICENSE} assets={listing['count']} pinned_sessions={len(sessions)}")
    return 0


def cmd_meta_plan(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, planes = load_pins(recipe_dir)
    requests: list[list[object]] = []
    ranges: list[list[object]] = []
    for s in sessions:
        aid, size = s["asset_id"], int(s["size_bytes"])
        store = H.BlockStore(download_dir / "sessions" / aid / "meta", size, BLOCK_SIZE)
        pinned_blocks = [int(b) for b in s["meta_blocks"].split(",")]
        missing = [b for b in pinned_blocks if not store.block_path(b).is_file()]
        if missing:
            for b in missing:
                start, end = store.block_span(b)
                requests.append([aid, b, start, end - 1, s["blob_url"], size, s["dandi_etag"]])
            continue
        try:
            layout = read_layout(H.H5File(store, size))
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            requests.append([aid, exc.index, start, end - 1, s["blob_url"], size, s["dandi_etag"]])
            continue
        check_layout_against_pins(s, planes[aid], layout)
        extra = sorted(store.used - set(pinned_blocks))
        if extra:
            print(f"note: {aid} walk used unpinned blocks {extra}")
        for row in planes[aid]:
            start = int(row["data_address"])
            end = start + int(row["data_bytes"]) - 1
            ranges.append([aid, row["plane"], start, end, int(row["data_bytes"]), s["blob_url"], size,
                           s["dandi_etag"], f"sessions/{aid}/data/{row['plane']}.f32le"])
    write_tsv(download_dir / "block_requests.tsv",
              ["asset_id", "block", "start", "end", "url", "total", "etag"], requests)
    if requests:
        print(f"meta-plan missing_blocks={len(requests)}")
        return 3
    write_tsv(download_dir / "data_ranges.tsv",
              ["asset_id", "plane", "start", "end", "length", "url", "total", "etag", "local_path"], ranges)
    print(f"meta-plan ok sessions={len(sessions)} ranges={len(ranges)} bytes={sum(r[4] for r in ranges)}")
    return 0


def load_matrix(path: Path, frames: int, rois: int) -> array.array:
    data = path.read_bytes()
    if len(data) != frames * rois * 4:
        raise ValueError(f"{path}: {len(data)} bytes, expected {frames * rois * 4}")
    values = array.array("f")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def cmd_inventory(args: argparse.Namespace) -> int:
    download_dir, recipe_dir = Path(args.download_dir), Path(args.recipe_dir)
    sessions, planes = load_pins(recipe_dir)
    rows = []
    total = 0
    for s in sessions:
        for p in planes[s["asset_id"]]:
            path = download_dir / "sessions" / s["asset_id"] / "data" / f"{p['plane']}.f32le"
            frames, rois = int(p["frames"]), int(p["rois"])
            values = load_matrix(path, frames, rois)
            if not math.isfinite(math.fsum(values)):
                print(f"note: {s['asset_id']} {p['plane']} contains non-finite values (ROI columns will be dropped)")
            zeros = values.count(0.0)
            if zeros == len(values):
                raise SystemExit(f"ERROR: {path} is all zeros")
            if max(values) <= 0.0:
                raise SystemExit(f"ERROR: {path} has no positive event values")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            rows.append([s["asset_id"], p["plane"], frames, rois, len(values) * 4, zeros, sha])
            total += len(values) * 4
    write_tsv(download_dir / "inventory.tsv",
              ["asset_id", "plane", "frames", "rois", "bytes", "zero_values", "sha256"], rows)
    print(f"inventory ok planes={len(rows)} bytes={total}")
    return 0


def column_stats(column: array.array, frames: int) -> dict[str, object]:
    finite = math.isfinite(math.fsum(column))
    zeros = column.count(0.0)
    nonzero = frames - zeros
    stats: dict[str, object] = {"finite": finite, "zero_count": zeros, "nonzero_count": nonzero}
    if finite:
        lo, hi = min(column), max(column)
        stats.update(min=lo, max=hi, negative_count=sum(1 for v in column if v < 0.0) if lo < 0.0 else 0)
    keep = finite and nonzero * 1000 >= frames * NONZERO_PER_MILLE
    stats["keep"] = keep
    stats["drop_reason"] = "" if keep else ("non_finite" if not finite else ("all_zero" if nonzero == 0 else "under_0.1pct_nonzero"))
    return stats


def cmd_build(args: argparse.Namespace) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sessions, planes = load_pins(recipe_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    drops: dict[str, int] = {}
    dropped = []
    per_session = []
    total_bytes = 0
    total_values = 0
    zero_total = 0
    for s in sessions:
        aid = s["asset_id"]
        kept_session = 0
        for p in planes[aid]:
            frames, rois = int(p["frames"]), int(p["rois"])
            matrix = load_matrix(download_dir / "sessions" / aid / "data" / f"{p['plane']}.f32le", frames, rois)
            for j in range(rois):
                column = matrix[j::rois]
                stats = column_stats(column, frames)
                if not stats["keep"]:
                    drops[stats["drop_reason"]] = drops.get(stats["drop_reason"], 0) + 1
                    dropped.append({"asset_id": aid, "plane": p["plane"], "roi_column": j,
                                    "reason": stats["drop_reason"], "nonzero_count": stats["nonzero_count"]})
                    continue
                out = column
                if sys.byteorder != "little":
                    out = array.array("f", column)
                    out.byteswap()
                payload = out.tobytes()
                name = f"sub-{s['subject_id']}_{p['plane']}_roi{j:03d}.f32"
                (sample_dir / name).write_bytes(payload)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "endianness": "little",
                    "float_format": "ieee754",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": frames,
                    "subject_id": s["subject_id"],
                    "asset_id": aid,
                    "nwb_identifier": s["nwb_identifier"],
                    "plane": p["plane"],
                    "roi_column": j,
                    "zero_count": stats["zero_count"],
                    "nonzero_count": stats["nonzero_count"],
                    "negative_count": stats["negative_count"],
                    "min": stats["min"],
                    "max": stats["max"],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
                kept_session += 1
                total_bytes += len(payload)
                total_values += frames
                zero_total += stats["zero_count"]
        per_session.append({"subject_id": s["subject_id"], "asset_id": aid, "rois": int(s["rois"]), "kept": kept_session})
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
        "total_bytes": total_bytes, "total_values": total_values,
        "zero_fraction": zero_total / total_values if total_values else None,
        "dropped": drops, "dropped_rois": dropped, "per_session": per_session,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build ok samples={len(index_rows)} bytes={total_bytes} values={total_values} "
          f"zero_fraction={summary['zero_fraction']:.4f} dropped={drops}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check-metadata", "meta-plan", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    return {"check-metadata": cmd_check_metadata, "meta-plan": cmd_meta_plan,
            "inventory": cmd_inventory, "build": cmd_build}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
