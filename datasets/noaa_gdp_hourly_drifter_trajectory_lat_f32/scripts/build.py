#!/usr/bin/env python3
"""Build per-drifter float32 latitude and longitude samples from the local GDP zarr objects.

usage: build.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import csv
import json
import shutil
import statistics
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdp_zarr as gz  # noqa: E402
import selection as S  # noqa: E402

DATASET_ID = "noaa_gdp_hourly_drifter_trajectory_lat_f32"
SERIES = {"lat": "lat", "lon": "lon"}  # series id -> zarr variable


class ChunkReader:
    """Sequential reader over the pinned 1-D <f8 chunks of one variable (small LRU)."""

    def __init__(self, zdir: Path, var: str, pinned: set[int]):
        self.zdir, self.var, self.pinned = zdir, var, pinned
        self.cache: dict[int, tuple] = {}

    def chunk(self, c: int) -> tuple:
        if c not in self.cache:
            if c not in self.pinned:
                raise SystemExit(f"FATAL: {self.var} chunk {c} needed but not pinned")
            raw, _ = gz.decode_chunk((self.zdir / self.var / str(c)).read_bytes(), 8, S.CHUNK)
            if len(self.cache) >= 3:
                del self.cache[min(self.cache)]
            self.cache[c] = struct.unpack(f"<{S.CHUNK}d", raw)
        return self.cache[c]

    def read(self, start: int, count: int) -> list:
        out = []
        pos, end = start, start + count
        while pos < end:
            c = pos // S.CHUNK
            base = c * S.CHUNK
            take = min(end, base + S.CHUNK) - pos
            out.extend(self.chunk(c)[pos - base:pos - base + take])
            pos += take
        if len(out) != count:
            raise SystemExit("FATAL: short read")
        return out


def f32_exact(vals: list) -> tuple[bytes | None, str]:
    """Return (little-endian float32 bytes, '') if every value is finite and float32-exact."""
    if any(v != v for v in vals):
        return None, "nan"
    if any(v in (float("inf"), float("-inf")) for v in vals):
        return None, "inf"
    try:
        b = struct.pack(f"<{len(vals)}f", *vals)
    except OverflowError:
        return None, "overflow"
    if list(struct.unpack(f"<{len(vals)}f", b)) != vals:
        return None, "not_float32_exact"
    return b, ""


def main() -> None:
    data_root, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2])
    ddir = data_root / "downloads" / DATASET_ID
    zdir = ddir / "zarr"
    if not (ddir / "validated.json").is_file():
        raise SystemExit("FATAL: downloads not validated; run download.sh")
    rows = [r for r in csv.DictReader((l for l in open(recipe_dir / "resources.tsv") if not l.startswith("#")), delimiter="\t")]
    meta = json.loads((zdir / ".zmetadata").read_text())["metadata"]
    arrays = {}
    for var, (dtype, itemsize, fmt) in S.TRAJ_VARS.items():
        n, _ = gz.check_zarray(meta[f"{var}/.zarray"], dtype)
        raw, _ = gz.decode_chunk((zdir / var / "0").read_bytes(), itemsize, n)
        arrays[var] = struct.unpack(f"<{n}{fmt}", raw)
    sel = S.select(arrays, meta)
    kept = sel["kept"]
    pinned = {int(r["path"].split("/")[1]) for r in rows if r["kind"] == "obs_chunk" and r["path"].startswith("lat/")}

    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (samples_root, index_dir):
        if d.exists():
            shutil.rmtree(d)
    for sid in SERIES:
        (samples_root / sid).mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    readers = {sid: ChunkReader(zdir, var, pinned) for sid, var in SERIES.items()}
    dropped: dict[str, list] = {}
    index_rows = []
    max_dlat = []
    written = 0
    counts = []
    for t in kept:
        encoded = {}
        reason = ""
        for sid in SERIES:
            vals = readers[sid].read(t["start"], t["count"])
            b, why = f32_exact(vals)
            if b is None:
                reason = f"{sid}:{why}"
                break
            encoded[sid] = (b, vals)
        if not reason:
            lat = encoded["lat"][1]
            if len(set(lat)) < 100 or len(set(encoded["lon"][1])) < 100:
                reason = "fewer_than_100_distinct"
        if reason:
            dropped.setdefault(reason, []).append({"traj_index": t["traj_index"], "drifter_id": t["drifter_id"],
                                                   "count": t["count"]})
            continue
        lat = encoded["lat"][1]
        max_dlat.append(max(abs(lat[i + 1] - lat[i]) for i in range(len(lat) - 1)))
        name = f"gdp_{t['traj_index']:05d}_{t['drifter_id']}.bin"
        for sid, (b, vals) in encoded.items():
            rel = f"samples/{DATASET_ID}/{sid}/{name}"
            (data_root / rel).write_bytes(b)
            stored = struct.unpack(f"<{t['count']}f", b)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(b), "value_count": t["count"],
                "min": min(stored), "max": max(stored),
                "drifter_id": t["drifter_id"], "traj_index": t["traj_index"],
                "obs_start": t["start"], "end_date_unix": t["end_date"],
                "source": f"{S.ZARR_BASE}/{SERIES[sid]}/ (obs [{t['start']}, {t['start'] + t['count']}))",
            })
        written += 1
        counts.append(t["count"])
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    # Diagnostic: post-2020 GPS drifters (>= MIN_POINTS) lying fully inside the pinned chunks
    # are excluded by design; record how many of them are float32-exact (expected: none).
    rs, lt, ed = arrays["rowsize"], arrays["location_type"], arrays["end_date"]
    off = 0
    post = {"checked": 0, "float32_exact": 0}
    for i in range(S.N_TRAJ):
        r = rs[i]
        if lt[i] == S.GPS and r >= S.MIN_POINTS and ed[i] == ed[i] and ed[i] >= S.END_BEFORE:
            cs = range(off // S.CHUNK, (off + r - 1) // S.CHUNK + 1)
            if all(c in pinned for c in cs):
                post["checked"] += 1
                if f32_exact(readers["lat"].read(off, r))[0] is not None:
                    post["float32_exact"] += 1
        off += r

    stats = {
        "selection_counts": sel["counts"],
        "written_drifters": written,
        "dropped": {k: len(v) for k, v in dropped.items()},
        "dropped_detail": dropped,
        "values_per_series": sum(counts),
        "bytes_per_series": 4 * sum(counts),
        "sample_values_min_median_max": [min(counts), statistics.median(counts), max(counts)],
        "first_kept": kept[0], "last_kept": kept[-1],
        "max_hourly_abs_dlat_deg": {"median": statistics.median(max_dlat), "max": max(max_dlat),
                                    "drifters_over_1deg": sum(1 for x in max_dlat if x > 1.0)},
        "post2020_gps_in_pinned_chunks": post,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_detail"}, indent=1))
    if written == 0:
        raise SystemExit("FATAL: nothing written")


if __name__ == "__main__":
    main()
