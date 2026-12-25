#!/usr/bin/env python3
"""Build (and download-check) for the CFC26 ARIS 1800 raw-echo recipe.

Usage:
  cfc_build.py check-download <data_root>
  cfc_build.py build <data_root>
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cfc_common as cc  # noqa: E402
import cfc_png  # noqa: E402

MAX_SKIP_FRACTION = 0.05
MIN_CHANNEL_CHECKS = 40
CHANNEL_MATCH_MIN = 0.99


def log(msg: str) -> None:
    print(msg, flush=True)


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def source_units(dl: Path, pins: list[dict]):
    """Yield (site, unit_name, absolute_base_offset, whole, path) in fixed order."""
    for site in cc.SITES:
        spec = cc.TARS[site]
        if spec["mode"] == "whole":
            yield site, f"{site}.tar", 0, True, dl / f"{site}.tar"
        else:
            for r in pins:
                if r["site"] == site:
                    yield site, r["file"], r["offset"], False, dl / "windows" / r["file"]


def list_members(buf: bytes, site: str, whole: bool, unit: str):
    """Return [(name, clip, idx, rel_offset, data_start, size)] of frame members."""
    out = []
    for rel, name, start, size in cc.walk_members(buf, whole=whole):
        parsed = cc.parse_frame_name(name)
        if parsed is None:
            raise SystemExit(f"FATAL: {unit}: unexpected member name {name!r}")
        msite, clip, idx = parsed
        if msite != site:
            raise SystemExit(f"FATAL: {unit}: member {name!r} is not under {site}/")
        out.append((name, clip, idx, rel, start, size))
    return out


# ------------------------------------------------------------ check-download

def check_download(data_root: Path) -> None:
    dl = data_root / "downloads" / cc.DATASET_ID
    pins = cc.load_pins(HERE)
    bad = []

    rec = dl / "record.json"
    d = json.loads(rec.read_text(encoding="utf-8"))
    rights = [r.get("id") for r in d.get("metadata", {}).get("rights", [])]
    if rights != ["cc-by-4.0"]:
        raise SystemExit(f"FATAL: record rights {rights} are not exactly ['cc-by-4.0']")
    entries = d.get("files", {}).get("entries", {})
    for site in cc.SITES:
        key = f"frames_unwarped_3_channel_{site}.tar"
        if entries.get(key, {}).get("size") != cc.TARS[site]["size"]:
            raise SystemExit(f"FATAL: record lists {key} with size {entries.get(key, {}).get('size')}, pinned {cc.TARS[site]['size']}")
    meta_entry = entries.get("metadata.tar.gz", {})
    if meta_entry.get("checksum") != "md5:" + cc.METADATA["md5"]:
        raise SystemExit(f"FATAL: record metadata.tar.gz checksum {meta_entry.get('checksum')} != pinned")
    log("record_ok rights=cc-by-4.0 sizes match pins")

    meta = dl / cc.METADATA["file"]
    if meta.stat().st_size != cc.METADATA["size"] or file_digest(meta, "md5") != cc.METADATA["md5"]:
        meta.unlink()
        raise SystemExit("FATAL: metadata.tar.gz size/MD5 mismatch (deleted)")
    md = cc.load_metadata(meta)
    for site in cc.SITES:
        stems = md.get(site, {})
        cams = {v["camera_type"] for v in stems.values()}
        if not stems or cams != {cc.CAMERA_TYPE}:
            raise SystemExit(f"FATAL: metadata for {site}: {len(stems)} clips, camera types {cams}")
        log(f"metadata_ok site={site} clips={len(stems)} camera_type={cc.CAMERA_TYPE}")

    whole = dl / "dungeness.tar"
    if whole.stat().st_size != cc.TARS["dungeness"]["size"]:
        raise SystemExit("FATAL: dungeness.tar has the wrong size")
    if file_digest(whole, "md5") != cc.TARS["dungeness"]["etag"]:
        whole.unlink()
        raise SystemExit("FATAL: dungeness.tar MD5 != pinned single-part ETag (deleted)")
    dsha = file_digest(whole, "sha256")
    if dsha != cc.TARS["dungeness"]["sha256"]:
        raise SystemExit(f"FATAL: dungeness.tar sha256 {dsha} != pinned")
    log(f"dungeness_ok sha256={dsha}")

    for site, unit, base, is_whole, path in source_units(dl, pins):
        buf = path.read_bytes()
        try:
            members = list_members(buf, site, is_whole, unit)
        except (cc.TarError, UnicodeDecodeError) as exc:
            bad.append(path)
            log(f"BAD {unit}: {exc}")
            continue
        if not members:
            bad.append(path)
            log(f"BAD {unit}: no complete frame member")
            continue
        name, clip, idx, rel, start, size = members[0]
        try:
            w, h, *_ = cfc_png.read_ihdr(buf[start:start + size])
        except cfc_png.PngError as exc:
            bad.append(path)
            log(f"BAD {unit}: first member is not a valid PNG: {exc}")
            continue
        if w != cc.BEAMS:
            bad.append(path)
            log(f"BAD {unit}: first PNG width {w} != {cc.BEAMS}")
            continue
        if not is_whole:
            pin = next(r for r in pins if r["file"] == unit)
            if len(buf) != pin["length"]:
                bad.append(path)
                log(f"BAD {unit}: {len(buf)} bytes, pinned {pin['length']}")
                continue
            sha = hashlib.sha256(buf).hexdigest()
            if pin["sha256"] and sha != pin["sha256"]:
                bad.append(path)
                log(f"BAD {unit}: sha256 {sha} != pinned {pin['sha256']}")
                continue
            log(f"window_ok {unit} members={len(members)} sha256={sha}")
        else:
            log(f"tar_ok {unit} members={len(members)}")
    if bad:
        for p in bad:
            if p.name != "dungeness.tar":
                p.unlink(missing_ok=True)
        raise SystemExit(f"FATAL: {len(bad)} invalid download unit(s); invalid windows were deleted so a re-run refetches them")
    log("check-download ok")


# ------------------------------------------------------------ build

def _decode_r(png: bytes):
    w, h, planes = cfc_png.decode_planes(png, (0,))
    return w, h, bytes(planes[0])


def channel_check(png_t: bytes, png_t1: bytes) -> tuple[float, float]:
    """Return (fraction of pixels with |B_t - |G_t+1 - G_t|| <= 1, mean G_t)."""
    _, _, (g0, b0) = cfc_png.decode_planes(png_t, (1, 2))
    _, _, (g1,) = cfc_png.decode_planes(png_t1, (1,))
    if len(g0) != len(g1):
        return 0.0, 0.0
    ok = sum(1 for x, y, z in zip(g0, g1, b0) if abs(abs(y - x) - z) <= 1)
    return ok / len(g0), sum(g0) / len(g0)


def build(data_root: Path) -> None:
    dl = data_root / "downloads" / cc.DATASET_ID
    pins = cc.load_pins(HERE)
    md = cc.load_metadata(dl / cc.METADATA["file"])
    out_dir = data_root / "samples" / cc.DATASET_ID
    idx_dir = data_root / "index" / cc.DATASET_ID
    filt_dir = data_root / "filtered" / cc.DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for p in (out_dir, idx_dir, filt_dir):
        p.mkdir(parents=True, exist_ok=True)

    seen_names: set[str] = set()
    seen_hashes: dict[str, str] = {}
    rows = []
    stats = {
        "units": [], "members_total": 0, "candidates": 0, "kept": 0,
        "skipped_clip_mismatch": [], "skipped_degenerate": [], "skipped_duplicate_payload": [],
        "channel_checks": [],
    }
    workers = max(1, min(8, os.cpu_count() or 1))
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork")) as pool:
        for site, unit, base, is_whole, path in source_units(dl, pins):
            buf = path.read_bytes()
            members = list_members(buf, site, is_whole, unit)
            stats["members_total"] += len(members)
            by_key = {(clip, idx): (start, size) for _, clip, idx, _, start, size in members}
            for name, *_ in members:
                if name in seen_names:
                    raise SystemExit(f"FATAL: member {name} appears twice")
                seen_names.add(name)
            chosen = [m for m in members if m[2] % cc.FRAME_STRIDE == 0]
            stats["candidates"] += len(chosen)
            unit_kept = 0
            checked_clips: set[str] = set()
            pngs = [buf[s:s + z] for _, _, _, _, s, z in chosen]
            for (name, clip, idx, rel, start, size), png, (w, h, plane) in zip(chosen, pngs, pool.map(_decode_r, pngs, chunksize=4)):
                stem = cc.match_clip(md.get(site, {}), clip)
                if stem is None:
                    raise SystemExit(f"FATAL: clip {site}/{clip} matches no unique metadata entry")
                ok, why = cc.clip_ok(md[site][stem], h, w)
                if ok and not (cc.MIN_RANGE_ROWS <= h <= cc.MAX_RANGE_ROWS):
                    ok, why = False, f"height {h} outside [{cc.MIN_RANGE_ROWS}, {cc.MAX_RANGE_ROWS}]"
                if not ok:
                    stats["skipped_clip_mismatch"].append({"member": name, "reason": why})
                    continue
                why = cc.degenerate(plane)
                if why:
                    stats["skipped_degenerate"].append({"member": name, "reason": why})
                    continue
                digest = hashlib.sha256(plane).hexdigest()
                if digest in seen_hashes:
                    stats["skipped_duplicate_payload"].append({"member": name, "same_as": seen_hashes[digest]})
                    continue
                seen_hashes[digest] = name
                if clip not in checked_clips and (clip, idx + 1) in by_key:
                    s1, z1 = by_key[(clip, idx + 1)]
                    frac, gmean = channel_check(png, buf[s1:s1 + z1])
                    stats["channel_checks"].append({"member": name, "match_within_1": round(frac, 5), "g_mean": round(gmean, 2)})
                    if frac < CHANNEL_MATCH_MIN or not (100.0 <= gmean <= 155.0):
                        raise SystemExit(f"FATAL: channel layout check failed for {name}: match={frac:.4f} g_mean={gmean:.1f}")
                    checked_clips.add(clip)
                rel_path = cc.sample_rel_path(site, clip, idx)
                dest = data_root / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(plane)
                rows.append({
                    "dataset_id": cc.DATASET_ID,
                    "series_id": cc.SERIES_ID,
                    "sample_path": rel_path,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(plane),
                    "value_count": len(plane),
                    "sample_shape": [h, w],
                    "sample_axes": ["range_sample", "beam"],
                    "site": site,
                    "clip": clip,
                    "frame_index": idx,
                    "metadata_stem": stem,
                    "source_tar": f"{site}.tar",
                    "source_unit": unit,
                    "source_member": name,
                    "source_member_offset": base + rel,
                    "source_png_bytes": size,
                    "min": min(plane),
                    "max": max(plane),
                    "sha256": digest,
                })
                unit_kept += 1
            stats["units"].append({"unit": unit, "members": len(members), "candidates": len(chosen), "kept": unit_kept,
                                   "clips": sorted({m[1] for m in members})})
            log(f"unit {unit}: members={len(members)} candidates={len(chosen)} kept={unit_kept}")

    skipped = len(stats["skipped_clip_mismatch"]) + len(stats["skipped_degenerate"])
    if stats["candidates"] == 0 or skipped > MAX_SKIP_FRACTION * stats["candidates"]:
        raise SystemExit(f"FATAL: skipped {skipped} of {stats['candidates']} candidate frames")
    if len(stats["channel_checks"]) < MIN_CHANNEL_CHECKS:
        raise SystemExit(f"FATAL: only {len(stats['channel_checks'])} channel-layout checks ran (need {MIN_CHANNEL_CHECKS})")
    sites = {r["site"] for r in rows}
    if sites != set(cc.SITES):
        raise SystemExit(f"FATAL: realized sites {sorted(sites)}")
    order = {s: i for i, s in enumerate(cc.SITES)}
    rows.sort(key=lambda r: (order[r["site"]], r["clip"], r["frame_index"]))
    stats["kept"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["clips_kept"] = len({(r["site"], r["clip"]) for r in rows})
    stats["per_site"] = {s: {"frames": sum(1 for r in rows if r["site"] == s),
                             "clips": len({r["clip"] for r in rows if r["site"] == s}),
                             "bytes": sum(r["sample_size_bytes"] for r in rows if r["site"] == s),
                             "heights": sorted({r["sample_shape"][0] for r in rows if r["site"] == s})}
                         for s in cc.SITES}
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filt_dir / "ingest_stats.json", "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    log(f"build ok samples={len(rows)} bytes={stats['total_bytes']} clips={stats['clips_kept']} "
        f"channel_checks={len(stats['channel_checks'])} skipped_mismatch={len(stats['skipped_clip_mismatch'])} "
        f"skipped_degenerate={len(stats['skipped_degenerate'])} skipped_dup={len(stats['skipped_duplicate_payload'])}")
    for s, v in stats["per_site"].items():
        log(f"  site {s}: frames={v['frames']} clips={v['clips']} bytes={v['bytes']} heights={v['heights'][:3]}..{v['heights'][-3:]}")


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("check-download", "build"):
        print(__doc__, file=sys.stderr)
        return 2
    root = Path(sys.argv[2])
    if sys.argv[1] == "check-download":
        check_download(root)
    else:
        build(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
