#!/usr/bin/env python3
"""Build the CADICA cine-frame samples from the local Mendeley bulk zip.

  cadica_build.py <DATA_ROOT>

Reader A: stdlib zipfile on the outer zip, then zipfile.ZipFile over the
streamed outer member (CADICA.zip is never written to disk). The inner central
directory gives the full listing; the selected PNG members are then read in
local-header-offset order so the streamed member only ever seeks forward
(plus a few restarts while the central directory is located). Each selected
video is decoded in a worker process with PNG decoder A (cadica_png.py) and
written as one raw uint8 sample: frames in numeric frame order, rows top first.
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import re
import statistics
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadica_pins as P  # noqa: E402
from cadica_png import decode_gray8  # noqa: E402

NAME_RE = re.compile(
    r"^CADICA/(nonselectedVideos|selectedVideos)/p(\d+)/v(\d+)/input/p(\d+)_v(\d+)_(\d+)\.png$")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def drop_known_strays(infos, strays):
    """Remove the pinned publisher stray members (see cadica_pins.KNOWN_STRAYS)."""
    by_name = {}
    for zi in infos:
        by_name.setdefault(zi.filename, []).append(zi)
    for name, (crc, size, twin) in strays.items():
        got = by_name.get(name, [])
        if len(got) != 1 or (got[0].CRC, got[0].file_size) != (crc, size):
            fail(f"pinned stray {name!r} missing, repeated or changed")
        tw = by_name.get(twin, [])
        if len(tw) != 1 or (tw[0].CRC, tw[0].file_size) != (crc, size):
            fail(f"twin {twin!r} of pinned stray {name!r} missing or different")
    return [zi for zi in infos if zi.filename not in strays]


def list_videos(infos):
    """Group input PNG members by (patient, video). Returns (videos, counters)."""
    videos = {}
    counters = {"entries": 0, "dirs": 0, "input_png": 0, "other_files": 0, "hidden_skipped": 0}
    for zi in infos:
        counters["entries"] += 1
        if zi.is_dir():
            counters["dirs"] += 1
            continue
        if any(part.startswith((".", "__MACOSX")) for part in zi.filename.split("/")):
            counters["hidden_skipped"] += 1  # OS metadata (.DS_Store, ._*, __MACOSX), not frames
            continue
        m = NAME_RE.match(zi.filename)
        if not m:
            if "/input/" in zi.filename or zi.filename.lower().endswith(".png"):
                fail(f"unexpected PNG/input member name {zi.filename!r}")
            counters["other_files"] += 1
            continue
        folder, p, v, p2, v2, fr = m.groups()
        if (p, v) != (p2, v2):
            fail(f"frame name does not match its directory: {zi.filename!r}")
        key = (int(p), int(v))
        fno = int(fr)
        rec = videos.setdefault(key, {"folder": folder, "frames": {}})
        if rec["folder"] != folder:
            fail(f"p{key[0]}/v{key[1]} appears in both {rec['folder']} and {folder}")
        if fno in rec["frames"]:
            fail(f"duplicate frame number {fno} in p{key[0]}/v{key[1]}")
        rec["frames"][fno] = zi
        counters["input_png"] += 1
    return videos, counters


def select_keys(keys, n):
    keys = sorted(keys)
    v = len(keys)
    if v < n:
        fail(f"only {v} videos, need {n}")
    idx = [((2 * k + 1) * v) // (2 * n) for k in range(n)]
    if len(set(idx)) != n:
        fail("selection indices collide")
    return [keys[i] for i in idx]


def decode_video(job):
    key, folder, frame_nos, pngs, out_path = job
    parts = []
    constant_frames = 0
    max_gap_runs = 0
    frames_255 = 0
    for fno, data in zip(frame_nos, pngs):
        try:
            px = decode_gray8(data, P.FRAME_WIDTH, P.FRAME_HEIGHT)
        except ValueError as exc:
            # RuntimeError (not SystemExit) so the pool re-raises it in the parent.
            raise RuntimeError(f"FATAL: p{key[0]}/v{key[1]} frame {fno}: {exc}") from None
        if px.count(px[0]) == len(px):
            constant_frames += 1
        u = sorted(set(px))
        max_gap_runs = max(max_gap_runs, sum(1 for a, b in zip(u, u[1:]) if b - a > 1))
        if u[-1] == 255:
            frames_255 += 1
        parts.append(px)
    blob = b"".join(parts)
    counts = [blob.count(bytes((c,))) for c in range(256)]
    used = [c for c in range(256) if counts[c]]
    mask = 0
    for c in used:
        mask |= 1 << c
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, out_path)
    return {
        "key": key,
        "folder": folder,
        "frame_count": len(frame_nos),
        "first_frame": frame_nos[0],
        "last_frame": frame_nos[-1],
        "missing_frame_numbers": frame_nos[-1] - frame_nos[0] + 1 - len(frame_nos),
        "constant_frames": constant_frames,
        "max_frame_code_gap_runs": max_gap_runs,
        "frames_using_code_255": frames_255,
        "bytes": len(blob),
        "min": used[0],
        "max": used[-1],
        "distinct_values": len(used),
        "zero_fraction": round(counts[0] / len(blob), 6),
        "modal_fraction": round(max(counts) / len(blob), 6),
        "used_code_mask": f"{mask:064x}",
        "sha256": hashlib.sha256(blob).hexdigest(),
    }


def main() -> None:
    data_root = sys.argv[1]
    dl = os.path.join(data_root, "downloads", P.DATASET_ID)
    zip_path = os.path.join(dl, P.ZIP_FILE)
    sample_dir = os.path.join(data_root, "samples", P.DATASET_ID, P.SERIES_ID)
    index_dir = os.path.join(data_root, "index", P.DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", P.DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        os.remove(os.path.join(sample_dir, name))
    if os.path.getsize(zip_path) != P.ZIP_SIZE:
        fail("bulk zip has the wrong size; run download.sh")

    outer = zipfile.ZipFile(zip_path)
    names = outer.namelist()
    if names != [P.OUTER_MEMBER]:
        fail(f"outer zip members {names!r}")
    oi = outer.getinfo(P.OUTER_MEMBER)
    if (oi.CRC, oi.compress_size, oi.file_size, oi.compress_type) != (
            P.OUTER_MEMBER_CRC32, P.OUTER_MEMBER_CSIZE, P.OUTER_MEMBER_USIZE, zipfile.ZIP_DEFLATED):
        fail("outer member CRC/sizes/method differ from the pins")

    t0 = time.time()
    with outer.open(oi) as stream:
        log("reading the inner central directory (streams the outer member a few times)")
        inner = zipfile.ZipFile(stream)
        infos = inner.infolist()
        log(f"inner entries={len(infos)} in {time.time() - t0:.0f}s")
        videos, counters = list_videos(drop_known_strays(infos, P.KNOWN_STRAYS))
        counters["known_strays_skipped"] = len(P.KNOWN_STRAYS)
        keys = sorted(videos)
        folder_counts = {f: sum(1 for k in keys if videos[k]["folder"] == f) for f in P.FOLDERS}
        log(f"videos={len(keys)} folders={folder_counts} input_png={counters['input_png']}")
        with open(os.path.join(filt_dir, "video_listing.tsv"), "w") as fh:
            fh.write("patient\tvideo\tfolder\tframes\tfirst_frame\tlast_frame\tpng_bytes\n")
            for k in keys:
                fr = videos[k]["frames"]
                fh.write(f"{k[0]}\t{k[1]}\t{videos[k]['folder']}\t{len(fr)}\t{min(fr)}\t{max(fr)}\t"
                         f"{sum(z.file_size for z in fr.values())}\n")
        native = [k for k in keys if k[0] in P.NATIVE_WINDOW_PATIENTS]
        log(f"native-window export block: {len(native)} videos of "
            f"{len({k[0] for k in native})} patients")
        selected = select_keys(native, P.N_SELECT)
        est = sum(len(videos[k]["frames"]) for k in selected) * P.FRAME_VALUES
        log(f"selected {len(selected)} videos, {est} bytes expected")
        if est > P.MAX_PRIMARY_BYTES:
            fail(f"selection would exceed the primary cap: {est}")

        wanted = []
        need = {}
        for k in selected:
            fr = videos[k]["frames"]
            need[k] = len(fr)
            for fno, zi in fr.items():
                wanted.append((zi.header_offset, k, fno, zi))
        wanted.sort(key=lambda t: t[0])

        nproc = max(1, min(len(selected), os.cpu_count() or 1, 64))
        ctx = multiprocessing.get_context("fork")
        results = []
        with ctx.Pool(nproc) as pool:
            pending = {}
            asyncs = []
            for i, (_off, k, fno, zi) in enumerate(wanted):
                data = inner.read(zi)  # CRC32 checked by zipfile
                pending.setdefault(k, {})[fno] = data
                if len(pending[k]) == need[k]:
                    frames = pending.pop(k)
                    order = sorted(frames)
                    out = os.path.join(sample_dir, f"p{k[0]}_v{k[1]}.bin")
                    asyncs.append(pool.apply_async(
                        decode_video, ((k, videos[k]["folder"], order, [frames[f] for f in order], out),)))
                if (i + 1) % 500 == 0:
                    log(f"read {i + 1}/{len(wanted)} selected members")
            if pending:
                fail(f"incomplete videos after reading: {sorted(pending)}")
            for a in asyncs:
                results.append(a.get())
        inner.close()
    outer.close()
    log(f"decoded {len(results)} videos in {time.time() - t0:.0f}s")

    results.sort(key=lambda r: r["key"])
    shas = set()
    rows = []
    for r in results:
        k = r["key"]
        if r["distinct_values"] < P.MIN_DISTINCT_PER_SAMPLE:
            fail(f"p{k[0]}/v{k[1]} has only {r['distinct_values']} distinct values")
        if r["max_frame_code_gap_runs"] > P.MAX_FRAME_CODE_GAP_RUNS or r["frames_using_code_255"]:
            fail(f"p{k[0]}/v{k[1]} is not in the native-window export regime: "
                 f"gap runs {r['max_frame_code_gap_runs']}, frames using 255 {r['frames_using_code_255']}")
        if r["sha256"] in shas:
            fail(f"duplicate sample payload p{k[0]}/v{k[1]}")
        shas.add(r["sha256"])
        if r["bytes"] != r["frame_count"] * P.FRAME_VALUES:
            fail("sample size mismatch")
        rel = os.path.join("samples", P.DATASET_ID, P.SERIES_ID, f"p{k[0]}_v{k[1]}.bin")
        rows.append({
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": r["bytes"],
            "value_count": r["bytes"],
            "sample_shape": [r["frame_count"], P.FRAME_HEIGHT, P.FRAME_WIDTH],
            "patient": k[0],
            "video": k[1],
            "source_folder": r["folder"],
            "source_input_dir": f"CADICA/{r['folder']}/p{k[0]}/v{k[1]}/input/",
            "frame_count": r["frame_count"],
            "first_frame": r["first_frame"],
            "last_frame": r["last_frame"],
            "missing_frame_numbers": r["missing_frame_numbers"],
            "constant_frames": r["constant_frames"],
            "max_frame_code_gap_runs": r["max_frame_code_gap_runs"],
            "frames_using_code_255": r["frames_using_code_255"],
            "min": r["min"],
            "max": r["max"],
            "distinct_values": r["distinct_values"],
            "zero_fraction": r["zero_fraction"],
            "modal_fraction": r["modal_fraction"],
            "used_code_mask": r["used_code_mask"],
            "sha256": r["sha256"],
        })
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > P.MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total} exceed the cap")
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))

    masks = [int(r["used_code_mask"], 16) for r in rows]
    union = 0
    inter = (1 << 256) - 1
    for m in masks:
        union |= m
        inter &= m
    frames_all = [len(videos[k]["frames"]) for k in keys]
    stats = {
        "inner_entries": counters["entries"],
        "inner_dirs": counters["dirs"],
        "inner_other_files": counters["other_files"],
        "inner_hidden_skipped": counters["hidden_skipped"],
        "inner_known_strays_skipped": sorted(P.KNOWN_STRAYS),
        "input_png_frames_total": counters["input_png"],
        "videos_total": len(keys),
        "videos_per_folder": folder_counts,
        "native_window_patients": sorted(P.NATIVE_WINDOW_PATIENTS),
        "native_window_videos": len(native),
        "native_window_frames": sum(len(videos[k]["frames"]) for k in native),
        "max_frame_code_gap_runs_per_sample": sorted(r["max_frame_code_gap_runs"] for r in rows),
        "patients_total": len({k[0] for k in keys}),
        "frames_per_video_all": {"min": min(frames_all), "median": statistics.median(frames_all),
                                 "max": max(frames_all)},
        "selected": [f"p{k[0]}_v{k[1]}" for k in selected],
        "selected_patients": len({k[0] for k in selected}),
        "selected_per_folder": {f: sum(1 for r in rows if r["source_folder"] == f) for f in P.FOLDERS},
        "sample_count": len(rows),
        "total_size_bytes": total,
        "frames_selected": sum(r["frame_count"] for r in rows),
        "distinct_values_per_sample": sorted(r["distinct_values"] for r in rows),
        "zero_fraction_per_sample": sorted(r["zero_fraction"] for r in rows),
        "used_codes_union": bin(union).count("1"),
        "used_codes_intersection": bin(inter).count("1"),
        "videos_with_missing_frame_numbers": [r["sample_path"] for r in rows if r["missing_frame_numbers"]],
        "constant_frames_total": sum(r["constant_frames"] for r in rows),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    log(f"build ok samples={len(rows)} total_size_bytes={total} frames={stats['frames_selected']} "
        f"patients={stats['selected_patients']} distinct(min/med/max)="
        f"{min(stats['distinct_values_per_sample'])}/{statistics.median(stats['distinct_values_per_sample'])}/"
        f"{max(stats['distinct_values_per_sample'])} codes union/intersection="
        f"{stats['used_codes_union']}/{stats['used_codes_intersection']}")


if __name__ == "__main__":
    main()
