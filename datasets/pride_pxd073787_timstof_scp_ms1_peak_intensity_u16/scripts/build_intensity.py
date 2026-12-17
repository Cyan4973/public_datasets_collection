"""Build / verify uint16 MS1 peak-intensity samples from the extracted frame blobs.

build:  for each pinned run, re-check GlobalMetadata pins, re-derive the
        time-uniform MS1 frame selection from the local analysis.tdf, decode
        every selected TimsCompressionType-2 blob with tdf_intensity, re-derive
        the run's intensity scale k, prove (over every MS1 frame's
        MaxIntensity) that no raw intensity can reach 65536, and write one
        little-endian uint16 sample per frame (intensities in native scan
        order).
verify: re-open the local sources and re-decode each frame with an
        independent byte-plane decoder (reads the intensity words' four byte
        planes directly, requires the two high planes to be zero), byte-compare
        with the sample files, re-check NumPeaks / SummedIntensities / MaxIntensity
        on the sample bytes, check index rows, the directory listing, series
        non-degeneracy and manifest totals.
"""

from __future__ import annotations

import argparse
from array import array
import hashlib
import json
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_run  # noqa: E402
import tdf_intensity  # noqa: E402

DATASET_ID = "pride_pxd073787_timstof_scp_ms1_peak_intensity_u16"
SERIES_ID = "ms1_frame_peak_intensity_u16"


def run_inputs(dl: Path, run: dict):
    stem = run["run_zip"].removesuffix(".d.zip")
    rdir = dl / stem
    marker = json.loads((rdir / "extract_ok.json").read_text())
    if marker["run_zip"] != run["run_zip"] or marker["analysis_tdf_bin_crc32"] != run["bin_crc32"]:
        raise SystemExit(f"{stem}: extraction marker does not match pinned run")
    tdf = rdir / "analysis.tdf"
    if tdf.stat().st_size != run["tdf_usize"]:
        raise SystemExit(f"{stem}: analysis.tdf size mismatch")
    meta, rows = fetch_run.read_tdf(tdf)
    fetch_run.check_meta(meta, rows, stem)
    selected = fetch_run.select_ms1(rows)
    marker_frames = {f["frame_id"]: f for f in marker["frames"]}
    if sorted(marker_frames) != sorted(f[0] for f in selected):
        raise SystemExit(f"{stem}: extracted frames differ from re-derived MS1 selection")
    out = []
    for f in sorted(selected, key=lambda x: x[0]):
        mf = marker_frames[f[0]]
        if f[4] != 0 or mf["tims_id"] != f[1]:
            raise SystemExit(f"{stem}: frame {f[0]} is not the expected MS1 frame")
        blob = (rdir / mf["blob_file"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != mf["sha256"]:
            raise SystemExit(f"{stem}: frame {f[0]} blob checksum mismatch")
        out.append((f, blob))
    return stem, meta, rows, out


def sample_rel(sample_name: str, frame_id: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name}_frame{frame_id:05d}.bin"


def u16_values(raw: bytes) -> array:
    vals = array("H")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def build(args) -> None:
    data_root = args.data_root
    dl = data_root / "downloads" / DATASET_ID
    runs = fetch_run.load_runs(args.runs)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*"):
        stale.unlink()
    index_rows = []
    per_run = {}
    for run in runs.values():
        stem, meta, rows, frames = run_inputs(dl, run)
        sample_name = meta["SampleName"]
        if not stem.startswith(sample_name):
            raise SystemExit(f"{stem}: SampleName {sample_name!r} does not match the zip name")
        k, worst, bound, arrays = fetch_run.scale_and_overflow(rows, frames, stem)
        run_values = 0
        for f, _ in frames:
            fid, _, nscans, npeaks, _, rt, maxi, summ = f
            intens = arrays[fid]
            raw = tdf_intensity.to_u16_le(intens)
            rel = sample_rel(sample_name, fid)
            (data_root / rel).write_bytes(raw)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(intens),
                "run_zip": run["run_zip"],
                "sample_name": sample_name,
                "frame_id": fid,
                "frame_time_s": rt,
                "num_scans": nscans,
                "frame_max_intensity_scaled": maxi,
                "frame_summed_intensities_scaled": summ,
                "run_intensity_scale_k": round(k, 9),
                "min": min(intens),
                "max": max(intens),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            run_values += len(intens)
        per_run[stem] = {"frames": len(frames), "values": run_values, "k": k,
                         "ms1_max_intensity": worst, "ms1_raw_upper_bound": bound}
        print(f"built run={stem} frames={len(frames)} values={run_values} k={k:.6f} "
              f"ms1_raw_bound={bound:.0f}", flush=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "values": sum(counts),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "min_sample_values": counts[0],
        "median_sample_values": counts[len(counts) // 2],
        "max_sample_values": counts[-1],
        "max_value": max(r["max"] for r in index_rows),
        "per_run": per_run,
    }
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_run"}), flush=True)


def independent_intensities(blob: bytes, nscans_expected: int) -> bytes:
    """Byte-plane decoder written independently of tdf_intensity.decode_frame.

    Word j of the frame has its four bytes at planes[j], planes[n+j],
    planes[2n+j], planes[3n+j].  Intensity words sit at j = S+1, S+3, ...;
    their two high planes must be all zero (uint16 fits), and the low two
    planes interleaved are exactly the little-endian uint16 sample.
    """
    size = int.from_bytes(blob[0:4], "little")
    nscans = int.from_bytes(blob[4:8], "little")
    if size != len(blob) or nscans != nscans_expected:
        raise SystemExit("verify: blob header mismatch")
    from compression import zstd

    planes = zstd.decompress(blob[8:])
    if len(planes) % 4:
        raise SystemExit("verify: payload not a multiple of 4 bytes")
    n = len(planes) // 4
    if (n - nscans) % 2 or n < nscans:
        raise SystemExit("verify: word count inconsistent")
    sl = slice(nscans + 1, n, 2)
    b0 = planes[0 * n : 1 * n][sl]
    b1 = planes[1 * n : 2 * n][sl]
    b2 = planes[2 * n : 3 * n][sl]
    b3 = planes[3 * n : 4 * n][sl]
    if b2.count(0) != len(b2) or b3.count(0) != len(b3):
        raise SystemExit("verify: intensity word >= 65536 (high byte planes non-zero)")
    out = bytearray(2 * len(b0))
    out[0::2] = b0
    out[1::2] = b1
    return bytes(out)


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
    hist = [0] * 65536
    for run in runs.values():
        stem, meta, frames_all, frames = run_inputs(dl, run)
        if len(frames) != fetch_run.FRAMES_PER_RUN:
            raise SystemExit(f"verify: {stem} has {len(frames)} frames")
        tot_s = tot_r = 0
        per_frame = []
        for f, blob in frames:
            fid, _, nscans, npeaks, _, _, maxi, summ = f
            rel = sample_rel(meta["SampleName"], fid)
            ir = by_path.get(rel)
            if ir is None:
                raise SystemExit(f"verify: missing index row for {rel}")
            seen.add(rel)
            raw = (data_root / rel).read_bytes()
            if raw != independent_intensities(blob, nscans):
                raise SystemExit(f"verify: {rel} differs from independent re-decode")
            vals = u16_values(raw)
            if len(vals) != npeaks or npeaks == 0:
                raise SystemExit(f"verify: {rel} has {len(vals)} values != NumPeaks {npeaks}")
            s, lo, hi = sum(vals), min(vals), max(vals)
            if lo < 1:
                raise SystemExit(f"verify: {rel} contains a zero intensity")
            per_frame.append((fid, summ, maxi, s, hi))
            tot_s += summ
            tot_r += s
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(raw), "value_count": len(vals), "min": lo, "max": hi,
                "frame_id": fid, "num_scans": nscans,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for key, value in checks.items():
                if ir.get(key) != value:
                    raise SystemExit(f"verify: {rel} index field {key}={ir.get(key)!r} != {value!r}")
            for v in vals:
                hist[v] += 1
            total_values += len(vals)
            total_bytes += len(raw)
        # independent scale check: one k per run explains every frame's
        # SummedIntensities and MaxIntensity; every MS1 frame bounded < 65536.
        k = tot_s / tot_r
        if not (0.5 < k < 0.8):
            raise SystemExit(f"verify: {stem} intensity scale {k} out of range")
        for fid, summ, maxi, s, hi in per_frame:
            if abs(summ - k * s) > 1 + 1e-4 * summ or abs(maxi - k * hi) > 1 + 1e-3 * maxi:
                raise SystemExit(f"verify: {stem} frame {fid} inconsistent with k={k:.6f}")
        ms1_max = max(f[6] for f in frames_all if f[4] == 0)
        if (ms1_max + 1 + 1e-3 * ms1_max) / k >= 65536:
            raise SystemExit(f"verify: {stem} MS1 MaxIntensity {ms1_max} may exceed uint16 at k={k:.6f}")
    if seen != set(by_path):
        raise SystemExit(f"verify: index has {len(set(by_path) - seen)} unexpected rows")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != seen:
        raise SystemExit("verify: sample directory contains files not in the index")
    distinct = sum(1 for c in hist if c)
    top = max(hist)
    if distinct < 1000 or top > 0.5 * total_values:
        raise SystemExit(f"verify: series is degenerate (distinct={distinct}, top share={top / total_values:.3f})")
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
    vmax = max(i for i, c in enumerate(hist) if c)
    vmin = min(i for i, c in enumerate(hist) if c)
    print(json.dumps({
        "verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes,
        "median_sample_values": counts[len(counts) // 2], "min_value": vmin, "max_value": vmax,
        "distinct_values": distinct, "share_above_255": round(sum(hist[256:]) / total_values, 4),
    }), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "verify", "selftest"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--runs", type=Path)
    ap.add_argument("--manifest", type=Path)
    args = ap.parse_args()
    if args.mode == "selftest":
        tdf_intensity.self_test()
        import random

        rng = random.Random(7)
        for _ in range(15):
            scans = []
            for _ in range(rng.randint(1, 40)):
                c = rng.choice([0, 1, rng.randint(2, 200)])
                scans.append([(t, rng.randint(1, 65535)) for t in sorted(rng.sample(range(396769), c))])
            blob = tdf_intensity.encode_frame(scans)
            a, _ = tdf_intensity.decode_frame(blob, len(scans), 396769)
            assert tdf_intensity.to_u16_le(a) == independent_intensities(blob, len(scans))
            assert list(u16_values(independent_intensities(blob, len(scans)))) == [i for s in scans for _, i in s]
        try:
            independent_intensities(tdf_intensity.encode_frame([[(3, 70000)]]), 1)
            raise AssertionError("independent decoder accepted an overflowing intensity")
        except SystemExit:
            pass
        print("independent decoder self-test ok")
    elif args.mode == "build":
        build(args)
    else:
        verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
