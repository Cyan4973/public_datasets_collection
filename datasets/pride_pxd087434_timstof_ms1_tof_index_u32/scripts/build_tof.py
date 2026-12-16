"""Build / verify absolute TOF-index samples from the extracted MS1 frame blobs.

build:  for each pinned run, re-derive the MS1 frame selection from the local
        analysis.tdf, decode every selected TimsCompressionType-2 blob with
        tdf_tof.decode_frame, check it against Frames.NumPeaks /
        DigitizerNumSamples / strict per-scan ascent, and write one
        little-endian uint32 sample per frame.
verify: re-open the local sources, re-decode each frame with an independent
        single-pass decoder (different code path from tdf_tof), byte-compare
        with the sample files, re-check invariants directly on the sample
        bytes, and check index rows and manifest totals.
"""

from __future__ import annotations

import argparse
from array import array
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_run  # noqa: E402
import tdf_tof  # noqa: E402

DATASET_ID = "pride_pxd087434_timstof_ms1_tof_index_u32"
SERIES_ID = "ms1_frame_tof_index_u32"
DIGITIZER = 270360


def frame_table(tdf: Path):
    con = sqlite3.connect(f"file:{tdf}?mode=ro&immutable=1", uri=True)
    try:
        meta = dict(con.execute("SELECT Key, Value FROM GlobalMetadata"))
        rows = con.execute(
            "SELECT Id, TimsId, NumScans, NumPeaks, MsMsType, Time FROM Frames ORDER BY TimsId"
        ).fetchall()
    finally:
        con.close()
    return meta, rows


def run_inputs(dl: Path, run: dict):
    stem = run["run_zip"].removesuffix(".d.zip")
    rdir = dl / stem
    marker = json.loads((rdir / "extract_ok.json").read_text())
    if marker["run_zip"] != run["run_zip"] or marker["analysis_tdf_bin_crc32"] != run["bin_crc32"]:
        raise SystemExit(f"{stem}: extraction marker does not match pinned run")
    meta, rows = frame_table(rdir / "analysis.tdf")
    for key, value in fetch_run.GLOBAL_PINS.items():
        if meta.get(key) != value:
            raise SystemExit(f"{stem}: GlobalMetadata {key}={meta.get(key)!r} != {value!r}")
    if int(meta["DigitizerNumSamples"]) != DIGITIZER:
        raise SystemExit("digitizer pin mismatch")
    selected = fetch_run.select_ms1([r[:5] for r in rows])
    by_id = {r[0]: r for r in rows}
    marker_frames = {f["frame_id"]: f for f in marker["frames"]}
    if sorted(marker_frames) != sorted(f[0] for f in selected):
        raise SystemExit(f"{stem}: extracted frames differ from re-derived MS1 selection")
    out = []
    for f in sorted(selected, key=lambda x: x[0]):
        mf = marker_frames[f[0]]
        row = by_id[f[0]]
        if row[4] != 0 or mf["tims_id"] != row[1]:
            raise SystemExit(f"{stem}: frame {f[0]} is not the expected MS1 frame")
        blob = (rdir / mf["blob_file"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != mf["sha256"]:
            raise SystemExit(f"{stem}: frame {f[0]} blob checksum mismatch")
        out.append((row, blob))
    return stem, meta, out


def sample_rel(stem: str, sample_name: str, frame_id: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name}_frame{frame_id:05d}.bin"


def build(args) -> None:
    data_root = args.data_root
    dl = data_root / "downloads" / DATASET_ID
    runs = fetch_run.load_runs(args.runs)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    per_run = {}
    for run in runs.values():
        stem, meta, frames = run_inputs(dl, run)
        sample_name = meta["SampleName"]
        run_values = 0
        for row, blob in frames:
            fid, tims_id, nscans, npeaks, _, rt = row
            tofs, counts, _ = tdf_tof.decode_frame(blob, nscans, DIGITIZER)
            if len(tofs) != npeaks:
                raise SystemExit(f"{stem} frame {fid}: decoded {len(tofs)} peaks != NumPeaks {npeaks}")
            raw = tdf_tof.tof_bytes_le(tofs)
            rel = sample_rel(stem, sample_name, fid)
            (data_root / rel).write_bytes(raw)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": len(tofs),
                "run_zip": run["run_zip"],
                "sample_name": sample_name,
                "frame_id": fid,
                "frame_time_s": rt,
                "num_scans": nscans,
                "nonempty_scans": sum(1 for c in counts if c),
                "min": min(tofs),
                "max": max(tofs),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            run_values += len(tofs)
        per_run[stem] = {"frames": len(frames), "values": run_values}
        print(f"built run={stem} frames={len(frames)} values={run_values}", flush=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "values": total_values,
        "bytes": total_bytes,
        "min_sample_values": counts[0],
        "median_sample_values": counts[len(counts) // 2],
        "max_sample_values": counts[-1],
        "per_run": per_run,
    }
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_run"}), flush=True)


def independent_decode(blob: bytes, nscans_expected: int) -> tuple[array, list[int]]:
    """Single-pass decoder written independently of tdf_tof.decode_frame."""
    size = int.from_bytes(blob[0:4], "little")
    nscans = int.from_bytes(blob[4:8], "little")
    if size != len(blob) or nscans != nscans_expected:
        raise SystemExit("verify: blob header mismatch")
    from compression import zstd

    planes = zstd.decompress(blob[8:])
    n = len(planes) // 4
    inter = bytearray(4 * n)
    for k in range(4):
        inter[k::4] = planes[k * n : (k + 1) * n]
    words = struct.unpack(f"<{n}I", inter)
    total = (n - nscans) // 2
    bounds = []
    acc = 0
    for i in range(1, nscans):
        acc += words[i] >> 1
        bounds.append(acc)
    bounds.append(total)
    out = array("I")
    scan_len = []
    p = 0
    for b in bounds:
        start = p
        cur = 0
        while p < b:
            d = words[nscans + 2 * p]
            cur = d - 1 if p == start else cur + d
            out.append(cur)
            p += 1
        scan_len.append(b - start)
    return out, scan_len


def verify(args) -> None:
    data_root = args.data_root
    dl = data_root / "downloads" / DATASET_ID
    runs = fetch_run.load_runs(args.runs)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("verify: duplicate sample paths in index")
    seen = set()
    total_values = total_bytes = 0
    global_min, global_max = DIGITIZER, -1
    for run in runs.values():
        stem, meta, frames = run_inputs(dl, run)
        if len(frames) != fetch_run.FRAMES_PER_RUN:
            raise SystemExit(f"verify: {stem} has {len(frames)} frames")
        for row, blob in frames:
            fid, _, nscans, npeaks, _, _ = row
            rel = sample_rel(stem, meta["SampleName"], fid)
            ir = by_path.get(rel)
            if ir is None:
                raise SystemExit(f"verify: missing index row for {rel}")
            seen.add(rel)
            raw = (data_root / rel).read_bytes()
            tofs, scan_len = independent_decode(blob, nscans)
            if len(tofs) != npeaks:
                raise SystemExit(f"verify: {rel} independent decode {len(tofs)} != NumPeaks {npeaks}")
            expect = tofs.tobytes() if sys.byteorder == "little" else None
            if expect is None:
                tofs.byteswap()
                expect = tofs.tobytes()
            if raw != expect:
                raise SystemExit(f"verify: {rel} differs from independent re-decode")
            vals = array("I")
            vals.frombytes(raw)
            if sys.byteorder != "little":
                vals.byteswap()
            p = 0
            for c in scan_len:
                seg = vals[p : p + c]
                for i in range(1, c):
                    if seg[i] <= seg[i - 1]:
                        raise SystemExit(f"verify: {rel} not strictly ascending within a scan")
                p += c
            lo, hi = min(vals), max(vals)
            if hi >= DIGITIZER:
                raise SystemExit(f"verify: {rel} tof {hi} >= {DIGITIZER}")
            if lo == hi or len(set(vals[:50000])) < 1000:
                raise SystemExit(f"verify: {rel} is constant or degenerate")
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(raw), "value_count": len(vals), "min": lo, "max": hi,
                "frame_id": fid, "num_scans": nscans,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for key, value in checks.items():
                if ir.get(key) != value:
                    raise SystemExit(f"verify: {rel} index field {key}={ir.get(key)!r} != {value!r}")
            total_values += len(vals)
            total_bytes += len(raw)
            global_min, global_max = min(global_min, lo), max(global_max, hi)
    if seen != set(by_path):
        raise SystemExit(f"verify: index has {len(set(by_path) - seen)} unexpected rows")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != seen:
        raise SystemExit("verify: sample directory contains files not in the index")
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("verify: manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"verify: manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    counts = sorted(r["value_count"] for r in rows)
    if total_values < 10000 or counts[len(counts) // 2] < 1000:
        raise SystemExit("verify: below acceptance floor")
    print(json.dumps({
        "verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes,
        "median_sample_values": counts[len(counts) // 2], "tof_min": global_min, "tof_max": global_max,
    }), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "verify", "selftest"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--runs", type=Path)
    ap.add_argument("--manifest", type=Path)
    args = ap.parse_args()
    if args.mode == "selftest":
        tdf_tof.self_test()
        import random

        rng = random.Random(7)
        for _ in range(10):
            scans = []
            for _ in range(rng.randint(1, 40)):
                c = rng.choice([0, 1, rng.randint(2, 200)])
                scans.append([(t, rng.randint(1, 900)) for t in sorted(rng.sample(range(DIGITIZER), c))])
            blob = tdf_tof.encode_frame(scans)
            a, _, _ = tdf_tof.decode_frame(blob, len(scans), DIGITIZER)
            b, lens = independent_decode(blob, len(scans))
            assert list(a) == list(b) == [t for s in scans for t, _ in s]
            assert lens == [len(s) for s in scans]
        print("independent decoder self-test ok")
    elif args.mode == "build":
        build(args)
    else:
        verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
